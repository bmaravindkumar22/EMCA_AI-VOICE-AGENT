"""Emotion-assisted emergency triage conversation engine (Phase 1 Tamil/Tanglish + Phase 2 Hindi/English)."""

from __future__ import annotations

import json
import re
import urllib.request
from dataclasses import dataclass, field
from typing import Any

from app.adapters.aws_bedrock_llm import AWSBedrockNovaAdapter
from app.adapters.sarvam_stt_tts import SarvamSpeechAdapter
from app.config import Settings
from app.models import AmbulanceAllocation, EmotionAssessment, EmotionState, TriageRecord
from app.triage.prompts.emergency_prompt import build_emergency_system_prompt
from app.triage.tools import TriageToolRegistry


@dataclass
class AgentReply:
    """Spoken agent reply plus English dashboard translation and tool side-effects."""

    text_spoken: str
    text_english: str
    language: str
    emotion_state: EmotionState
    pace: float
    tone: str
    pause_sensitivity: str
    tool_calls: list[str] = field(default_factory=list)
    system_prompt_snapshot: str = ""
    llm_provider: str = "deterministic_clinical"


_TANGLISH_MARKERS = (
    "aiyo", "ayyo", "ratham", "moochu", "seekiram", "sikiram", "vanga", "vaanga",
    "kapathunga", "kaapathunga", "mayangitanga", "mayangitaan", "mayangitaaru",
    "mayakama", "mayakkam", "suyaninaivu", "ninaivu", "anna", "akka", "thatha",
    "amma", "appa", "enga", "unga", "avanga", "iruku", "irukku", "irukaaru",
    "irukanga", "irukaru", "pesuranga", "pesuraaru", "pesuthu", "muzhichirukanga",
    "aayiduchu", "aaiduchu", "aagiduchu", "vandhuruchi", "poguthu", "varuthu",
    "varala", "vidala", "breething", "paravala", "onnum",
    "per", "paer", "peru", "pakkathula", "theriyala", "pesa mudiyala", "valikuthu",
    "venum", "thaan", "than", "matum", "mattum", "illa", "seri", "sari", "aama",
    "ama", "madhuravoyal", "maduravoyal", "erikarai", "nerkundram",
)

_HINGLISH_MARKERS = ("khoon", "saans", "jaldi", "bachao", "madad", "behosh", "dilli", "bhaiya", "nahi", "haan")

_ENGLISH_STRONG_WORDS = {
    "the", "is", "are", "was", "were", "patient", "there", "accident", "bleeding",
    "conscious", "unconscious", "breathing", "please", "ambulance", "injured",
    "people", "person", "where", "what", "help", "fracture", "leg", "head",
    "chest", "pain", "hospital", "hurry", "my", "he", "she", "they", "not",
    "heart", "attack", "stroke", "collapsed", "normally", "responding",
    "father", "mother", "husband", "wife", "brother", "sister", "cardiac",
    "dizzy", "drooping", "slurred", "emergency", "location", "yes", "no", "ok", "okay",
}


def detect_language(text: str, current_lang: str = "ta-IN") -> str:
    """Detect Tamil/Tanglish vs Hindi vs English without flipping on Tanglish place names."""
    if not text.strip():
        return current_lang
    # Tamil Unicode block: U+0B80..U+0BFF
    if any("\u0b80" <= ch <= "\u0bff" for ch in text):
        return "ta-IN"
    # Devanagari block: U+0900..U+097F
    if any("\u0900" <= ch <= "\u097f" for ch in text):
        return "hi-IN"

    lower = text.lower()
    words = set(re.findall(r"[a-z]+", lower))
    if any(m in lower for m in _TANGLISH_MARKERS):
        return "ta-IN"

    if any(m in lower for m in _HINGLISH_MARKERS):
        return "hi-IN"

    # Switch to en-IN only when utterance looks genuinely English (avoid flipping on single local names)
    en_hits = len(words & _ENGLISH_STRONG_WORDS)
    if en_hits >= 2 or (not current_lang.startswith(("ta", "hi")) and len(words) >= 1):
        return "en-IN"
    return current_lang


