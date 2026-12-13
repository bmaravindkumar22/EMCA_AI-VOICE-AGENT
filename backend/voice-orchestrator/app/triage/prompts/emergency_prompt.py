"""Dynamic Emotion-Assisted System Prompt builder (Section 5.3)."""

from __future__ import annotations

from pathlib import Path

from app.models import EMOTION_ADAPTATIONS, EmotionState, TriageRecord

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
    lines = [
        rendered,
        "",
        "VOICE ADAPTATION DIRECTIVE:",
        f"- Pace: {adaptation.pace}x | Tone: {adaptation.tone} | Pause Sensitivity: {adaptation.pause_sensitivity}",
        f"- Strategy: {adaptation.conversational_strategy}",
    ]

    if triage is not None:
        confirmed: list[str] = []
        if triage.consciousness_status != "UNKNOWN":
            confirmed.append(f"Consciousness={triage.consciousness_status} (DO NOT ask if awake/conscious again)")
        if triage.breathing_status != "UNKNOWN":
            confirmed.append(f"Breathing={triage.breathing_status} (DO NOT ask if breathing again)")
        if triage.bleeding_status != "UNKNOWN":
            confirmed.append(f"Bleeding={triage.bleeding_status} (DO NOT ask about bleeding again)")
        if triage.patient_count is not None:
            confirmed.append(f"PatientCount={triage.patient_count} (DO NOT ask how many people again)")
        if "CHEST_PAIN" in triage.suspected_injuries or "CARDIAC_ARREST" in triage.suspected_injuries:
            confirmed.append("ChestPain/Cardiac already reported (DO NOT ask about chest pain again)")
        if "STROKE" in triage.suspected_injuries:
            confirmed.append("Stroke symptoms already reported (DO NOT re-ask)")
        if triage.spoken_landmark or triage.location_status != "PENDING":
            confirmed.append(
                f"Location={triage.address_text or triage.spoken_landmark or triage.location_status}"
            )

        if triage.consciousness_status == "UNKNOWN":
            next_goal = "Ask ONLY if the patient is conscious and responding (1 short question)."
        elif triage.breathing_status == "UNKNOWN":
            next_goal = "Ask ONLY if the patient is breathing normally (1 short question)."
        elif triage.bleeding_status == "UNKNOWN" and not triage.suspected_injuries:
            next_goal = "Ask ONLY if there is heavy bleeding or major injury (1 short question)."
        elif triage.patient_count is None and not triage.is_medical_cardiac_or_stroke():
            next_goal = "Ask ONLY how many people are injured (1 short question)."
        elif triage.location_status == "PENDING" and not triage.spoken_landmark:
            next_goal = "Ask ONLY to open the SMS link and allow location access."
        else:
            next_goal = "Reassure calmly and instruct them to remain with the patient; do not repeat answered questions."

        has_bleeding = triage.bleeding_status in {"MODERATE", "HEAVY"} or any(
            "BLEEDING" in i for i in triage.suspected_injuries
        )
        first_aid_rule = (
            "Bleeding confirmed: you may give 1 short cloth-pressure instruction."
            if has_bleeding
            else "NO bleeding confirmed yet: do NOT give bleeding/cloth-pressure first-aid."
        )

        lines.extend(
            [
                "",
                "CURRENT LIVE CALL STATE:",
                f"- SMS Location Sent: {triage.sms_sent} | Location Status: {triage.location_status}",
                f"- Consciousness: {triage.consciousness_status} | Breathing: {triage.breathing_status}",
                f"- Bleeding: {triage.bleeding_status} | Injuries: {triage.suspected_injuries or 'Unknown'}",
                f"- Patient Count: {triage.patient_count if triage.patient_count is not None else 'Unknown'}",
                f"- Missing Slots: {', '.join(triage.missing_triage_slots()) or 'None'}",
                f"- Assigned Ambulance: {triage.assigned_ambulance.vehicle_number if triage.assigned_ambulance else 'Not yet'}",
                "",
                "STRICT TURN CONSTRAINTS:",
                f"- CONFIRMED FACTS (NEVER RE-ASK): {'; '.join(confirmed) if confirmed else 'None yet'}",
                f"- YOUR SINGLE NEXT QUESTION GOAL: {next_goal}",
                f"- FIRST-AID RULE: {first_aid_rule}",
            ]
        )
    return "\n".join(lines)
