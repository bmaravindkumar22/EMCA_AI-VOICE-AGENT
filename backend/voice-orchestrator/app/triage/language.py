"""Which language the call is in. Every call starts in Tamil."""

from __future__ import annotations

import re

SUPPORTED = {"ta-IN": "Tamil", "en-IN": "English", "hi-IN": "Hindi"}
# A word or two in another language is normal in Tamil speech; a whole sentence means they speak it.
WORDS_TO_SWITCH = 4

_NAMES = {
    "en-IN": r"\benglish\b|இங்கிலீஷ்|ஆங்கில|अंग्रेज़ी|अंग्रेजी|इंग्लिश",
    "hi-IN": r"\bhindi\b|ஹிந்தி|இந்தி(?!ய)|हिंदी|हिन्दी",
    "ta-IN": r"\btamil\b(?!\s*nadu)|தமிழ்(?!\s*நாடு)|तमिल(?!\s*नाडु)",
}
_ASKING = r"speak|talk|please|in (?:english|hindi|tamil)|பேச|பேசு|சொல்ல|-ல\b|ல பேச|बोल|बात|में"
_REFUSING = r"\bdon'?t\b|\bnot\b|வேணாம்|வேண்டாம்|தெரியாது|வராது|नहीं"


def requested_language(text: str) -> str:
    """The language the caller asked to be spoken to in, or "" if they did not ask."""
    lower = text.lower()
    for code, names in _NAMES.items():
        if not re.search(names, lower) or re.search(_REFUSING, lower):
            continue
        if len(lower.split()) <= 3 or re.search(_ASKING, lower):
            return code
    return ""
