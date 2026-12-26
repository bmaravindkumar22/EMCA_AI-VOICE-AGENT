"""Emotion-assisted emergency triage conversation engine (Phase 1 Tamil/Tanglish + Phase 2 Hindi/English)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

from app.triage.language import SUPPORTED
from app.adapters.aws_bedrock_llm import AWSBedrockNovaAdapter
from app.adapters.sarvam_stt_tts import SarvamSpeechAdapter
from app.config import Settings
from app.errors import ProviderError
from app.models import AmbulanceAllocation, EmotionAssessment, EmotionState, TriageRecord
from app.triage.prompts.emergency_prompt import build_emergency_system_prompt
from app.triage.tools import TriageToolRegistry

logger = logging.getLogger("emca")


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
    llm_provider: str = "scripted"
    caller_english: str = ""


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


def _plain_reply(raw: str, language: str) -> dict[str, str] | None:
    """The same model answering in ordinary words: its reply is still what it wants to say."""
    text = raw.strip().strip('"').strip()
    if not text or len(text) > 300 or any(mark in text for mark in ("{", "}", "```", '"spoken"')):
        return None
    script = {"ta": r"[\u0b80-\u0bff]", "hi": r"[\u0900-\u097f]"}.get(language[:2], r"[A-Za-z]")
    if not re.search(script, text):
        return None  # not the caller's language, so not something to say to them
    return {"spoken": text}


_CHECK_BREATHING = {
    "ta": ("அவங்க மூச்சு விடுறாங்களா? நெஞ்சு ஏறி இறங்குதான்னு இப்போவே பாருங்க.",
           "Are they breathing? Look right now whether the chest is rising and falling."),
    "hi": ("क्या वो साँस ले रहे हैं? अभी देखिए कि छाती ऊपर-नीचे हो रही है या नहीं।",
           "Are they breathing? Look right now whether the chest is rising and falling."),
    "en": ("Are they breathing? Look right now whether their chest is rising and falling.",) * 2,
}


def _orders_compressions(spoken: str, english: str) -> bool:
    """Chest compressions on someone who is breathing can injure them. The model has ordered them for "unconscious"."""
    for sentence in re.findall(r"[^.?!।]+", f"{spoken}. {english}".lower()):
        chest = any(w in sentence for w in ("நெஞ்ச", "மார்ப", "छाती", "सीने", "chest"))
        press = any(w in sentence for w in ("அழுத்த", "दबा", "press", "push", "compress"))
        if (chest and press) or "cpr" in sentence:
            return True
    return False


def _without_drama(spoken: str) -> str:
    """Drop the gasps the model likes to open with; callers found them overdone."""
    calm = re.sub(r"^\s*(?:அய்யோ|ஐயோ|अरे|हाय|oh no|oh my god)\s*[,.!…]*\s*", "", spoken, flags=re.IGNORECASE)
    return calm.replace("!", ".").strip() or spoken


def _drop_sentences(
    spoken: str, english: str, words: tuple[str, ...], english_words: tuple[str, ...]
) -> tuple[str, str]:
    """Remove sentences the agent must not say. Prompt rules alone do not reliably stop the model."""

    def strip(text: str, banned: tuple[str, ...]) -> str:
        sentences = re.findall(r"[^.?!]+[.?!]*", text)
        kept = [s for s in sentences if not any(w in s.lower() for w in banned)]
        return "".join(kept).strip() or text

    return strip(spoken, words), strip(english, english_words)


_PROMISES = ("சீக்கிரம் வரும்", "உடனே வரும்", "பண்ணிட்டோம்", "அனுப்பிட்டோம்", "அனுப்பிட்டேன்", "have arranged", "have sent", "வந்துடும்", "வந்துடுவாங்க", "வந்துரும்", "வருவாங்க", "வந்துட்டு இருக்க", "கிளம்பிட்ட", "கிளம்புற",
             "आ रही है", "पहुँच जाएगी", "will arrive", "will come", "coming soon", "on the way", "leave immediately")


def _without_false_promises(language: str, spoken: str, english: str) -> tuple[str, str]:
    """No ambulance is assigned yet, so no sentence may say help is coming. The model says it anyway."""
    if not any(p in f"{spoken} {english}".lower() for p in _PROMISES):
        return spoken, english
    kept = "".join(
        s for s in re.findall(r"[^.?!]+[.?!]*", spoken) if not any(p in s.lower() for p in _PROMISES)
    ).strip()
    truth, truth_english = {
        "ta": ("இன்னும் ambulance assign ஆகல. லைன்லயே இருங்க.", "No ambulance is assigned yet. Stay on the line."),
        "hi": ("अभी एम्बुलेंस तय नहीं हुई है। लाइन पर रहिए।", "No ambulance is assigned yet. Stay on the line."),
    }.get(language[:2], ("No ambulance is assigned yet. Stay on the line.",) * 2)
    return f"{kept} {truth}".strip(), truth_english


_PLACE_PROMPT = (
    "An emergency caller near Chennai says where they are, often in Tamil and often misheard by speech recognition. "
    'Read all their lines and answer with JSON only: {"area": "", "landmark": ""}. '
    "area: the locality or town, in the English spelling printed on maps (correct misheard spellings, "
    "e.g. மதுரைவாயில் is Maduravoyal). landmark: the most specific named place or structure, in English, "
    "e.g. 'Anna Nagar Tower Park', 'Maduravoyal bridge', 'Murugan temple'. "
    "Use an empty string for anything they did not say. Never invent a place."
)


def _without_breathing_checks(spoken: str, english: str) -> tuple[str, str]:
    """Once breathing is confirmed, stop asking about it."""
    return _drop_sentences(spoken, english, ("மூச்சு", "நெஞ்சு ஏறி", "सांस", "breathing"), ("breath", "chest moving"))


def extract_triage_facts(text: str) -> dict[str, Any]:
    """Extract structured clinical triage slots from Tamil, Tanglish, Hindi, or English speech."""
    lower = text.lower()
    updates: dict[str, Any] = {}
    injuries: list[str] = []
    hazards: list[str] = []

    # 1. Consciousness & Breathing
    if any(p in lower for p in ("மூச்சு விடல", "மூச்சு நின்னுடுச்சு", "விடல", "சரியா இல்ல", "moochu vidala", "moochu varala", "not breathing", "stopped breathing", "no breathing", "not breathing normally", "saans nahi", "सांस नहीं")):
        updates["breathing_status"] = "NOT_BREATHING"
    elif any(p in lower for p in ("மூச்சு திணறுது", "மூச்சுத்திணறல்", "மூச்சுத் திணறல்", "moochu thinaruthu", "hard to breathe", "difficult to breathe", "gasping", "labored")):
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
    elif any(p in lower for p in ("ரத்தம்", "ratham", "blood", "bleeding", "khoon")) and any(
        p in lower for p in ("அதிக", "ரொம்ப", "நிறைய", "adhigam", "athigam", "romba", "niraya", "a lot", "heavy", "loss")
    ):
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

    counted = re.search(r"(\d{1,3})\s*(?:பேர்|people|persons|patients|injured|per\b|लोग)", lower)
    if counted and int(counted.group(1)) > 0:
        updates["patient_count"] = int(counted.group(1))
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
        self._history: dict[str, list[dict[str, str]]] = {}

    def initial_greeting(self, record: TriageRecord) -> AgentReply:
        """Instant <1s greeting upon Exotel/Browser WebSocket call start."""
        lang = record.language
        if lang.startswith("ta"):
            spoken = "வணக்கம், MECA அவசர உதவி. சொல்லுங்க, என்ன ஆச்சு?"
            english = "Hello, MECA emergency help. Tell me, what happened?"
        elif lang.startswith("hi"):
            spoken = "नमस्ते, MECA इमरजेंसी हेल्प। बताइए, क्या हुआ?"
            english = "Hello, MECA emergency help. Tell me, what happened?"
        else:
            spoken = "Hello, MECA emergency help. Tell me, what happened?"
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

    async def _prepare_turn_and_tools(
        self,
        record: TriageRecord,
        caller_text: str,
        assessment: EmotionAssessment,
    ) -> tuple[list[str], str]:
        """Language detection, keyword slot extraction, and the location SMS. Returns (tool_calls, sms_error)."""
        call_id = record.exotel_call_sid
        tool_calls: list[str] = []

        if not record.lock_language:
            record.language = detect_language(caller_text, record.language)
        record.emotion_state = assessment.state
        record.emotion_score = assessment.combined_distress_score

        # Keyword extraction runs before the LLM so critical facts survive even if the LLM call fails.
        facts = extract_triage_facts(caller_text)
        facts.pop("_affirmative", None)
        facts.pop("_negative", None)
        if facts:
            self.tools.upsert_triage_record(call_id, facts)
            tool_calls.append(f"upsert_triage_record({list(facts.keys())})")

        sms_error = ""
        if not record.sms_disabled and not record.sms_sent and record.sms_failures < 2:
            try:
                url = await self.tools.send_location_sms(call_id, record.caller_phone)
                tool_calls.append(f"send_location_sms({url})")
            except ProviderError as exc:
                record.sms_failures += 1
                sms_error = str(exc)

        return tool_calls, sms_error

    def _record_history_turn(
        self, call_id: str, user_text: str, assistant_text: str, english: str = "", caller_english: str = ""
    ) -> None:
        hist = self._history.setdefault(call_id, [])
        if user_text.strip():
            hist.append({"role": "user", "content": user_text.strip()})
        if assistant_text.strip():
            # Kept in the reply format the model is asked for.
            hist.append({"role": "assistant", "content": json.dumps(
                {"spoken": assistant_text.strip(), "english": english, "caller_english": caller_english,
                 "triage_updates": {}},
                ensure_ascii=False,
            )})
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
        for key in ("consciousness_status", "breathing_status", "bleeding_status", "patient_count"):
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

    async def _extract_place(self, record: TriageRecord, caller_text: str) -> None:
        """A request of its own: asked as part of the reply, the model usually leaves the place out."""
        said = [m["content"] for m in self._history.get(record.exotel_call_sid, []) if m["role"] == "user"]
        messages = [{"role": "user", "content": "\n".join([*said, caller_text])}]
        try:
            raw = await self.sarvam.async_chat_completion(
                [{"role": "system", "content": _PLACE_PROMPT}, *messages], json_mode=True
            )
        except ProviderError as exc:
            logger.error("Call %s: could not read the place: %s", record.exotel_call_sid, exc)
            return
        found = self.bedrock.parse_structured_reply(raw) or {}
        updates = {
            key: str(found.get(source) or "").strip()
            for key, source in (("area_name", "area"), ("spoken_landmark", "landmark"))
        }
        self.tools.upsert_triage_record(record.exotel_call_sid, updates)

    async def async_handle_caller_turn(
        self,
        record: TriageRecord,
        caller_text: str,
        assessment: EmotionAssessment,
    ) -> tuple[AgentReply, str]:
        """One caller turn answered by the live LLM. Raises ProviderError if the LLM fails."""
        call_id = record.exotel_call_sid
        tool_calls, sms_error = await self._prepare_turn_and_tools(record, caller_text, assessment)

        system_prompt = build_emergency_system_prompt(record.language, assessment.state, record)
        system_prompt += (
            "\n\nRESPONSE FORMAT (strict JSON only, no markdown):\n"
            '{"spoken": "<what you say next, in the caller language and native script>", '
            '"english": "<English translation of spoken>", '
            '"caller_english": "<English translation of what the caller just said>", '
            '"triage_updates": {"consciousness_status": "CONSCIOUS|UNCONSCIOUS|UNKNOWN", '
            '"breathing_status": "BREATHING|NOT_BREATHING|LABORED|UNKNOWN", '
            '"bleeding_status": "NONE|MODERATE|HEAVY|UNKNOWN", '
            '"patient_count": null}}'
        )
        system_prompt += (
            f"\n\"spoken\" must be in {SUPPORTED.get(record.language, 'Tamil')} only, even if earlier turns were "
            "in another language. If they just asked for that language, say in a few words that you will use it."
        )
        if any(t.startswith("send_location_sms") for t in tool_calls):
            system_prompt += "\nThe location SMS was just sent; briefly ask the caller to open the link."

        needs_place = (
            (record.sms_disabled or record.sms_failures > 0)
            and record.location_status == "PENDING"
            and bool(caller_text.strip())
        )
        # Alongside the reply, so it adds no waiting time.
        place_task = asyncio.create_task(self._extract_place(record, caller_text.strip())) if needs_place else None

        user_text = caller_text.strip() or "(The caller is silent. In one short line say you are still here. Do not repeat your last question.)"
        messages = self._history.get(call_id, []) + [{"role": "user", "content": user_text}]

        provider = f"sarvam:{self.settings.sarvam_llm_model}"
        # The model occasionally returns an empty object; ask the same model once more before failing.
        # Strict JSON mode answers "{}" to some short Tamil lines every time, so the second try drops it.
        for json_mode in (True, False):
            raw = await self.sarvam.async_chat_completion(
                [{"role": "system", "content": system_prompt}, *messages], json_mode=json_mode
            )
            parsed = self.bedrock.parse_structured_reply(raw)
            if not parsed and not json_mode:
                parsed = _plain_reply(raw, record.language)
            spoken = str((parsed or {}).get("spoken") or "").strip()
            if spoken:
                break
        if not spoken:
            raise ProviderError(provider, f"reply was not the required JSON: {raw[:200]!r}")
        if place_task is not None:
            await place_task
        self._apply_llm_triage_updates(call_id, parsed.get("triage_updates"), tool_calls)
        if record.breathing_status == "BREATHING":
            spoken, parsed["english"] = _without_breathing_checks(spoken, str(parsed.get("english") or ""))
        if record.closing:  # goodbye only, no more questions to keep them on the line
            spoken, parsed["english"] = _drop_sentences(spoken, str(parsed.get("english") or ""), ("?",), ("?",))
        if not record.assigned_ambulance:
            spoken, parsed["english"] = _without_false_promises(record.language, spoken, str(parsed.get("english") or ""))
        spoken = _without_drama(spoken)
        if record.breathing_status != "NOT_BREATHING" and _orders_compressions(spoken, str(parsed.get("english") or "")):
            logger.warning("Call %s: removed a chest-compression order, not reported as not breathing", call_id[:8])
            spoken, parsed["english"] = _CHECK_BREATHING.get(record.language[:2], _CHECK_BREATHING["en"])
        if record.sms_disabled:
            spoken, parsed["english"] = _drop_sentences(
                spoken, str(parsed.get("english") or ""), ("sms", "link", "லிங்க்", "लिंक"), ("sms", "link")
            )
        self._record_history_turn(
            call_id, user_text, spoken,
            str(parsed.get("english") or "").strip(), str(parsed.get("caller_english") or "").strip(),
        )

        reply = AgentReply(
            text_spoken=spoken,
            text_english=str(parsed.get("english") or "").strip(),
            caller_english=str(parsed.get("caller_english") or "").strip(),
            language=record.language,
            emotion_state=assessment.state,
            pace=assessment.adaptation.pace,
            tone=assessment.adaptation.tone,
            pause_sensitivity=assessment.adaptation.pause_sensitivity,
            tool_calls=tool_calls,
            system_prompt_snapshot=system_prompt,
            llm_provider=provider,
        )
        return reply, sms_error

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
        minutes = allocation.eta_minutes
        # "TN-01-EM-1081" is read out as letters and digits, in its groups.
        number = ", ".join(" ".join(part) for part in allocation.vehicle_number.split("-"))
        driver = allocation.driver_name
        if lang.startswith("ta"):
            spoken = (f"கவலைப்படாதீங்க, ambulance கிளம்பிடுச்சு. வண்டி நம்பர் {number}. Driver {driver}, "
                      f"சுமார் {minutes} நிமிஷத்துல வந்துடுவாங்க. அவங்க கூடவே இருங்க.")
        elif lang.startswith("hi"):
            spoken = (f"घबराइए मत, एम्बुलेंस निकल चुकी है। गाड़ी नंबर {number}। ड्राइवर {driver}, "
                      f"करीब {minutes} मिनट में पहुँच जाएँगे। आप उनके पास ही रहिए।")
        else:
            spoken = (f"Don't worry, the ambulance is on its way. Vehicle number {number}. The driver is {driver}, "
                      f"about {minutes} minutes away. Stay right beside them.")
        english = (f"Don't worry, the ambulance has left. Vehicle {allocation.vehicle_number}, driver {driver}, "
                   f"about {minutes} minutes. Stay with them.")
        if record.closing:
            many = (record.patient_count or 0) >= 3
            goodbye, goodbye_english = {
                "ta": ((" 108-க்கும் ஒரு தடவ call பண்ணுங்க." if many else "")
                       + " மூச்சு நின்னாலோ நிலைமை மோசமானாலோ உடனே திரும்ப call பண்ணுங்க. நான் call-அ வைக்கிறேன், தைரியமா இருங்க.",
                       ""),
                "hi": ((" 108 पर भी एक बार कॉल कीजिए।" if many else "")
                       + " साँस रुके या हालत बिगड़े तो तुरंत दोबारा कॉल कीजिए। अब मैं कॉल रखती हूँ, हिम्मत रखिए।", ""),
            }.get(lang[:2], ((" Please ring 108 as well." if many else "")
                             + " If the breathing stops or things get worse, call again at once. I'm ending the call now.", ""))
            spoken += goodbye
            english += ((" Ring 108 too." if many else "")
                        + " If breathing stops or it gets worse, call again. I'm ending the call now.")
        if include_location_lock:
            opening = {"ta": "உங்க location கிடைச்சிடுச்சு. ", "hi": "आपकी लोकेशन मिल गई। "}.get(lang[:2], "I've got your location. ")
            spoken = opening + spoken
            english = "I've got your location. " + english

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
            spoken = "உங்க location வந்துடுச்சுங்க. இப்போ ambulance ஏற்பாடு பண்றேன், அவங்க பக்கத்துலயே இருங்க."
            english = "Your location has come through. I'm arranging an ambulance now, stay right beside them."
        elif lang.startswith("hi"):
            spoken = "आपकी लोकेशन मिल गई। अभी एम्बुलेंस का इंतज़ाम कर रही हूँ, आप उनके पास ही रहिए।"
            english = "Your location has come through. I'm arranging an ambulance now, stay right beside them."
        else:
            spoken = "Your location has come through. I'm arranging an ambulance now, so stay right beside them."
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

    def format_to_desk_reply(self, record: TriageRecord) -> AgentReply:
        lang = record.language
        english = ("I couldn't get your place. I'm connecting you to our desk, stay on the line. "
                   "If it cuts, call 108 at once.")
        spoken = {
            "ta": "இடத்தை என்னால சரியா எடுக்க முடியல. எங்க desk-ல இருக்கிறவங்க கிட்ட connect பண்றேன், "
                  "லைன்ல இருங்க. Cut ஆச்சுன்னா உடனே 108-க்கு call பண்ணுங்க.",
            "hi": "मैं आपकी जगह ठीक से नहीं समझ पाई। आपको हमारे डेस्क से जोड़ रही हूँ, लाइन पर रहिए। "
                  "कॉल कटे तो तुरंत 108 पर कॉल कीजिए।",
        }.get(lang[:2], english)
        adaptation = self._get_adaptation(record.emotion_state)
        return AgentReply(
            text_spoken=spoken, text_english=english, language=lang, emotion_state=record.emotion_state,
            pace=adaptation.pace, tone=adaptation.tone, pause_sensitivity=adaptation.pause_sensitivity,
            tool_calls=["hand_over_to_desk"],
            system_prompt_snapshot=build_emergency_system_prompt(lang, record.emotion_state, record),
        )

    def format_place_found_reply(self, record: TriageRecord, place: str) -> AgentReply:
        """Read the matched place back, so a wrong match can be heard."""
        lang = record.language
        english = f"I found {place}. I am getting an ambulance for you now, stay on the line."
        if lang.startswith("ta"):
            spoken = f"{place}, map-ல கிடைச்சிடுச்சு. இப்போவே ambulance ஏற்பாடு பண்றேன், லைன்லயே இருங்க."
        elif lang.startswith("hi"):
            spoken = f"{place} नक्शे पर मिल गया। अभी एम्बुलेंस का इंतज़ाम कर रही हूँ, लाइन पर रहिए।"
        else:
            spoken = english
        adaptation = self._get_adaptation(record.emotion_state)
        return AgentReply(
            text_spoken=spoken, text_english=english, language=lang, emotion_state=record.emotion_state,
            pace=adaptation.pace, tone=adaptation.tone, pause_sensitivity=adaptation.pause_sensitivity,
        )

    def handle_location_received(
        self,
        record: TriageRecord,
        lat: float,
        lng: float,
        accuracy_m: float,
        address_text: str,
    ) -> AgentReply:
        """Record the caller's position and acknowledge it. dispatch-api allocates the ambulance."""
        record.location_status = "RECEIVED"
        record.latitude = lat
        record.longitude = lng
        record.location_accuracy_m = accuracy_m
        record.address_text = address_text
        record.status = "DISPATCHING"
        return self.format_location_pending_dispatch_reply(record, address_text)

    @staticmethod
    def _get_adaptation(state: EmotionState):
        from app.models import EMOTION_ADAPTATIONS
        return EMOTION_ADAPTATIONS[state]