def extract_triage_facts(text: str) -> dict[str, Any]:
    """Extract structured clinical triage slots from Tamil, Tanglish, Hindi, or English speech."""
    lower = text.lower()
    updates: dict[str, Any] = {}
    injuries: list[str] = []
    hazards: list[str] = []

    # 1. Consciousness & Breathing
    if any(p in lower for p in ("மூச்சு விடல", "மூச்சு நின்னுடுச்சு", "விடல", "சரியா இல்ல", "moochu vidala", "moochu varala", "not breathing", "stopped breathing", "no breathing", "not breathing normally", "saans nahi", "सांस नहीं")):
        updates["breathing_status"] = "NOT_BREATHING"
    elif any(p in lower for p in ("மூச்சு திணறுது", "moochu thinaruthu", "hard to breathe", "difficult to breathe", "gasping", "labored")):
        updates["breathing_status"] = "LABORED"
    elif any(p in lower for p in ("மூச்சு விடுறாங்க", "மூச்சு விடுறாரு", "மூச்சு இருக்கு", "மூச்சு சாதாரணமா", "நல்லா விடுறாங்க", "moochu viduranga", "moochu vidrar", "moochu iruku", "moochu irukku", "moochu nalla", "breathing normally", "breathing ok", "is breathing", "yes breathing", "breathing", "breething", "breethiong", "saans le raha", "सांस ले रहा")):
        if "not breathing" not in lower and "no breathing" not in lower:
            updates["breathing_status"] = "BREATHING"

    if any(p in lower for p in ("மயங்கிட்டாங்க", "மயக்கமா", "பேசல", "சுயநினைவு இல்ல", "பதில் சொல்லல", "பதில் இல்ல", "mayangitanga", "mayangitaan", "mayangitaaru", "mayakama", "suyaninaivu illa", "ninaivu illa", "pesala", "unconscious", "unconcious", "fainted", "collapsed", "not responding", "no response", "passed out", "behosh", "बेहोश")):
        updates["consciousness_status"] = "UNCONSCIOUS"
    elif any(p in lower for p in ("பேசுறாங்க", "சுயநினைவு இருக்கு", "நினைவு இருக்கு", "கண் திறந்து", "பதில் சொல்லுறா", "பதில் சொல்றாங்க", "இருக்காங்க", "pesuranga", "pesuraaru", "pesraanga", "kan muzhichirukanga", "kan thiranthu", "mayakam illa", "mayakkam illa", "suyaninaivu iruku", "ninaivu iruku", "ninaivu irukku", "conscious", "concious", "awake", "talking", "responding", "eye open")):
        updates["consciousness_status"] = "CONSCIOUS"

    # Quick Yes/No handling when caller answers short affirmative/negative
    stripped = lower.strip(" .,!?")
    if stripped in {"yes", "yeah", "yes he is", "yes she is", "yes they are", "ama", "aama", "ஆமா", "ஆமாம்", "இருக்கு", "haan", "हाँ"} or re.match(r"^(?:yes|yeah|ஆமா|ஆமாம்|aama)\b", stripped):
        updates["_affirmative"] = True
    elif stripped in {"no", "no he is not", "no he isn't", "no she is not", "no she isn't", "illa", "illai", "இல்ல", "இல்லை", "இல்லங்க", "nahi", "नहीं"} or re.match(r"^(?:no|illa|illai|இல்ல|இல்லை|இல்லங்க)\b", stripped):
        updates["_negative"] = True

    # 2. Bleeding & Injury Type (check negations first)
    if any(p in lower for p in ("no heavy bleeding", "no bleeding", "not bleeding", "ரத்தம் இல்ல", "ரத்தம் வரல", "ratham illa", "ratham illai", "ratham varala", "blood illa", "blood varala", "bleeding illa")):
        updates["bleeding_status"] = "NONE"
    elif any(p in lower for p in ("ரத்தம் கொட்டுது", "ratham kottuthu", "ratham poguthu", "romba ratham", "romba blood", "so much blood", "bleeding heavily", "bleeding a lot", "heavy bleeding", "bahut khoon", "खून बह रहा")):
        updates["bleeding_status"] = "HEAVY"
        injuries.append("HEAVY_BLEEDING")
    elif any(p in lower for p in ("ரத்தம்", "ratham", "blood", "bleeding", "khoon")):
        updates["bleeding_status"] = "MODERATE"
        injuries.append("BLEEDING")

    if any(p in lower for p in ("தலை", "thalai", "head injury", "head bleeding", "head hit")):
        injuries.append("HEAD_TRAUMA")
    if any(p in lower for p in ("stroke", "face drooping", "slurred speech", "paralysis", "one side weak", "பக்கவாதம்", "முகம் கோணுது", "கை கால் வரல", "கை கால் மதமதப்பு")):
        injuries.append("STROKE")
    if any(p in lower for p in ("எலும்பு", "odanjiduchu", "fracture", "broken bone", "broken leg", "broken arm")):
        injuries.append("FRACTURE")
    if any(p in lower for p in ("தீக்காயம்", "burn", "fire injury")):
        injuries.append("BURNS")
    if any(p in lower for p in ("heart attack", "cardiac arrest", "மாரடைப்பு", "ஹார்ட் அட்டாக்", "हार्ट अटैक")):
        injuries.append("CARDIAC_ARREST")
    if any(p in lower for p in ("நெஞ்சு வலி", "நெஞ்சு வலிக்கிது", "nenju vali", "nenju valikuthu", "chest pain", "chest tightness", "सीने में दर्द")):
        injuries.append("CHEST_PAIN")
    if any(p in lower for p in ("விபத்து", "accident", "bike", "car", "bus", "lorry")):
        injuries.append("ROAD_TRAUMA")

    if injuries:
        updates["suspected_injuries"] = injuries
        if any(i in {"CHEST_PAIN", "CARDIAC_ARREST", "STROKE"} for i in injuries) and "patient_count" not in updates:
            updates["patient_count"] = 1

    # 3. Patient count
    digit_match = re.search(r"\b(\d{1,2})\s*(?:people|persons|patients|victims|victim|members|member|injured|per|paer|peru|than|thaan|பேர்|log|लोग)\b", lower)
    if digit_match:
        count = int(digit_match.group(1))
        if 1 <= count <= 30:
            updates["patient_count"] = count
    else:
        word_counts = {
            "one person": 1, "one patient": 1, "only one": 1, "single": 1, "oruthar": 1, "ஒருத்தர்": 1,
            "matum thaan": 1, "mattum thaan": 1, "mattum": 1,
            "two people": 2, "two persons": 2, "two patients": 2, "both": 2, "rendu": 2, "ரெண்டு": 2, "இரண்டு": 2,
            "three people": 3, "three patients": 3, "moonu": 3, "மூணு": 3,
            "four people": 4, "four patients": 4, "naalu": 4, "நாலு": 4,
        }
        for phrase, val in word_counts.items():
            if phrase in lower:
                updates["patient_count"] = val
                break

    # 4. Hazards
    if any(p in lower for p in ("மாட்டிக்கிட்டாங்க", "trapped", "stuck", "pinned")):
        hazards.append("TRAPPED_IN_VEHICLE")
    if any(p in lower for p in ("தீ", "fire", "smoke", "petrol", "fuel")):
        hazards.append("FIRE_OR_FUEL_LEAK")
    if any(p in lower for p in ("highway", "நெடுஞ்சாலை", "traffic", "middle of road")):
        hazards.append("HIGHWAY_TRAFFIC")
    if hazards:
        updates["hazards"] = hazards

    # 5. Landmark fallback
    landmark_match = re.search(
        r"(?<![A-Za-z0-9\u0b80-\u0bff])(?:near|opposite|opp|at|pakkathula|பக்கத்துல|அருகில்)\s+([A-Za-z0-9\u0b80-\u0bff\s]{3,40})",
        text,
        re.IGNORECASE,
    )
    if landmark_match:
        updates["spoken_landmark"] = landmark_match.group(0).strip()

    return updates


