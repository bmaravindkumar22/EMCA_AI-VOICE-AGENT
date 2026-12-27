"""Unit tests for Nearest Ambulance Allocation, Distributed Locks, ALS/ICU Priority, and Failover."""

from __future__ import annotations

import asyncio
import sys
import unittest
from datetime import timedelta
from pathlib import Path

_DISPATCH_DIR = Path(__file__).resolve().parents[1]
if str(_DISPATCH_DIR) not in sys.path:
    sys.path.insert(0, str(_DISPATCH_DIR))

from app.config import Settings
from app.models.schemas import (
    AmbulanceStatus,
    IncidentCreateRequest,
    IncidentTriagePatch,
    LocationStatus,
    OfferStatus,
    TriageSeverity,
)
from app.services.allocator import AmbulanceAllocator
from app.services.ws_hub import DispatchWebSocketHub
from tests.fakes import FakeETA, InMemoryDispatchRepository, InMemoryLockAndTokenStore


class TestAmbulanceAllocator(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = Settings(
            offer_timeout_seconds=0.15,
            max_dispatch_attempts=3,
        )
        self.repo = InMemoryDispatchRepository()
        self.locks = InMemoryLockAndTokenStore()
        self.eta = FakeETA(self.settings)
        self.hub = DispatchWebSocketHub()
        self.allocator = AmbulanceAllocator(
            settings=self.settings,
            repo=self.repo,
            locks=self.locks,
            eta=self.eta,
            ws_hub=self.hub,
        )

    def tearDown(self) -> None:
        asyncio.run(self.allocator.aclose())
        asyncio.run(self.eta.aclose())

    def test_distributed_lock_prevents_double_booking(self) -> None:
        async def _run() -> None:
            tok1 = await self.locks.acquire_ambulance_lock("amb-1", ttl_seconds=10)
            self.assertIsNotNone(tok1)
            tok2 = await self.locks.acquire_ambulance_lock("amb-1", ttl_seconds=10)
            self.assertIsNone(tok2)
            # Wrong owner token cannot release lock
            await self.locks.release_ambulance_lock("amb-1", "wrong-token")
            self.assertIsNone(await self.locks.acquire_ambulance_lock("amb-1", ttl_seconds=10))
            await self.locks.release_ambulance_lock("amb-1", tok1 or "")
            tok3 = await self.locks.acquire_ambulance_lock("amb-1", ttl_seconds=10)
            self.assertIsNotNone(tok3)

        asyncio.run(_run())

    def test_critical_case_prefers_als_over_closer_bls_and_handles_reject_failover(self) -> None:
        async def _run() -> None:
            inc = await self.repo.create_incident(
                IncidentCreateRequest(exotel_call_sid="call-crit-1", caller_phone="+919840011111")
            )
            await self.repo.update_incident_triage(
                inc.id,
                IncidentTriagePatch(triage_severity=TriageSeverity.CRITICAL),
            )
            # Coordinates right next to BLS amb-102 (13.0604, 80.2496)
            await self.repo.set_incident_location(
                inc.id,
                lat=13.0610,
                lng=80.2500,
                accuracy_m=6.0,
                address_text="Nungambakkam High Road",
                location_status=LocationStatus.RECEIVED,
            )

            alloc_task = asyncio.create_task(self.allocator.allocate_for_incident(inc.id))
            # Wait for 1st offer (should be ALS amb-101, not BLS amb-102!)
            for _ in range(30):
                offers = await self.repo.list_offers_for_incident(inc.id)
                if offers:
                    break
                await asyncio.sleep(0.01)

            offers = await self.repo.list_offers_for_incident(inc.id)
            self.assertEqual(len(offers), 1)
            first_offer = offers[0]
            self.assertEqual(first_offer.ambulance_id, "22222222-2222-2222-2222-222222222101")

            # Driver 1 rejects -> failover immediately offers to next ALS/ICU (amb-103)
            await self.allocator.respond_to_offer(first_offer.id, first_offer.ambulance_id, "REJECT")

            for _ in range(30):
                offers = await self.repo.list_offers_for_incident(inc.id)
                if len(offers) >= 2:
                    break
                await asyncio.sleep(0.01)

            self.assertGreaterEqual(len(offers), 2)
            second_offer = offers[1]
            self.assertEqual(second_offer.ambulance_id, "22222222-2222-2222-2222-222222222103")
            await self.allocator.respond_to_offer(second_offer.id, second_offer.ambulance_id, "ACCEPT")

            result = await alloc_task
            self.assertEqual(result.status, "DISPATCHED")
            self.assertIsNotNone(result.ambulance)
            assert result.ambulance is not None
            self.assertEqual(result.ambulance.id, "22222222-2222-2222-2222-222222222103")
            self.assertEqual(result.ambulance.status, AmbulanceStatus.DISPATCHED)

            # First ambulance was returned to AVAILABLE after rejection
            first_amb = await self.repo.get_ambulance(first_offer.ambulance_id)
            assert first_amb is not None
            self.assertEqual(first_amb.status, AmbulanceStatus.AVAILABLE)

        asyncio.run(_run())

    def test_timeout_failover_exhaustion_triggers_manual_override_required(self) -> None:
        async def _run() -> None:
            inc = await self.repo.create_incident(
                IncidentCreateRequest(exotel_call_sid="call-timeout-1", caller_phone="+919840022222")
            )
            await self.repo.set_incident_location(
                inc.id,
                lat=13.0827,
                lng=80.2707,
                accuracy_m=8.0,
                address_text="Chennai Central",
                location_status=LocationStatus.RECEIVED,
            )

            result = await self.allocator.allocate_for_incident(inc.id)
            self.assertEqual(result.status, "MANUAL_OVERRIDE_REQUIRED")
            self.assertEqual(len(result.attempts), 3)
            for offer in result.attempts:
                latest = await self.repo.get_offer(offer.id)
                assert latest is not None
                self.assertEqual(latest.offer_status, OfferStatus.TIMED_OUT)

            # All offered units returned to AVAILABLE
            for amb in await self.repo.list_ambulances():
                self.assertEqual(amb.status, AmbulanceStatus.AVAILABLE)

        asyncio.run(_run())

    def test_demo_mode_accepts_without_a_driver_and_keeps_the_unit_free(self) -> None:
        async def _run() -> None:
            self.allocator.settings = Settings(auto_accept_seconds=0.05)
            for amb in await self.repo.list_ambulances():
                amb.last_heartbeat_at -= timedelta(days=1)  # no driver app running
            for n in range(5):  # more calls than there are ambulances
                inc = await self.repo.create_incident(
                    IncidentCreateRequest(exotel_call_sid=f"call-demo-{n}", caller_phone="+919840033333")
                )
                await self.repo.set_incident_location(
                    inc.id,
                    lat=13.0827,
                    lng=80.2707,
                    accuracy_m=8.0,
                    address_text="Chennai Central",
                    location_status=LocationStatus.RECEIVED,
                )
                result = await self.allocator.allocate_for_incident(inc.id)
                self.assertEqual(result.status, "DISPATCHED")
                self.assertEqual(result.offer.offer_status, OfferStatus.ACCEPTED)

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
