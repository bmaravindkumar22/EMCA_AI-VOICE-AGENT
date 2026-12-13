"""Lexical & semantic distress classifier for Tamil, Tanglish, Hindi, and English."""

from __future__ import annotations

import re

from app.models import LexicalAssessment

# High-panic / severe distress phrases -> weight
_PANIC_PHRASES: dict[str, float] = {
    # Tamil Unicode
    "ஐயோ": 0.65,
    "அய்யோ": 0.65,
    "ரத்தம் கொட்டுது": 0.85,
    "ரத்தம் வருது": 0.70,
    "மூச்சு விடல": 0.90,
    "மூச்சு நின்னுடுச்சு": 0.95,
    "சீக்கிரம் வாங்க": 0.70,
    "காப்பாத்துங்க": 0.85,
    "மயங்கிட்டாங்க": 0.75,
    "சாகப் போறாங்க": 0.95,
    "பயமா இருக்கு": 0.65,
    # Tanglish
    "aiyo": 0.65,
    "ayyo": 0.65,
    "ratham kottuthu": 0.85,
    "ratham varuthu": 0.70,
    "ratham poguthu": 0.78,
    "romba ratham": 0.82,
    "moochu vidala": 0.90,
    "moochu varala": 0.90,
    "moochu thinaruthu": 0.80,
    "seekiram vanga": 0.70,
    "sikiram vanga": 0.70,
    "udane vanga": 0.75,
    "odane vanga": 0.75,
    "kapathunga": 0.85,
    "kaapathunga": 0.85,
    "help pannunga": 0.75,
    "mayangitanga": 0.75,
    "mayangitaan": 0.75,
    "mayangitaaru": 0.75,
    "mayakama": 0.70,
    "mayakkam": 0.70,
    "suyaninaivu illa": 0.80,
    "ninaivu illa": 0.78,
    "bayama iruku": 0.65,
    "romba blood": 0.80,
    # English
    "not breathing": 0.95,
    "stopped breathing": 0.95,
    "so much blood": 0.85,
    "bleeding heavily": 0.85,
    "bleeding a lot": 0.80,
    "please hurry": 0.75,
    "hurry up": 0.70,
    "dying": 0.90,
    "going to die": 0.95,
    "unconscious": 0.75,
    "unconcious": 0.75,
    "fainted": 0.72,
    "collapsed": 0.72,
    "stroke": 0.75,
    "heart attack": 0.85,
    "cardiac arrest": 0.90,
    "help me": 0.75,
    "save him": 0.80,
    "save her": 0.80,
    "oh god": 0.65,
    "please help": 0.70,
    # Hindi / Hinglish
    "bahut khoon": 0.85,
    "saans nahi": 0.95,
    "jaldi aao": 0.75,
    "bachao": 0.85,
    "खून बह रहा": 0.85,
    "सांस नहीं": 0.95,
    "जल्दी आओ": 0.75,
}

_URGENCY_PHRASES: dict[str, float] = {
    # Tamil / Tanglish
    "விபத்து": 0.25,
    "ஆக்சிடென்ட்": 0.25,
    "ஆம்புலன்ஸ்": 0.20,
    "அவசரம்": 0.50,
    "சீக்கிரம்": 0.55,
    "வலிக்குது": 0.45,
    "அடிபட்டுருச்சு": 0.35,
    "ratham": 0.48,
    "seekiram": 0.55,
    "sikiram": 0.55,
    "udane": 0.50,
    "odane": 0.50,
    "ambulance venum": 0.45,
    "romba emergency": 0.60,
    "accident": 0.25,
    "ambulance": 0.20,
    "urgent": 0.55,
    "emergency": 0.45,
    "fast": 0.55,
    "quick": 0.50,
    "hurry": 0.60,
    "serious": 0.50,
    "critical": 0.60,
    "blood": 0.50,
    "bleeding": 0.50,
    "head injury": 0.55,
    "chest pain": 0.55,
    "fracture": 0.35,
    "jaldi": 0.55,
}