class TriageConversationEngine:
    """Produces <25-word emotion-adapted emergency voice replies and drives triage tools."""

    def __init__(
        self,
        settings: Settings,
        tools: TriageToolRegistry,
        sarvam_adapter: SarvamSpeechAdapter | None = None,
        bedrock_adapter: AWSBedrockNovaAdapter | None = None,
    ) -> None:
        self.settings = settings
        self.tools = tools
        self.sarvam = sarvam_adapter or SarvamSpeechAdapter(settings)
        self.bedrock = bedrock_adapter or AWSBedrockNovaAdapter(settings)
        self._last_question_slot: dict[str, str] = {}
        self._history: dict[str, list[dict[str, str]]] = {}

    def initial_greeting(self, record: TriageRecord) -> AgentReply:
        """Instant <1s greeting upon Exotel/Browser WebSocket call start."""
        lang = record.language
        if lang.startswith("ta"):
            spoken = "வணக்கம்! இது MECA அவசர மருத்துவ உதவி மையம். உங்களுக்கு எப்படி உதவலாம்?"
            english = "Hello! This is MECA Emergency Medical Assistance Centre. How can I help you?"
        elif lang.startswith("hi"):
            spoken = "नमस्ते! यह MECA आपातकालीन चिकित्सा सहायता केंद्र है। मैं आपकी क्या मदद कर सकती हूँ?"
            english = "Hello! This is MECA Emergency Medical Assistance Centre. How can I help you?"
        else:
            spoken = "Hello! This is MECA Emergency Medical Assistance Centre. How can I help you?"
            english = spoken

        prompt_snapshot = build_emergency_system_prompt(lang, record.emotion_state, record)
        return AgentReply(
            text_spoken=spoken,
            text_english=english,
            language=lang,
            emotion_state=record.emotion_state,
            pace=1.0,
            tone="warm_efficient",
            pause_sensitivity="normal",
            system_prompt_snapshot=prompt_snapshot,
        )

    def _prepare_turn_and_tools(
        self,
        record: TriageRecord,
        caller_text: str,
        assessment: EmotionAssessment,
    ) -> tuple[list[str], bool]:
        """Run language detection, deterministic slot extraction, and Priority 3(a) SMS send."""
        call_id = record.exotel_call_sid
        tool_calls: list[str] = []

        if not record.lock_language:
            detected_lang = detect_language(caller_text, record.language)
            record.language = detected_lang
        record.emotion_state = assessment.state
        record.emotion_score = assessment.combined_distress_score

        facts = extract_triage_facts(caller_text)
        last_slot = self._last_question_slot.get(call_id)
        is_aff = facts.pop("_affirmative", False)
        is_neg = facts.pop("_negative", False)
        if is_aff:
            if last_slot == "consciousness":
                facts.setdefault("consciousness_status", "CONSCIOUS")
            elif last_slot == "breathing":
                facts.setdefault("breathing_status", "BREATHING")
            elif last_slot == "consciousness_breathing":
                facts.setdefault("consciousness_status", "CONSCIOUS")
                facts.setdefault("breathing_status", "BREATHING")
        elif is_neg:
            if last_slot == "consciousness":
                facts.setdefault("consciousness_status", "UNCONSCIOUS")
            elif last_slot == "breathing":
                facts.setdefault("breathing_status", "NOT_BREATHING")
            elif last_slot == "consciousness_breathing":
                facts.setdefault("consciousness_status", "UNCONSCIOUS")
                facts.setdefault("breathing_status", "NOT_BREATHING")

        if facts:
            self.tools.upsert_triage_record(call_id, facts)
            tool_calls.append(f"upsert_triage_record({list(facts.keys())})")

        sms_just_sent = False
        if not record.sms_sent:
            sms_res = self.tools.send_location_sms(call_id, record.caller_phone, record.language)
            if not sms_res.get("already_sent"):
                sms_just_sent = True
                tool_calls.append(f"send_location_sms({sms_res['location_url']})")

        return tool_calls, sms_just_sent

    def _record_history_turn(self, call_id: str, user_text: str, assistant_text: str) -> None:
        hist = self._history.setdefault(call_id, [])
        if user_text.strip():
            hist.append({"role": "user", "content": user_text.strip()})
        if assistant_text.strip():
            hist.append({"role": "assistant", "content": assistant_text.strip()})
        if len(hist) > 12:
            del hist[:-12]

    def _apply_llm_triage_updates(
        self,
        call_id: str,
        raw_updates: Any,
        tool_calls: list[str],
    ) -> None:
        if not isinstance(raw_updates, dict):
            return
        allowed: dict[str, Any] = {}
        for key in ("consciousness_status", "breathing_status", "bleeding_status", "patient_count", "spoken_landmark"):
            val = raw_updates.get(key)
            if val not in (None, "", "UNKNOWN"):
                allowed[key] = val
        for list_key in ("suspected_injuries", "hazards"):
            val = raw_updates.get(list_key)
            if isinstance(val, list) and val:
                allowed[list_key] = [str(x) for x in val if x]
        if allowed:
            self.tools.upsert_triage_record(call_id, allowed)
            tool_calls.append(f"upsert_triage_record({list(allowed.keys())})")

    def handle_caller_turn(
        self,
        record: TriageRecord,
        caller_text: str,
        assessment: EmotionAssessment,
    ) -> AgentReply:
        """Process caller utterance synchronously, execute tools, and craft emotion-adapted spoken response."""
        call_id = record.exotel_call_sid
        tool_calls, sms_just_sent = self._prepare_turn_and_tools(record, caller_text, assessment)

        if self.settings.enable_live_llm and self.settings.sarvam_configured and caller_text.strip():
            llm_reply = self._try_sarvam_llm(record, caller_text, assessment)
            if llm_reply is not None:
                self._record_history_turn(call_id, caller_text, llm_reply)
                return AgentReply(
                    text_spoken=llm_reply,
                    text_english=llm_reply,
                    language=record.language,
                    emotion_state=assessment.state,
                    pace=assessment.adaptation.pace,
                    tone=assessment.adaptation.tone,
                    pause_sensitivity=assessment.adaptation.pause_sensitivity,
                    tool_calls=tool_calls,
                    system_prompt_snapshot=build_emergency_system_prompt(record.language, assessment.state, record),
                    llm_provider="sarvam_llm",
                )

        spoken, english, asked_slot = self._compose_clinical_reply(
            record=record,
            caller_text=caller_text,
            assessment=assessment,
            sms_just_sent=sms_just_sent,
        )
        if asked_slot:
            self._last_question_slot[call_id] = asked_slot
        self._record_history_turn(call_id, caller_text, spoken)

        prompt_snapshot = build_emergency_system_prompt(record.language, assessment.state, record)
        return AgentReply(
            text_spoken=spoken,
            text_english=english,
            language=record.language,
            emotion_state=assessment.state,
            pace=assessment.adaptation.pace,
            tone=assessment.adaptation.tone,
            pause_sensitivity=assessment.adaptation.pause_sensitivity,
            tool_calls=tool_calls,
            system_prompt_snapshot=prompt_snapshot,
        )

    async def async_handle_caller_turn(
        self,
        record: TriageRecord,
        caller_text: str,
        assessment: EmotionAssessment,
    ) -> AgentReply:
        """Async turn handler routing Phase 1 (Sarvam) & Phase 2 (AWS Bedrock Nova) with deterministic fallback."""
        call_id = record.exotel_call_sid
        tool_calls, sms_just_sent = self._prepare_turn_and_tools(record, caller_text, assessment)

        in_cardiac_stroke_triage = record.is_medical_cardiac_or_stroke() and (
            record.consciousness_status == "UNKNOWN"
            or record.breathing_status == "UNKNOWN"
            or record.location_status == "PENDING"
        )
        if (
            self.settings.enable_live_llm
            and caller_text.strip()
            and assessment.state != EmotionState.SHOCK_SILENT
            and not in_cardiac_stroke_triage
        ):
            llm_result = await self._async_try_live_llm(record, caller_text, assessment, sms_just_sent)
            if llm_result is not None:
                spoken, english, provider, triage_updates = llm_result
                self._apply_llm_triage_updates(call_id, triage_updates, tool_calls)
                if not self._reply_repeats_confirmed_slot(spoken, record) and not self._is_duplicate_of_last_agent_turn(
                    spoken, call_id
                ):
                    self._record_history_turn(call_id, caller_text, spoken)
                    return AgentReply(
                        text_spoken=spoken,
                        text_english=english,
                        language=record.language,
                        emotion_state=assessment.state,
                        pace=assessment.adaptation.pace,
                        tone=assessment.adaptation.tone,
                        pause_sensitivity=assessment.adaptation.pause_sensitivity,
                        tool_calls=tool_calls,
                        system_prompt_snapshot=build_emergency_system_prompt(record.language, assessment.state, record),
                        llm_provider=provider,
                    )

        spoken, english, asked_slot = self._compose_clinical_reply(
            record=record,
            caller_text=caller_text,
            assessment=assessment,
            sms_just_sent=sms_just_sent,
        )
        if asked_slot:
            self._last_question_slot[call_id] = asked_slot
        self._record_history_turn(call_id, caller_text, spoken)

        prompt_snapshot = build_emergency_system_prompt(record.language, assessment.state, record)
        return AgentReply(
            text_spoken=spoken,
            text_english=english,
            language=record.language,
            emotion_state=assessment.state,
            pace=assessment.adaptation.pace,
            tone=assessment.adaptation.tone,
            pause_sensitivity=assessment.adaptation.pause_sensitivity,
            tool_calls=tool_calls,
            system_prompt_snapshot=prompt_snapshot,
        )

    def format_dispatch_assigned_reply(
        self,
        record: TriageRecord,
        allocation: AmbulanceAllocation,
        *,
        include_location_lock: bool = False,
        address_text: str = "",
    ) -> AgentReply:
        """Build localized spoken confirmation once an ambulance unit is assigned."""
        lang = record.language
        addr = address_text or record.address_text or "your location"
        if include_location_lock:
            if lang.startswith("ta"):
                spoken = (
                    f"நன்றி. உங்க லொகேஷன் ({addr}) கிடைச்சிடுச்சு. "
                    f"தயவுசெய்து பதற்றப்படாம நோயாளி பக்கத்துல இருங்க. ஆம்புலன்ஸ் {allocation.vehicle_number} {allocation.eta_minutes} நிமிஷத்துல வந்துடும்."
                )
                english = (
                    f"Thank you. We have received your location ({addr}). Please don't worry. "
                    f"Stay calm and remain with the patient. Ambulance {allocation.vehicle_number} ({allocation.ambulance_type}) arrives in {allocation.eta_minutes} mins."
                )
            elif lang.startswith("hi"):
                spoken = (
                    f"धन्यवाद, हमें आपकी लोकेशन ({addr}) मिल गई है। घबराएँ नहीं, मरीज़ के पास रहें। "
                    f"एम्बुलेंस {allocation.vehicle_number} {allocation.eta_minutes} मिनट में पहुँच जाएगी।"
                )
                english = (
                    f"Thank you. We have received your location ({addr}). Please don't worry. "
                    f"Stay calm and remain with the patient. Ambulance {allocation.vehicle_number} arrives in {allocation.eta_minutes} mins."
                )
            else:
                spoken = (
                    "Thank you. We have received your location. Please don't worry. "
                    f"Stay calm and remain with the patient. We have dispatched ambulance {allocation.vehicle_number}, arriving in {allocation.eta_minutes} minutes."
                )
                english = spoken
        else:
            if lang.startswith("ta"):
                spoken = (
                    f"ஆம்புலன்ஸ் {allocation.vehicle_number} கிளம்பிடுச்சு, "
                    f"சுமார் {allocation.eta_minutes} நிமிஷத்துல வந்துடும். தயவுசெய்து நோயாளி பக்கத்துல இருங்க."
                )
                english = (
                    f"Ambulance {allocation.vehicle_number} ({allocation.ambulance_type}) is dispatched, "
                    f"arriving in {allocation.eta_minutes} minutes. Please stay calm and remain with the patient."
                )
            elif lang.startswith("hi"):
                spoken = (
                    f"एम्बुलेंस {allocation.vehicle_number} निकल चुकी है, "
                    f"लगभग {allocation.eta_minutes} मिनट में पहुँच जाएगी। कृपया मरीज़ के पास रहें।"
                )
                english = (
                    f"Ambulance {allocation.vehicle_number} ({allocation.ambulance_type}) is dispatched, "
                    f"arriving in {allocation.eta_minutes} minutes. Please remain with the patient."
                )
            else:
                spoken = (
                    "Please don't worry. Stay calm and remain with the patient. "
                    f"Ambulance {allocation.vehicle_number} has been dispatched and will arrive in {allocation.eta_minutes} minutes."
                )
                english = spoken

        adaptation = self._get_adaptation(record.emotion_state)
        return AgentReply(
            text_spoken=spoken,
            text_english=english,
            language=lang,
            emotion_state=record.emotion_state,
            pace=adaptation.pace,
            tone=adaptation.tone,
            pause_sensitivity=adaptation.pause_sensitivity,
            tool_calls=[f"allocate_nearest_ambulance({allocation.vehicle_number}, eta={allocation.eta_minutes}m)"],
            system_prompt_snapshot=build_emergency_system_prompt(lang, record.emotion_state, record),
        )

    def format_location_pending_dispatch_reply(
        self,
        record: TriageRecord,
        address_text: str,
    ) -> AgentReply:
        """Immediate spoken acknowledgement while dispatch-api allocates & awaits driver acceptance."""
        lang = record.language
        if lang.startswith("ta"):
            spoken = (
                "நன்றி. உங்க லொகேஷன் கிடைச்சிடுச்சு. தயவுசெய்து பதற்றப்படாம நோயாளி பக்கத்துல இருங்க. "
                "உடனடியா அவசர மருத்துவ உதவியை ஏற்பாடு பண்றோம்."
            )
            english = (
                "Thank you. We have received your location. Please don't worry. "
                "Stay calm and remain with the patient. We are arranging emergency medical assistance for you."
            )
        elif lang.startswith("hi"):
            spoken = (
                "धन्यवाद, हमें आपकी लोकेशन मिल गई है। कृपया घबराएँ नहीं और मरीज़ के पास रहें। "
                "हम तुरंत आपातकालीन चिकित्सा सहायता भेज रहे हैं।"
            )
            english = (
                "Thank you. We have received your location. Please don't worry. "
                "Stay calm and remain with the patient. We are arranging emergency medical assistance for you."
            )
        else:
            spoken = (
                "Thank you. We have received your location. Please don't worry. "
                "Stay calm and remain with the patient. We are arranging emergency medical assistance for you."
            )
            english = spoken

        adaptation = self._get_adaptation(record.emotion_state)
        return AgentReply(
            text_spoken=spoken,
            text_english=english,
            language=lang,
            emotion_state=record.emotion_state,
            pace=adaptation.pace,
            tone=adaptation.tone,
            pause_sensitivity=adaptation.pause_sensitivity,
            tool_calls=["dispatch_api.allocate_for_incident"],
            system_prompt_snapshot=build_emergency_system_prompt(lang, record.emotion_state, record),
        )

    def format_stt_retry_reply(
        self,
        record: TriageRecord,
        assessment: EmotionAssessment,
    ) -> AgentReply:
        """Gentle retry prompt when STT fails or times out so triage does not repeat old slots."""
        lang = record.language
        if lang.startswith("ta"):
            spoken = "மன்னிக்கவும், உங்க குரல் சரியா கேட்கல. தயவுசெய்து மறுபடியும் சொல்லுங்க."
            english = "Sorry, I couldn't hear you clearly. Please say that again."
        elif lang.startswith("hi"):
            spoken = "माफ़ कीजिए, आपकी आवाज़ साफ़ नहीं आई। कृपया दोबारा बोलिए।"
            english = "Sorry, I couldn't hear you clearly. Please say that again."
        else:
            spoken = "Sorry, I didn't catch that clearly. Could you please repeat?"
            english = spoken
        return AgentReply(
            text_spoken=spoken,
            text_english=english,
            language=lang,
            emotion_state=assessment.state,
            pace=assessment.adaptation.pace,
            tone=assessment.adaptation.tone,
            pause_sensitivity=assessment.adaptation.pause_sensitivity,
            llm_provider="stt_retry_fallback",
            system_prompt_snapshot=build_emergency_system_prompt(lang, assessment.state, record),
        )

    def handle_location_received(
        self,
        record: TriageRecord,
        lat: float,
        lng: float,
        accuracy_m: float,
        address_text: str,
        allocate_locally: bool = True,
    ) -> AgentReply:
        """Priority 4: Immediately allocate nearest ambulance on location_received and announce ETA."""
        record.location_status = "RECEIVED"
        record.latitude = lat
        record.longitude = lng
        record.location_accuracy_m = accuracy_m
        record.address_text = address_text

        if not allocate_locally:
            record.status = "DISPATCHING"
            return self.format_location_pending_dispatch_reply(record, address_text)

        allocation = self.tools.allocate_nearest_ambulance(
            call_id=record.exotel_call_sid,
            lat=lat,
            lng=lng,
            severity=record.triage_severity,
        )
        return self.format_dispatch_assigned_reply(
            record,
            allocation,
            include_location_lock=True,
            address_text=address_text,
        )

    @staticmethod
    def _get_adaptation(state: EmotionState):
        from app.models import EMOTION_ADAPTATIONS
        return EMOTION_ADAPTATIONS[state]

    def _compose_clinical_reply(
        self,
        record: TriageRecord,
        caller_text: str,
        assessment: EmotionAssessment,
        sms_just_sent: bool,
    ) -> tuple[str, str, str | None]:
        """Compose <= 2 short sentences matching Section 5.2 & 5.3 rules."""
        state = assessment.state
        lang = record.language
        lower = caller_text.lower()

        # Check if caller asked for first-aid or reported severe bleeding / head trauma
        asked_first_aid = any(w in lower for w in ("what should i do", "first aid", "என்ன பண்ண", "enna pannanum", "kya karu"))
        if asked_first_aid or ("not_breathing" in assessment.lexical.medical_flags and record.assigned_ambulance is not None):
            if record.bleeding_status in {"HEAVY", "MODERATE"} or "bleed" in lower or "ரத்தம்" in lower:
                if lang.startswith("ta"):
                    return (
                        "சுத்தமான துணியால் காயத்தை அழுத்திப் பிடிங்க. ஆம்புலன்ஸ் வரும் வரை நோயாளியை நகர்த்தாதீங்க.",
                        "Press a clean cloth firmly on the bleeding wound. Do not move the patient until the ambulance arrives.",
                        None,
                    )
                return (
                    "Press a clean cloth firmly on the bleeding wound. Keep the patient still until the ambulance arrives.",
                    "Press a clean cloth firmly on the bleeding wound. Keep the patient still until the ambulance arrives.",
                    None,
                )
            if "HEAD_TRAUMA" in record.suspected_injuries:
                if lang.startswith("ta"):
                    return (
                        "தலை அல்லது கழுத்தை தயவுசெய்து அசைக்காதீங்க. ஆம்புலன்ஸ் உடனே வந்துகொண்டிருக்கு.",
                        "Please do not move their head or neck. The ambulance is on the way.",
                        None,
                    )
                return (
                    "Do not move the patient's head or neck. Keep them still while the ambulance arrives.",
                    "Do not move the patient's head or neck. Keep them still while the ambulance arrives.",
                    None,
                )

        # SHOCK_SILENT (Section 5.2 exact gentle check-in)
        if state == EmotionState.SHOCK_SILENT:
            if lang.startswith("ta"):
                return (
                    "நான் இங்க தான் இருக்கேன், உங்களால பேச முடியலைன்னா பரவால்ல. SMS லிங்கை மட்டும் அழுத்துங்க.",
                    "I am right here; it is okay if you cannot speak. Just tap the SMS location link.",
                    "sms_location",
                )
            if lang.startswith("hi"):
                return (
                    "मैं यहीं हूँ, आप बोल न पाएँ तो कोई बात नहीं। बस SMS लिंक दबा दीजिए।",
                    "I am right here; it is okay if you cannot speak. Just tap the SMS link.",
                    "sms_location",
                )
            return (
                "I am right here, it is okay if you cannot speak. Just tap the SMS link on your phone.",
                "I am right here, it is okay if you cannot speak. Just tap the SMS link on your phone.",
                "sms_location",
            )

        # Dedicated MECA Heart Attack / Stroke clinical protocol (no age, no victim count, no chest pain repeat)
        if record.is_medical_cardiac_or_stroke():
            if record.consciousness_status == "UNCONSCIOUS" or record.breathing_status == "NOT_BREATHING":
                if record.breathing_status == "UNKNOWN":
                    if lang.startswith("ta"):
                        return (
                            "உடனடி அவசர உதவியை இப்பவே ஏற்பாடு பண்றோம். SMS லிங்கை ஓபன் பண்ணி Location கொடுங்க; நோயாளி மூச்சு சாதாரணமா விடுறாங்களா?",
                            "We are prioritizing immediate emergency assistance right now. Please open the SMS link for location; is the patient breathing normally?",
                            "breathing",
                        )
                    if lang.startswith("hi"):
                        return (
                            "हम तुरंत आपातकालीन सहायता भेज रहे हैं। कृपया SMS लिंक खोलकर लोकेशन दें; क्या मरीज़ सामान्य रूप से सांस ले रहा है?",
                            "We are prioritizing immediate emergency assistance right now. Please open the SMS link for location; is the patient breathing normally?",
                            "breathing",
                        )
                    return (
                        "We are prioritizing immediate emergency assistance right now. Please open the SMS link to allow location; is the patient breathing normally?",
                        "We are prioritizing immediate emergency assistance right now. Please open the SMS link to allow location; is the patient breathing normally?",
                        "breathing",
                    )
                if record.location_status == "PENDING":
                    if lang.startswith("ta"):
                        return (
                            "உடனடி அவசர உதவியை இப்பவே ஏற்பாடு பண்றோம். உங்க மொபைலுக்கு SMS அனுப்பிருக்கோம்; தயவுசெய்து லிங்கை ஓபன் பண்ணி Location-க்கு அனுமதி கொடுங்க.",
                            "We are prioritizing immediate emergency assistance right now. We have sent an SMS to your mobile phone. Please open the link and allow location access.",
                            "sms_location",
                        )
                    if lang.startswith("hi"):
                        return (
                            "हम तुरंत आपातकालीन सहायता भेज रहे हैं। हमने आपके मोबाइल पर SMS भेजा है। कृपया लिंक खोलें और लोकेशन की अनुमति दें।",
                            "We are prioritizing immediate emergency assistance right now. We have sent an SMS to your mobile phone. Please open the link and allow location access.",
                            "sms_location",
                        )
                    return (
                        "We are prioritizing immediate emergency assistance right now. We have sent an SMS to your mobile phone. Please open the link and allow location access.",
                        "We are prioritizing immediate emergency assistance right now. We have sent an SMS to your mobile phone. Please open the link and allow location access.",
                        "sms_location",
                    )

            if record.consciousness_status == "UNKNOWN":
                if lang.startswith("ta"):
                    return (
                        "சரிங்க, புரிஞ்சது. நோயாளி சுயநினைவோடு பதில் சொல்லுறாங்களா?",
                        "Okay, I understand. Is the patient conscious and responding?",
                        "consciousness",
                    )
                if lang.startswith("hi"):
                    return (
                        "ठीक है, मैं समझ गया। क्या मरीज़ होश में है और जवाब दे रहा है?",
                        "Okay, I understand. Is the patient conscious and responding?",
                        "consciousness",
                    )
                return (
                    "Okay, I understand. Is the patient conscious and responding?",
                    "Okay, I understand. Is the patient conscious and responding?",
                    "consciousness",
                )

            if record.breathing_status == "UNKNOWN":
                if lang.startswith("ta"):
                    return (
                        "நோயாளி மூச்சு சாதாரணமா விடுறாங்களா?",
                        "Is the patient breathing normally?",
                        "breathing",
                    )
                if lang.startswith("hi"):
                    return (
                        "क्या मरीज़ सामान्य रूप से सांस ले रहा है?",
                        "Is the patient breathing normally?",
                        "breathing",
                    )
                return (
                    "Is the patient breathing normally?",
                    "Is the patient breathing normally?",
                    "breathing",
                )

            if record.location_status == "PENDING":
                if lang.startswith("ta"):
                    return (
                        "சரிங்க. உங்க மொபைலுக்கு SMS அனுப்பிருக்கோம். தயவுசெய்து அந்த லிங்கை ஓபன் பண்ணி Location-க்கு அனுமதி கொடுங்க.",
                        "Alright. We have sent an SMS to your mobile phone. Please open the link and allow location access.",
                        "sms_location",
                    )
                if lang.startswith("hi"):
                    return (
                        "ठीक है। हमने आपके मोबाइल पर SMS भेजा है। कृपया लिंक खोलें और लोकेशन की अनुमति दें।",
                        "Alright. We have sent an SMS to your mobile phone. Please open the link and allow location access.",
                        "sms_location",
                    )
                return (
                    "Alright. We have sent an SMS to your mobile phone. Please open the link and allow location access.",
                    "Alright. We have sent an SMS to your mobile phone. Please open the link and allow location access.",
                    "sms_location",
                )

            if lang.startswith("ta"):
                return (
                    "தயவுசெய்து பதற்றப்படாதீங்க, நோயாளி பக்கத்துல அமைதியா இருங்க. உடனடியா அவசர மருத்துவ உதவியை ஏற்பாடு பண்றோம்.",
                    "Please don't worry. Stay calm and remain with the patient. We are arranging emergency medical assistance for you.",
                    None,
                )
            if lang.startswith("hi"):
                return (
                    "कृपया चिंता न करें। शांत रहें और मरीज़ के पास रहें। हम आपके लिए आपातकालीन चिकित्सा सहायता की व्यवस्था कर रहे हैं।",
                    "Please don't worry. Stay calm and remain with the patient. We are arranging emergency medical assistance for you.",
                    None,
                )
            return (
                "Please don't worry. Stay calm and remain with the patient. We are arranging emergency medical assistance for you.",
                "Please don't worry. Stay calm and remain with the patient. We are arranging emergency medical assistance for you.",
                None,
            )

        # HIGH_PANIC: De-escalate in 1 sentence + prioritize SMS location + simple Yes/No question
        if state == EmotionState.HIGH_PANIC:
            if sms_just_sent or record.location_status == "PENDING":
                if record.breathing_status == "UNKNOWN":
                    if lang.startswith("ta"):
                        return (
                            "பதற்றப்படாதீங்க, ஆம்புலன்ஸ் உடனே ஏற்பாடு பண்றேன். SMS லிங்கை அழுத்துங்க; நோயாளி மூச்சு விடுறாரா?",
                            "Do not panic, I am arranging an ambulance right now. Tap the SMS link; is the patient breathing?",
                            "consciousness_breathing",
                        )
                    if lang.startswith("hi"):
                        return (
                            "घबराइए मत, मैं तुरंत एम्बुलेंस भेज रही हूँ। SMS लिंक दबाएँ; क्या मरीज़ सांस ले रहा है?",
                            "Do not panic, I am arranging an ambulance right now. Tap the SMS link; is the patient breathing?",
                            "consciousness_breathing",
                        )
                    return (
                        "Stay calm, I am arranging an ambulance right now. Tap the SMS link; is the patient breathing?",
                        "Stay calm, I am arranging an ambulance right now. Tap the SMS link; is the patient breathing?",
                        "consciousness_breathing",
                    )
                if record.consciousness_status == "UNKNOWN":
                    if lang.startswith("ta"):
                        return (
                            "பதற்றப்படாதீங்க, ஆம்புலன்ஸ் ஏற்பாடு பண்றேன். SMS லிங்கை அழுத்துங்க; அவங்க கண் திறந்து பேசுறாங்களா?",
                            "Do not panic, I am arranging an ambulance. Tap the SMS link; are they awake and talking?",
                            "consciousness_breathing",
                        )
                    return (
                        "Stay calm, I am arranging an ambulance right now. Tap the SMS link; are they awake and talking?",
                        "Stay calm, I am arranging an ambulance right now. Tap the SMS link; are they awake and talking?",
                        "consciousness_breathing",
                    )

            if record.consciousness_status == "UNKNOWN":
                if lang.startswith("ta"):
                    return (
                        "பதற்றப்படாதீங்க, உதவி வந்துகொண்டிருக்கு. அவங்க கண் திறந்து பேசுறாங்களா?",
                        "Stay calm, help is being arranged. Are they awake and talking?",
                        "consciousness_breathing",
                    )
                return (
                    "Stay calm, help is on the way. Is the patient awake and talking?",
                    "Stay calm, help is on the way. Is the patient awake and talking?",
                    "consciousness_breathing",
                )

            if record.breathing_status == "UNKNOWN":
                if lang.startswith("ta"):
                    return (
                        "பதற்றப்படாதீங்க, உதவி வந்துகொண்டிருக்கு. நோயாளி மூச்சு சீரா விடுறாரா?",
                        "Stay calm, help is on the way. Is the patient breathing normally?",
                        "consciousness_breathing",
                    )
                return (
                    "Stay calm, help is on the way. Is the patient breathing normally?",
                    "Stay calm, help is on the way. Is the patient breathing normally?",
                    "consciousness_breathing",
                )

            if record.bleeding_status == "UNKNOWN":
                if lang.startswith("ta"):
                    return (
                        "சரி, ஆம்புலன்ஸ் ஏற்பாடு பண்ணிட்டேன். அதிகமா ரத்தம் கொட்டுதா?",
                        "Okay, ambulance dispatch is underway. Is there heavy bleeding?",
                        "bleeding_injury",
                    )
                return (
                    "Okay, ambulance dispatch is underway. Is there heavy bleeding?",
                    "Okay, ambulance dispatch is underway. Is there heavy bleeding?",
                    "bleeding_injury",
                )

        # ANXIOUS_URGENT: Acknowledge urgency first, ask one question at a time
        if state == EmotionState.ANXIOUS_URGENT:
            if sms_just_sent:
                if lang.startswith("ta"):
                    return (
                        "உதவி உடனே வருது, SMS லிங்கை கிளிக் பண்ணி Allow Location கொடுங்க. எத்தனை பேருக்கு அடிபட்டுருக்கு?",
                        "Help is coming immediately, tap the SMS link and allow location. How many people are injured?",
                        "patient_count",
                    )
                return (
                    "Help is coming right away, please tap the SMS location link. How many people are injured?",
                    "Help is coming right away, please tap the SMS location link. How many people are injured?",
                    "patient_count",
                )

        # CALM_FOCUSED or remaining triage slots
        if sms_just_sent:
            if record.consciousness_status == "UNKNOWN" and record.breathing_status == "UNKNOWN":
                if lang.startswith("ta"):
                    return (
                        "உங்க மொபைலுக்கு SMS லிங்க் அனுப்பிருக்கேன், தயவுசெய்து Allow Location கொடுங்க. நோயாளி சுயநினைவோடு மூச்சு விடுறாரா?",
                        "I have sent an SMS link to your phone, please allow location. Is the patient conscious and breathing?",
                        "consciousness_breathing",
                    )
                if lang.startswith("hi"):
                    return (
                        "मैंने आपके फोन पर SMS लिंक भेजा है, कृपया लोकेशन चालू करें। क्या मरीज़ होश में है और सांस ले रहा है?",
                        "I have sent an SMS link to your phone, please allow location. Is the patient conscious and breathing?",
                        "consciousness_breathing",
                    )
                return (
                    "I sent an SMS location link to your phone, please tap Allow Location. Is the patient conscious and breathing?",
                    "I sent an SMS location link to your phone, please tap Allow Location. Is the patient conscious and breathing?",
                    "consciousness_breathing",
                )
            if record.consciousness_status == "UNKNOWN":
                if lang.startswith("ta"):
                    return (
                        "உங்க மொபைலுக்கு SMS லிங்க் அனுப்பிருக்கேன், Allow Location கொடுங்க. அவங்க கண் திறந்து பேசுறாங்களா?",
                        "I sent an SMS location link to your phone, please allow location. Are they awake and talking?",
                        "consciousness_breathing",
                    )
                return (
                    "I sent an SMS location link to your phone, please tap Allow Location. Are they awake and talking?",
                    "I sent an SMS location link to your phone, please tap Allow Location. Are they awake and talking?",
                    "consciousness_breathing",
                )
            if record.breathing_status == "UNKNOWN":
                if lang.startswith("ta"):
                    return (
                        "உங்க மொபைலுக்கு SMS லிங்க் அனுப்பிருக்கேன், Allow Location கொடுங்க. மூச்சு சீரா இருக்கா?",
                        "I sent an SMS location link to your phone, please allow location. Are they breathing normally?",
                        "consciousness_breathing",
                    )
                return (
                    "I sent an SMS location link to your phone, please tap Allow Location. Are they breathing normally?",
                    "I sent an SMS location link to your phone, please tap Allow Location. Are they breathing normally?",
                    "consciousness_breathing",
                )
            if lang.startswith("ta"):
                return (
                    "உங்க மொபைலுக்கு SMS லிங்க் அனுப்பிருக்கேன், தயவுசெய்து Allow Location கொடுங்க. ரத்தப்போக்கு அல்லது எலும்பு முறிவு இருக்கா?",
                    "I sent an SMS link to your phone, please tap Allow Location. Is there any heavy bleeding or major injury?",
                    "bleeding_injury",
                )
            return (
                "I sent an SMS location link to your phone, please tap Allow Location. Is there any heavy bleeding or major injury?",
                "I sent an SMS location link to your phone, please tap Allow Location. Is there any heavy bleeding or major injury?",
                "bleeding_injury",
            )

        if record.consciousness_status == "UNKNOWN" and record.breathing_status == "UNKNOWN":
            if lang.startswith("ta"):
                return (
                    "நோயாளி சுயநினைவோடு இருக்காங்களா, மூச்சு சீரா இருக்கா?",
                    "Is the patient conscious and breathing normally?",
                    "consciousness_breathing",
                )
            return (
                "Is the patient conscious and breathing normally?",
                "Is the patient conscious and breathing normally?",
                "consciousness_breathing",
            )

        if record.consciousness_status == "UNKNOWN":
            if lang.startswith("ta"):
                ack = "சரிங்க, மூச்சு இருக்கு." if record.breathing_status == "BREATHING" else "சரிங்க."
                return (
                    f"{ack} அவங்க கண் திறந்து பேசுறாங்களா?",
                    "Okay, noted on breathing. Is the patient awake and talking?",
                    "consciousness_breathing",
                )
            if lang.startswith("hi"):
                return (
                    "ठीक है। क्या मरीज़ होश में है और बात कर रहा है?",
                    "Okay. Is the patient awake and talking?",
                    "consciousness_breathing",
                )
            return (
                "Okay, noted on breathing. Is the patient awake and talking?",
                "Okay, noted on breathing. Is the patient awake and talking?",
                "consciousness_breathing",
            )

        if record.breathing_status == "UNKNOWN":
            if lang.startswith("ta"):
                return (
                    "நோயாளி மூச்சு சீரா விடுறாரா?",
                    "Is the patient breathing normally?",
                    "consciousness_breathing",
                )
            return (
                "Is the patient breathing normally?",
                "Is the patient breathing normally?",
                "consciousness_breathing",
            )

        if record.bleeding_status == "UNKNOWN" and not record.suspected_injuries:
            if lang.startswith("ta"):
                return (
                    "ரத்தப்போக்கு அல்லது தலையில் அடி ஏதாவது இருக்கா?",
                    "Is there any heavy bleeding or head injury?",
                    "bleeding_injury",
                )
            return (
                "Is there any heavy bleeding, head injury, or fracture?",
                "Is there any heavy bleeding, head injury, or fracture?",
                "bleeding_injury",
            )

        if record.patient_count is None:
            if lang.startswith("ta"):
                return (
                    "மொத்தம் எத்தனை பேருக்கு அடிபட்டுருக்கு?",
                    "How many patients are injured in total?",
                    "patient_count",
                )
            return (
                "How many patients are injured in total?",
                "How many patients are injured in total?",
                "patient_count",
            )

        if record.location_status == "PENDING" and not record.spoken_landmark:
            if lang.startswith("ta"):
                return (
                    "GPS கிடைக்கலைன்னா, பக்கத்துல இருக்க முக்கிய அடையாளத்தைச் சொல்லுங்க.",
                    "Please tap the SMS link, or tell me the nearest landmark.",
                    "landmark_fallback",
                )
            return (
                "Please tap the SMS link to share GPS, or tell me the nearest landmark.",
                "Please tap the SMS link to share GPS, or tell me the nearest landmark.",
                "landmark_fallback",
            )

        if record.assigned_ambulance is not None:
            amb = record.assigned_ambulance
            if lang.startswith("ta"):
                return (
                    f"ஆம்புலன்ஸ் {amb.vehicle_number} {amb.eta_minutes} நிமிஷத்துல வந்துடும். நோயாளியைப் பாதுகாப்பா பாத்துக்கோங்க.",
                    f"Ambulance {amb.vehicle_number} will arrive in {amb.eta_minutes} minutes. Please keep the patient safe.",
                    None,
                )
            return (
                f"Ambulance {amb.vehicle_number} will arrive in {amb.eta_minutes} minutes. Please stay with the patient.",
                f"Ambulance {amb.vehicle_number} will arrive in {amb.eta_minutes} minutes. Please stay with the patient.",
                None,
            )

        if lang.startswith("ta"):
            return (
                "விவரங்கள் பதிவு பண்ணிட்டேன், தயவுசெய்து SMS லொகேஷன் லிங்கை அழுத்துங்க.",
                "Details recorded; please tap the SMS location link so I can dispatch the nearest ambulance.",
                "sms_location",
            )
        return (
            "Details recorded; please tap the SMS location link so I can dispatch the nearest ambulance.",
            "Details recorded; please tap the SMS location link so I can dispatch the nearest ambulance.",
            "sms_location",
        )

    async def _async_try_live_llm(
        self,
        record: TriageRecord,
        caller_text: str,
        assessment: EmotionAssessment,
        sms_just_sent: bool,
    ) -> tuple[str, str, str, dict[str, Any] | None] | None:
        """Route to Sarvam LLM (Phase 1 Tamil) or AWS Bedrock Nova (Phase 2 Hindi/English)."""
        base_prompt = build_emergency_system_prompt(record.language, assessment.state, record)
        json_instruction = (
            "\n\nRESPONSE FORMAT (strict JSON only, no markdown):\n"
            '{"spoken": "<max 25 words in caller language>", '
            '"english": "<English translation for hospital dashboard>", '
            '"triage_updates": {"consciousness_status": "CONSCIOUS|UNCONSCIOUS|UNKNOWN", '
            '"breathing_status": "BREATHING|NOT_BREATHING|LABORED|UNKNOWN", '
            '"bleeding_status": "NONE|MODERATE|HEAVY|UNKNOWN", '
            '"patient_count": null, "spoken_landmark": ""}}'
        )
        if sms_just_sent:
            json_instruction += "\nNOTE: Location SMS was just sent; briefly instruct caller to tap the SMS link."

        system_prompt = base_prompt + json_instruction
        prior = list(self._history.get(record.exotel_call_sid, []))
        turn_messages = prior + [{"role": "user", "content": caller_text}]

        providers: list[str]
        if record.language.startswith("ta"):
            providers = ["sarvam", "bedrock"]
        else:
            providers = ["bedrock", "sarvam"]

        for provider in providers:
            raw: str | None = None
            if provider == "sarvam" and self.settings.sarvam_configured:
                raw = await self.sarvam.async_chat_completion(
                    [{"role": "system", "content": system_prompt}, *turn_messages],
                    max_tokens=150,
                    temperature=0.35,
                )
                provider_name = f"sarvam:{self.settings.sarvam_llm_model}"
            elif provider == "bedrock" and self.settings.aws_configured and not self.bedrock._access_denied:
                raw = await self.bedrock.async_converse(
                    system_prompt=system_prompt,
                    messages=turn_messages,
                    max_tokens=150,
                    temperature=0.35,
                )
                provider_name = f"bedrock:{self.settings.bedrock_llm_model_id}"
            else:
                continue

            if not raw:
                continue

            parsed = self.bedrock.parse_structured_reply(raw)
            if parsed and isinstance(parsed.get("spoken"), str) and parsed["spoken"].strip():
                spoken = parsed["spoken"].strip()
                english = str(parsed.get("english") or spoken).strip()
                updates = parsed.get("triage_updates")
                return spoken, english, provider_name, updates if isinstance(updates, dict) else None

            # Plain-text response fallback from LLM
            return raw.strip(), raw.strip(), provider_name, None

        return None

    @staticmethod
    def _reply_repeats_confirmed_slot(clause: str, record: TriageRecord) -> bool:
        """Detect when an LLM clause re-asks a confirmed slot or gives unprompted bleeding first-aid."""
        lower = clause.lower()
        is_question = "?" in clause or any(
            q in lower
            for q in (
                "முடியுதா", "இருக்கா", "விடுறாரா", "விடுறாங்களா", "பேசுறாங்களா",
                "எத்தனை பேர்", "கொட்டுதா", "is the patient", "are they", "can he", "can she", "how many",
            )
        )
        if record.breathing_status != "UNKNOWN" and is_question:
            if any(k in lower for k in ("மூச்சு", "breath", "सांस")):
                return True
        if record.consciousness_status != "UNKNOWN" and is_question:
            if any(k in lower for k in ("சுயநினை", "கண் திறந்து", "பேசுறா", "conscious", "awake", "होश")):
                return True
        if record.patient_count is not None and is_question:
            if any(k in lower for k in ("எத்தனை பேர்", "how many", "कितने लोग")):
                return True
        if any(k in lower for k in ("age", "how old", "வயது", "வயசு", "उम्र")) and is_question:
            return True
        if record.is_medical_cardiac_or_stroke():
            if any(k in lower for k in ("எத்தனை பேர்", "how many", "कितने लोग")):
                return True
            if is_question and any(k in lower for k in ("chest pain", "நெஞ்சு வலி", "सीने में दर्द")):
                return True
        has_bleeding = record.bleeding_status in {"MODERATE", "HEAVY"} or any(
            "BLEEDING" in i for i in record.suspected_injuries
        )
        if not has_bleeding and any(
            k in lower for k in ("சுத்தமான துணி", "துணியை அழுத்தி", "ரத்தத்தை நிறுத்த", "clean cloth", "press a cloth")
        ):
            return True
        return False

    def _is_duplicate_of_last_agent_turn(self, text: str, call_id: str) -> bool:
        """Prevent repeating the previous assistant utterance verbatim across turns."""
        norm = re.sub(r"\s+", " ", text).strip().lower()
        if not norm:
            return False
        for msg in reversed(self._history.get(call_id, [])):
            if msg.get("role") == "assistant":
                prev = re.sub(r"\s+", " ", msg.get("content", "")).strip().lower()
                return bool(prev and (norm == prev or norm in prev or prev in norm))
        return False

    async def _async_translate_to_english(self, text_spoken: str, language: str) -> str:
        """Fast non-blocking English gloss for Hospital Dashboard / Voice Console subtitles."""
        if not text_spoken.strip():
            return ""
        # Already plain ASCII English
        if all(ord(ch) < 128 for ch in text_spoken):
            return text_spoken
        if not (self.settings.enable_live_llm and self.settings.sarvam_configured):
            return text_spoken
        translated = await self.sarvam.async_chat_completion(
            [
                {
                    "role": "system",
                    "content": "Translate this emergency medical dispatcher line to concise natural English. Output ONLY the English sentence.",
                },
                {"role": "user", "content": f"[{language}] {text_spoken}"},
            ],
            max_tokens=70,
            temperature=0.0,
        )
        return (translated or "").strip() or text_spoken

    async def async_stream_caller_turn_clauses(
        self,
        record: TriageRecord,
        caller_text: str,
        assessment: EmotionAssessment,
    ):
        """Stream human spoken clauses immediately as LLM generates them for <1.5s first-audio playback."""
        call_id = record.exotel_call_sid
        tool_calls, sms_just_sent = self._prepare_turn_and_tools(record, caller_text, assessment)

        in_cardiac_stroke_triage = record.is_medical_cardiac_or_stroke() and (
            record.consciousness_status == "UNKNOWN"
            or record.breathing_status == "UNKNOWN"
            or record.location_status == "PENDING"
        )
        can_stream_sarvam = (
            self.settings.enable_live_llm
            and self.settings.sarvam_configured
            and bool(caller_text.strip())
            and assessment.state != EmotionState.SHOCK_SILENT
            and not in_cardiac_stroke_triage
        )

        if can_stream_sarvam:
            base_prompt = build_emergency_system_prompt(record.language, assessment.state, record)
            stream_instruction = (
                "\n\nSPEAKING STYLE:\n"
                "- Reply ONLY with the exact spoken words to say on the phone (no JSON, no brackets, no bullet points).\n"
                "- Sound natural, warm, and human like a real dispatcher. Max 2 short sentences (under 22 words total).\n"
                "- Follow STRICT TURN CONSTRAINTS above: NEVER re-ask any CONFIRMED FACT, ask ONLY the single NEXT QUESTION GOAL, and NEVER give bleeding first-aid unless bleeding is confirmed."
            )
            if record.language.startswith("ta"):
                stream_instruction += "\n- Write Tamil replies in clear Tamil script (தமிழ் எழுத்துக்கள்), not Romanized Tanglish, so TTS sounds natural."
            if sms_just_sent:
                stream_instruction += "\n- Mention briefly that you just sent a location SMS link."
            system_prompt = base_prompt + stream_instruction
            prior = list(self._history.get(call_id, []))
            turn_messages = prior + [{"role": "user", "content": caller_text}]

            buf = ""
            emitted_parts: list[str] = []
            clauses_emitted = 0
            words_emitted = 0
            rejected_for_repeat = False
            provider_name = f"sarvam:{self.settings.sarvam_llm_model}"

            async for delta in self.sarvam.async_stream_chat_completion(
                [{"role": "system", "content": system_prompt}, *turn_messages],
                max_tokens=95,
                temperature=0.25,
            ):
                buf += delta
                # Flush first sentence/clause quickly once >= 14 chars and punctuation hits
                while True:
                    match = re.search(r"[.?!।](?:\s|$)", buf)
                    if not match or match.end() < 14:
                        break
                    clause = buf[: match.end()].strip()
                    buf = buf[match.end() :].lstrip()
                    if not clause:
                        continue
                    if self._reply_repeats_confirmed_slot(clause, record) or (
                        clauses_emitted == 0 and self._is_duplicate_of_last_agent_turn(clause, call_id)
                    ):
                        if clauses_emitted == 0:
                            rejected_for_repeat = True
                        break
                    if clauses_emitted >= 2 or words_emitted >= 24:
                        break
                    clauses_emitted += 1
                    words_emitted += len(clause.split())
                    emitted_parts.append(clause)
                    yield ("clause", clause, provider_name, tool_calls)
                if rejected_for_repeat or clauses_emitted >= 2:
                    break

            if not rejected_for_repeat and clauses_emitted < 2 and words_emitted < 24:
                rem = buf.strip()
                if rem:
                    if self._reply_repeats_confirmed_slot(rem, record) or (
                        clauses_emitted == 0 and self._is_duplicate_of_last_agent_turn(rem, call_id)
                    ):
                        if clauses_emitted == 0:
                            rejected_for_repeat = True
                    else:
                        clauses_emitted += 1
                        emitted_parts.append(rem)
                        yield ("clause", rem, provider_name, tool_calls)

            full_spoken = " ".join(emitted_parts).strip()
            if full_spoken and clauses_emitted > 0 and not rejected_for_repeat:
                english_gloss = await self._async_translate_to_english(full_spoken, record.language)
                self._record_history_turn(call_id, caller_text, full_spoken)
                yield (
                    "done",
                    AgentReply(
                        text_spoken=full_spoken,
                        text_english=english_gloss,
                        language=record.language,
                        emotion_state=assessment.state,
                        pace=assessment.adaptation.pace,
                        tone=assessment.adaptation.tone,
                        pause_sensitivity=assessment.adaptation.pause_sensitivity,
                        tool_calls=tool_calls,
                        system_prompt_snapshot=system_prompt,
                        llm_provider=provider_name,
                    ),
                    provider_name,
                    tool_calls,
                )
                return

        # Fallback: non-streaming deterministic/Bedrock path (also used if streamed LLM repeated a confirmed slot)
        spoken, english, asked_slot = self._compose_clinical_reply(
            record=record,
            caller_text=caller_text,
            assessment=assessment,
            sms_just_sent=sms_just_sent,
        )
        if asked_slot:
            self._last_question_slot[call_id] = asked_slot
        self._record_history_turn(call_id, caller_text, spoken)
        reply = AgentReply(
            text_spoken=spoken,
            text_english=english,
            language=record.language,
            emotion_state=assessment.state,
            pace=assessment.adaptation.pace,
            tone=assessment.adaptation.tone,
            pause_sensitivity=assessment.adaptation.pause_sensitivity,
            tool_calls=tool_calls,
            system_prompt_snapshot=build_emergency_system_prompt(record.language, assessment.state, record),
        )
        yield ("clause", spoken, reply.llm_provider, tool_calls)
        yield ("done", reply, reply.llm_provider, tool_calls)

    def _try_sarvam_llm(
        self,
        record: TriageRecord,
        caller_text: str,
        assessment: EmotionAssessment,
    ) -> str | None:
        """Optional live Sarvam-M chat completion call with fail-safe fallback."""
        try:
            system_prompt = build_emergency_system_prompt(record.language, assessment.state, record)
            payload = json.dumps(
                {
                    "model": self.settings.sarvam_llm_model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": caller_text},
                    ],
                    "max_tokens": 80,
                    "temperature": 0.2,
                }
            ).encode("utf-8")
            req = urllib.request.Request(
                "https://api.sarvam.ai/v1/chat/completions",
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "api-subscription-key": self.settings.sarvam_api_key,
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=3.5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                content = (data["choices"][0]["message"].get("content") or "").strip()
                return content or None
        except Exception:
            return None
