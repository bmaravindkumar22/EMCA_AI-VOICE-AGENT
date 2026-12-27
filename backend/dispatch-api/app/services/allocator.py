"""Nearest Ambulance Allocation Engine with distributed Redis locks & 15s driver failover (Section 9)."""

from __future__ import annotations

import asyncio
import time
import contextlib
import logging
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.config import Settings
from app.models.schemas import (
    Ambulance,
    AmbulanceStatus,
    AmbulanceType,
    DispatchOffer,
    Incident,
    IncidentStatus,
    OfferStatus,
    TriageSeverity,
)
from app.services.eta import ETACalculator, ETAResult
from app.services.locks import LockAndTokenStore
from app.services.repository import DispatchRepository
from app.services.ws_hub import DispatchWebSocketHub

logger = logging.getLogger(__name__)


@dataclass
class AllocationResult:
    status: str  # DISPATCHED | ALREADY_ASSIGNED | MANUAL_OVERRIDE_REQUIRED | NO_LOCATION
    incident: Incident
    ambulance: Ambulance | None = None
    offer: DispatchOffer | None = None
    attempts: list[DispatchOffer] = field(default_factory=list)


class AmbulanceAllocator:
    """Ranks PostGIS candidates, acquires distributed locks, and drives 15s failover offers."""

    def __init__(
        self,
        settings: Settings,
        repo: DispatchRepository,
        locks: LockAndTokenStore,
        eta: ETACalculator,
        ws_hub: DispatchWebSocketHub,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.locks = locks
        self.eta = eta
        self.ws_hub = ws_hub
        self._open_offers: dict[str, tuple[float, dict[str, Any]]] = {}
        self._push_tasks: set[asyncio.Task[None]] = set()
        self._pending_decisions: dict[str, asyncio.Future[str]] = {}
        self._active_tasks: dict[str, asyncio.Task[AllocationResult]] = {}
        self._http_client: httpx.AsyncClient | None = None
        self._refused: set[tuple[str, str]] = set()  # (incident, ambulance) the driver rejected
        self._alarmed: set[str] = set()

    def _get_http_client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(timeout=httpx.Timeout(3.0, connect=1.0))
        return self._http_client

    async def aclose(self) -> None:
        for task in list(self._active_tasks.values()):
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
        self._active_tasks.clear()
        if self._http_client is not None and not self._http_client.is_closed:
            await self._http_client.aclose()

    def start_allocation_background(self, incident_id: str) -> asyncio.Task[AllocationResult]:
        """Launch allocation failover loop in the background if not already running for incident_id."""
        existing = self._active_tasks.get(incident_id)
        if existing is not None and not existing.done():
            return existing
        task = asyncio.create_task(self._allocate_or_alarm(incident_id))
        self._active_tasks[incident_id] = task
        return task

    def open_offer(self, ambulance_id: str) -> dict[str, Any] | None:
        """The offer still waiting on this driver, for an app that was closed when it was sent."""
        deadline, payload = self._open_offers.get(ambulance_id, (0.0, {}))
        left = int(deadline - time.monotonic())
        if left < 1 or payload.get("offer_id") not in self._pending_decisions:
            return None
        return {**payload, "timeout_seconds": left}

    async def _push(self, ambulance_id: str) -> None:
        """Wake the driver's phone. No patient details leave through the push service."""
        try:
            token = await self.repo.push_token_for_ambulance(ambulance_id)
            if not token:
                return
            resp = await self._get_http_client().post(
                "https://exp.host/--/api/v2/push/send",
                json={"to": token, "title": "New emergency job", "body": "Open the app to answer.",
                      "sound": "default", "priority": "high", "channelId": "jobs"},
            )
            resp.raise_for_status()
            if resp.json().get("data", {}).get("status") == "error":
                logger.error("Push to ambulance %s refused: %s", ambulance_id, resp.json()["data"].get("message"))
        except Exception as exc:
            logger.error("Push to ambulance %s failed: %s", ambulance_id, exc)

    async def _allocate_or_alarm(self, incident_id: str) -> AllocationResult:
        """If allocation crashes, log it and raise the dashboard alarm so a person takes over."""
        deadline = time.monotonic() + self.settings.retry_window_seconds
        try:
            while True:
                # A driver may come on duty, or notice the job, a little later.
                result = await self.allocate_for_incident(incident_id)
                if result.status != "MANUAL_OVERRIDE_REQUIRED" or time.monotonic() >= deadline:
                    return result
                await asyncio.sleep(self.settings.retry_every_seconds)
        except Exception as exc:
            logger.exception("Allocation failed for incident %s", incident_id)
            incident = await self.repo.get_incident(incident_id)
            if incident is not None:
                await self.ws_hub.broadcast_hospital(
                    incident.hospital_id,
                    "dispatch.manual_intervention_required",
                    {
                        "incident_id": incident.id,
                        "call_sid": incident.exotel_call_sid,
                        "reason": f"Automatic dispatch failed: {exc}",
                    },
                )
            raise

    async def _rank_candidates(
        self,
        incident: Incident,
    ) -> list[tuple[Ambulance, ETAResult]]:
        assert incident.lat is not None and incident.lng is not None
        # In demo mode no driver app is sending positions, so the stored ones never count as stale.
        demo = self.settings.auto_accept_seconds > 0
        raw_candidates = await self.repo.find_candidate_ambulances(
            lat=incident.lat,
            lng=incident.lng,
            radius_meters=5e6 if demo else self.settings.search_radius_meters,
            max_heartbeat_age_s=1e9 if demo else self.settings.heartbeat_stale_seconds,
            limit=self.settings.max_candidates,
        )
        if not raw_candidates:
            return []

        def start(amb: Ambulance, dist_m: float) -> tuple[float, float]:
            # Demo: a place far from every sample unit is timed as if one stood a few kilometres away.
            if demo and dist_m > self.settings.search_radius_meters:
                return incident.lat + 0.03, incident.lng
            return amb.lat or incident.lat, amb.lng or incident.lng

        etas = await asyncio.gather(
            *(self.eta.estimate_eta(*start(amb, dist), incident.lat, incident.lng) for amb, dist in raw_candidates)
        )
        paired = list(zip((amb for amb, _ in raw_candidates), etas))

        is_critical = incident.triage_severity == TriageSeverity.CRITICAL
        has_als_or_icu = any(
            amb.ambulance_type in {AmbulanceType.ALS, AmbulanceType.ICU} for amb, _ in paired
        )

        def sort_key(item: tuple[Ambulance, ETAResult]) -> tuple[int, int, float]:
            amb, eta_res = item
            # For CRITICAL trauma/cardiac cases, prefer ALS/ICU when available
            type_tier = 0
            if is_critical and has_als_or_icu and amb.ambulance_type == AmbulanceType.BLS:
                type_tier = 1
            return (type_tier, eta_res.eta_seconds, eta_res.distance_meters)

        paired.sort(key=sort_key)
        return paired

    async def allocate_for_incident(self, incident_id: str) -> AllocationResult:
        """Execute Section 9.1 nearest-ambulance ranking, Redis lock, 15s driver offer, and failover."""
        incident = await self.repo.get_incident(incident_id)
        if incident is None:
            raise KeyError(f"Unknown incident: {incident_id}")

        if incident.assigned_ambulance_id:
            existing_amb = await self.repo.get_ambulance(incident.assigned_ambulance_id)
            return AllocationResult(status="ALREADY_ASSIGNED", incident=incident, ambulance=existing_amb)

        if incident.lat is None or incident.lng is None:
            return AllocationResult(status="NO_LOCATION", incident=incident)

        ranked = await self._rank_candidates(incident)
        attempts: list[DispatchOffer] = []

        for amb, eta_res in ranked:
            if len(attempts) >= self.settings.max_dispatch_attempts:
                break
            if (incident.id, amb.id) in self._refused:
                continue

            lock_token = await self.locks.acquire_ambulance_lock(
                amb.id, ttl_seconds=self.settings.ambulance_lock_ttl_seconds
            )
            if not lock_token:
                continue

            offer: DispatchOffer | None = None
            try:
                # Re-verify unit is still AVAILABLE after acquiring lock
                fresh_amb = await self.repo.get_ambulance(amb.id)
                if fresh_amb is None or fresh_amb.status != AmbulanceStatus.AVAILABLE:
                    continue

                await self.repo.update_ambulance_status(amb.id, AmbulanceStatus.OFFERED)
                offer = await self.repo.create_dispatch_offer(
                    incident_id=incident.id,
                    ambulance_id=amb.id,
                    distance_meters=eta_res.distance_meters,
                    eta_seconds=eta_res.eta_seconds,
                )
                attempts.append(offer)

                loop = asyncio.get_running_loop()
                decision_future: asyncio.Future[str] = loop.create_future()
                self._pending_decisions[offer.id] = decision_future

                offer_payload = {
                    "offer_id": offer.id,
                    "incident_id": incident.id,
                    "call_sid": incident.exotel_call_sid,
                    "ambulance_id": amb.id,
                    "vehicle_number": amb.vehicle_number,
                    "timeout_seconds": self.settings.offer_timeout_seconds,
                    "distance_meters": offer.distance_meters,
                    "eta_seconds": offer.eta_seconds,
                    "triage_severity": incident.triage_severity.value,
                    "injury_summary": incident.injury_summary or "",
                    "suspected_injuries": incident.suspected_injuries,
                    "caller_phone": incident.caller_phone,
                    "emotion_state": incident.emotion_state,
                    "lat": incident.lat,
                    "lng": incident.lng,
                    "address_text": incident.address_text or "",
                }
                await self.ws_hub.broadcast_hospital(incident.hospital_id, "dispatch.offer_created", offer_payload)
                self._open_offers[amb.id] = (time.monotonic() + self.settings.offer_timeout_seconds, offer_payload)
                await self.ws_hub.send_to_driver(amb.id, "dispatch.offer", offer_payload)
                push = asyncio.create_task(self._push(amb.id))
                self._push_tasks.add(push)
                push.add_done_callback(self._push_tasks.discard)

                auto = self.settings.auto_accept_seconds
                try:
                    decision = await asyncio.wait_for(
                        decision_future,
                        timeout=auto or self.settings.offer_timeout_seconds,
                    )
                except asyncio.TimeoutError:
                    decision = "ACCEPT" if auto else "TIMEOUT"
                finally:
                    self._pending_decisions.pop(offer.id, None)

                if decision == "ACCEPT":
                    accepted_offer = await self.repo.update_offer_status(offer.id, OfferStatus.ACCEPTED)
                    # No driver will ever finish a demo trip, so the unit stays free for the next caller.
                    dispatched_amb = await self.repo.update_ambulance_status(
                        amb.id, AmbulanceStatus.AVAILABLE if auto else AmbulanceStatus.DISPATCHED
                    )
                    updated_inc = await self.repo.set_incident_dispatch(
                        incident.id,
                        status=IncidentStatus.AMBULANCE_EN_ROUTE,
                        assigned_ambulance_id=amb.id,
                        estimated_eta_seconds=offer.eta_seconds,
                    )
                    assigned_payload = {
                        "incident_id": incident.id,
                        "call_sid": incident.exotel_call_sid,
                        "offer_id": offer.id,
                        "ambulance_id": amb.id,
                        "vehicle_number": amb.vehicle_number,
                        "ambulance_type": amb.ambulance_type.value,
                        "driver_name": amb.driver_name,
                        "driver_phone": amb.driver_phone,
                        "distance_meters": offer.distance_meters,
                        "eta_seconds": offer.eta_seconds,
                        "eta_minutes": max(1, round(offer.eta_seconds / 60)),
                    }
                    await self.ws_hub.broadcast_hospital(
                        incident.hospital_id, "ambulance.assigned", assigned_payload
                    )
                    await self._notify_voice_orchestrator(incident, assigned_payload)
                    return AllocationResult(
                        status="DISPATCHED",
                        incident=updated_inc or incident,
                        ambulance=dispatched_amb or amb,
                        offer=accepted_offer or offer,
                        attempts=attempts,
                    )

                final_status = OfferStatus.REJECTED if decision == "REJECT" else OfferStatus.TIMED_OUT
                if final_status == OfferStatus.REJECTED:
                    self._refused.add((incident.id, amb.id))
                await self.repo.update_offer_status(offer.id, final_status)
                await self.repo.update_ambulance_status(amb.id, AmbulanceStatus.AVAILABLE)
                fail_ev = "dispatch.offer_rejected" if final_status == OfferStatus.REJECTED else "dispatch.offer_timed_out"
                await self.ws_hub.broadcast_hospital(
                    incident.hospital_id,
                    fail_ev,
                    {"offer_id": offer.id, "incident_id": incident.id, "ambulance_id": amb.id},
                )
                if final_status == OfferStatus.TIMED_OUT:
                    await self.ws_hub.send_to_driver(
                        amb.id,
                        "dispatch.offer_cancelled",
                        {"offer_id": offer.id, "reason": "timeout"},
                    )
            finally:
                await self.locks.release_ambulance_lock(amb.id, lock_token)

        # All attempts exhausted or no available units -> critical hospital override alarm
        latest_inc = await self.repo.get_incident(incident.id) or incident
        if incident.id not in self._alarmed:  # once, not on every retry
            self._alarmed.add(incident.id)
            await self.ws_hub.broadcast_hospital(
                latest_inc.hospital_id,
                "dispatch.manual_intervention_required",
                {
                    "incident_id": latest_inc.id,
                    "call_sid": latest_inc.exotel_call_sid,
                    "triage_severity": latest_inc.triage_severity.value,
                    "attempts_made": len(attempts),
                    "reason": "No ambulance accepted within threshold" if attempts else "No available ambulances in radius",
                },
            )
        return AllocationResult(status="MANUAL_OVERRIDE_REQUIRED", incident=latest_inc, attempts=attempts)

    async def respond_to_offer(
        self,
        offer_id: str,
        ambulance_id: str,
        decision: str,
    ) -> DispatchOffer:
        """Record driver ACCEPT / REJECT decision and wake the waiting failover loop."""
        offer = await self.repo.get_offer(offer_id)
        if offer is None:
            raise KeyError(f"Unknown dispatch offer: {offer_id}")
        if offer.ambulance_id != ambulance_id:
            raise PermissionError("Offer does not belong to this ambulance")
        if offer.offer_status != OfferStatus.PENDING:
            return offer

        normalized = decision.strip().upper()
        if normalized not in {"ACCEPT", "REJECT"}:
            raise ValueError(f"Unsupported offer decision: {decision}")

        fut = self._pending_decisions.get(offer_id)
        if fut is not None and not fut.done():
            # Save before waking the waiter so this response already shows the decision.
            status = OfferStatus.ACCEPTED if normalized == "ACCEPT" else OfferStatus.REJECTED
            updated = await self.repo.update_offer_status(offer_id, status)
            fut.set_result(normalized)
            return updated or offer

        # Direct resolution if no waiter is currently attached
        if normalized == "ACCEPT":
            updated = await self.repo.update_offer_status(offer_id, OfferStatus.ACCEPTED)
            await self.repo.update_ambulance_status(ambulance_id, AmbulanceStatus.DISPATCHED)
            inc = await self.repo.set_incident_dispatch(
                offer.incident_id,
                status=IncidentStatus.AMBULANCE_EN_ROUTE,
                assigned_ambulance_id=ambulance_id,
                estimated_eta_seconds=offer.eta_seconds,
            )
            amb = await self.repo.get_ambulance(ambulance_id)
            if inc and amb:
                await self.ws_hub.broadcast_hospital(
                    inc.hospital_id,
                    "ambulance.assigned",
                    {
                        "incident_id": inc.id,
                        "call_sid": inc.exotel_call_sid,
                        "offer_id": offer.id,
                        "ambulance_id": amb.id,
                        "vehicle_number": amb.vehicle_number,
                        "ambulance_type": amb.ambulance_type.value,
                        "driver_name": amb.driver_name,
                        "driver_phone": amb.driver_phone,
                        "distance_meters": offer.distance_meters,
                        "eta_seconds": offer.eta_seconds,
                        "eta_minutes": max(1, round(offer.eta_seconds / 60)),
                    },
                )
            return updated or offer

        updated = await self.repo.update_offer_status(offer_id, OfferStatus.REJECTED)
        await self.repo.update_ambulance_status(ambulance_id, AmbulanceStatus.AVAILABLE)
        return updated or offer

    async def manual_reassign(
        self,
        incident_id: str,
        ambulance_id: str,
        reason: str = "manual_override",
    ) -> tuple[Incident, Ambulance]:
        """Manual hospital dispatcher override assigning a specific ambulance unit."""
        inc = await self.repo.get_incident(incident_id)
        if inc is None:
            raise KeyError(f"Unknown incident: {incident_id}")
        amb = await self.repo.get_ambulance(ambulance_id)
        if amb is None:
            raise KeyError(f"Unknown ambulance: {ambulance_id}")

        # Cancel any in-flight automatic failover loop for this incident
        running = self._active_tasks.pop(inc.id, None)
        if running is not None and not running.done():
            running.cancel()

        # Release previously assigned unit if different
        if inc.assigned_ambulance_id and inc.assigned_ambulance_id != ambulance_id:
            await self.repo.update_ambulance_status(inc.assigned_ambulance_id, AmbulanceStatus.AVAILABLE)

        eta_s = 360
        if inc.lat is not None and inc.lng is not None and amb.lat is not None and amb.lng is not None:
            eta_res = await self.eta.estimate_eta(amb.lat, amb.lng, inc.lat, inc.lng)
            eta_s = eta_res.eta_seconds

        updated_amb = await self.repo.update_ambulance_status(ambulance_id, AmbulanceStatus.DISPATCHED)
        updated_inc = await self.repo.set_incident_dispatch(
            inc.id,
            status=IncidentStatus.AMBULANCE_EN_ROUTE,
            assigned_ambulance_id=ambulance_id,
            estimated_eta_seconds=eta_s,
        )
        payload = {
            "incident_id": inc.id,
            "call_sid": inc.exotel_call_sid,
            "ambulance_id": amb.id,
            "vehicle_number": amb.vehicle_number,
            "ambulance_type": amb.ambulance_type.value,
            "driver_name": amb.driver_name,
            "driver_phone": amb.driver_phone,
            "eta_seconds": eta_s,
            "eta_minutes": max(1, round(eta_s / 60)),
            "reason": reason,
        }
        await self.ws_hub.broadcast_hospital(inc.hospital_id, "ambulance.assigned", payload)
        await self.ws_hub.send_to_driver(
            amb.id,
            "dispatch.assigned_manual",
            {
                "incident_id": inc.id,
                "lat": inc.lat,
                "lng": inc.lng,
                "address_text": inc.address_text or "",
                "triage_severity": inc.triage_severity.value,
                "injury_summary": inc.injury_summary or "",
                "caller_phone": inc.caller_phone,
            },
        )
        await self._notify_voice_orchestrator(updated_inc or inc, payload)
        return updated_inc or inc, updated_amb or amb

    async def _notify_voice_orchestrator(self, incident: Incident, payload: dict[str, Any]) -> None:
        base = self.settings.voice_orchestrator_url.strip().rstrip("/")
        if not base:
            return
        try:
            resp = await self._get_http_client().post(
                f"{base}/api/v1/sessions/{incident.exotel_call_sid}/dispatch-notify",
                json=payload,
                headers={"X-Service-Key": self.settings.service_key},
            )
            resp.raise_for_status()
        except Exception as exc:
            logger.error("Caller was not told about the ambulance, voice agent unreachable: %s", exc)
