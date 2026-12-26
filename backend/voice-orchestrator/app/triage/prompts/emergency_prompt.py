"""Dynamic Emotion-Assisted System Prompt builder (Section 5.3)."""

from __future__ import annotations

from pathlib import Path

from app.models import EMOTION_ADAPTATIONS, EmotionState, TriageRecord, TriageSeverity

_PROMPTS_DIR = Path(__file__).resolve().parent


def build_emergency_system_prompt(
    language: str,
    emotion_state: EmotionState,
    triage: TriageRecord | None = None,
) -> str:
    """Render the Section 5.3 Emotion-Assisted System Prompt with live call context."""
    template_name = "tamil_emergency.txt" if language.startswith("ta") else "multilingual_emergency.txt"
    template_path = _PROMPTS_DIR / template_name
    base_template = template_path.read_text(encoding="utf-8")

    rendered = (
        base_template.replace("{{language}}", language)
        .replace("{{emotion_state}}", emotion_state.value)
        .strip()
    )

    adaptation = EMOTION_ADAPTATIONS[emotion_state]
    lines = [rendered, "", f"Right now: {adaptation.conversational_strategy}"]

    if triage is not None:
        known: list[str] = []
        if triage.consciousness_status != "UNKNOWN":
            known.append(f"consciousness: {triage.consciousness_status}")
        if triage.breathing_status != "UNKNOWN":
            known.append(f"breathing: {triage.breathing_status}")
        if triage.bleeding_status != "UNKNOWN":
            known.append(f"bleeding: {triage.bleeding_status}")
        if triage.patient_count is not None:
            known.append(f"people hurt: {triage.patient_count}")
        if triage.suspected_injuries:
            known.append(f"injuries: {', '.join(triage.suspected_injuries)}")
        if triage.spoken_landmark or triage.location_status != "PENDING":
            known.append(f"location: {triage.address_text or triage.spoken_landmark or triage.location_status}")

        if triage.consciousness_status == "UNKNOWN":
            next_goal = "whether the patient is awake and responding"
        elif triage.breathing_status == "UNKNOWN":
            next_goal = "whether the patient is breathing normally"
        elif triage.bleeding_status == "UNKNOWN" and not triage.suspected_injuries:
            next_goal = "whether there is heavy bleeding or a serious injury"
        elif triage.patient_count is None and not triage.is_medical_cardiac_or_stroke():
            next_goal = "how many people are hurt"
        elif triage.location_status == "PENDING" and triage.sms_failures and not triage.sms_sent:
            next_goal = (
                "the exact address or nearest landmark"
                if not triage.spoken_landmark
                else "nothing; keep them company, the desk has their landmark"
            )
        elif triage.location_status == "PENDING":
            next_goal = "their location: they need to tap the SMS link and allow it"
        else:
            next_goal = "nothing more; keep them company and answer what they ask"

        if triage.assigned_ambulance:
            unit = triage.assigned_ambulance
            dispatch_rule = (
                f"Ambulance {unit.vehicle_number}, driver {unit.driver_name}, IS on the way, about {unit.eta_minutes} "
                "minutes. Tell them not to worry. Give the number or time if they ask."
            )
        elif triage.location_status == "PENDING":
            dispatch_rule = (
                "NO ambulance has been sent. NEVER say or imply that one is sent, started or coming. "
                "A spoken landmark is not enough: say the ambulance needs the location from the SMS link."
            )
        else:
            dispatch_rule = (
                "Location received but NO ambulance is assigned yet. Say you are arranging one. "
                "NEVER say it has been sent, started or is coming, and give no arrival time."
            )

        if triage.sms_failures and not triage.sms_sent and triage.location_status == "PENDING":
            dispatch_rule = (
                "NO ambulance has been sent. NEVER say one is sent or coming. The location SMS could NOT be sent: "
                "never mention an SMS or a link. Ask for the address and say the emergency desk is being told."
            )

        answered = [
            topic
            for topic, done in (
                ("breathing", triage.breathing_status != "UNKNOWN"),
                ("whether they are awake or can talk", triage.consciousness_status != "UNKNOWN"),
                ("bleeding", triage.bleeding_status != "UNKNOWN"),
            )
            if done
        ]
        if answered:
            lines.append(
                f"ALREADY ANSWERED. Do not ask or ask them to check again: {', '.join(answered)}. "
                "Only if they report a change. If nothing is left to ask, end without a question."
            )
        lines.append("Never give the same instruction two replies in a row.")
        if triage.location_status == "PENDING":
            lines.append(
                "If they say the link has not come or will not open, do not troubleshoot the phone: "
                "ask for the address and the nearest landmark so the desk can see it."
            )
        if triage.desk_alerted:
            lines.append("The emergency desk HAS received an urgent alert with what you know. You may say so once.")
        else:
            lines.append("The desk has not been alerted yet: do not say you have told anyone.")
        if triage.triage_severity == TriageSeverity.CRITICAL:
            lines.append(
                "LIFE IN DANGER NOW. Follow the LIFE IN DANGER rules: command first, under 18 words, no sympathy sentence."
            )
        if triage.sms_disabled and triage.location_status == "PENDING":
            dispatch_rule = (
                "NO ambulance has been sent yet. NEVER mention an SMS, message or link. NEVER say it is being sent, "
                "will leave, or is coming soon. The place must be found on the map first: say that, and get the area "
                "name and a well-known place nearby."
            )
            if triage.landmark_not_found:
                dispatch_rule += (
                    f" '{triage.landmark_not_found}' could NOT be found on the map. Say so and ask for the area name "
                    "or a bigger well-known place."
                )
            next_goal = "the area name and a well-known place nearby"
            lines.append(
                "THE PLACE COMES FIRST. One short question, under 15 words, only about where they are. Do not ask "
                "about breathing or bleeding in the same reply."
            )

        if triage.closing:
            lines.append(
                "THE CALL IS ENDING: the ambulance is assigned and they have been told. Reply in one short, warm "
                "sentence. Ask NO questions."
            )
        if (triage.patient_count or 0) >= 3:
            lines.append(
                f"MANY PEOPLE HURT ({triage.patient_count}). Tell them to also call 108 now for more ambulances, "
                "once. Ask them to keep the injured from moving and to start with those not breathing or bleeding heavily."
            )
        if triage.landmark_not_found and triage.location_status == "PENDING":
            lines.append("We still cannot place them: also tell them to call 108 while we keep trying.")
        if triage.sms_disabled:
            lines.append("There is NO SMS and NO link on this call. Never mention either one.")

        lines.extend(
            [
                f"You already know (do not ask again): {'; '.join(known) or 'nothing yet'}.",
                f"Still to find out, when the moment is right: {next_goal}.",
                f"The truth about help (never contradict this): {dispatch_rule}",
            ]
        )
    return "\n".join(lines)