_SHOCK_PHRASES: dict[str, float] = {
    "பேச முடியல": 0.75,
    "கை கால் நடுங்குது": 0.70,
    "என்ன பண்றதுன்னே தெரியல": 0.70,
    "pesa mudiyala": 0.75,
    "can't speak": 0.75,
    "cant speak": 0.75,
    "shocked": 0.70,
    "shaking": 0.65,
    "frozen": 0.70,
    "hello?": 0.25,
}

_MEDICAL_FLAG_PATTERNS: dict[str, list[str]] = {
    "not_breathing": ["மூச்சு விடல", "மூச்சு நின்னுடுச்சு", "moochu vidala", "moochu varala", "not breathing", "stopped breathing", "saans nahi", "सांस नहीं"],
    "heavy_bleeding": ["ரத்தம் கொட்டுது", "ratham kottuthu", "ratham poguthu", "romba ratham", "romba blood", "so much blood", "bleeding heavily", "bleeding a lot", "bahut khoon", "खून बह रहा"],
    "unconscious": ["மயங்கிட்டாங்க", "மயக்கமா", "பேசல", "கண் திறக்கல", "mayangitanga", "mayangitaan", "mayangitaaru", "mayakama", "suyaninaivu illa", "unconscious", "unconcious", "fainted", "not responding", "behosh", "बेहोश"],
    "head_trauma": ["தலையில் அடி", "தலை", "thalai", "head injury", "head bleeding", "sir mein chot"],
    "chest_pain": ["நெஞ்சு வலி", "nenju vali", "chest pain"],
    "trapped": ["மாட்டிக்கிட்டாங்க", "vandi ulla", "trapped", "stuck in"],
}


def analyze_lexical_distress(text: str) -> LexicalAssessment:
    """Score distress, urgency, shock, and medical flags from caller utterance text."""
    cleaned = text.strip()
    if not cleaned:
        return LexicalAssessment()

    lowered = cleaned.lower()
    matched: list[str] = []
    panic_hits: list[float] = []
    urgency_hits: list[float] = []
    shock_hits: list[float] = []

    for phrase, weight in _PANIC_PHRASES.items():
        if phrase in lowered:
            matched.append(phrase)
            panic_hits.append(weight)

    for phrase, weight in _URGENCY_PHRASES.items():
        if phrase in lowered:
            if phrase not in matched:
                matched.append(phrase)
            urgency_hits.append(weight)

    for phrase, weight in _SHOCK_PHRASES.items():
        if phrase in lowered:
            if phrase not in matched:
                matched.append(phrase)
            shock_hits.append(weight)

    # Punctuation / repetition cues (e.g. "please!!!", ALL CAPS)
    exclamations = cleaned.count("!")
    has_all_caps = bool(re.search(r"\b[A-Z]{4,}\b", cleaned))
    emphasis_boost = min(0.25, exclamations * 0.08 + (0.12 if has_all_caps else 0.0))

    panic_score = min(1.0, (max(panic_hits) if panic_hits else 0.0) + 0.12 * max(0, len(panic_hits) - 1) + emphasis_boost)
    urgency_score = min(1.0, (max(urgency_hits) if urgency_hits else 0.0) + 0.1 * max(0, len(urgency_hits) - 1) + emphasis_boost * 0.5)
    shock_score = min(1.0, max(shock_hits) if shock_hits else 0.0)

    medical_flags: list[str] = []
    for flag, patterns in _MEDICAL_FLAG_PATTERNS.items():
        if any(p in lowered for p in patterns):
            medical_flags.append(flag)

    return LexicalAssessment(
        panic_score=round(panic_score, 4),
        urgency_score=round(urgency_score, 4),
        shock_score=round(shock_score, 4),
        matched_phrases=matched,
        medical_flags=medical_flags,
    )
