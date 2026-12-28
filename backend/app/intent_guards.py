"""Deterministic guards for Parivaar intent understanding.

Handles edge cases that LLMs routinely get wrong in Hindi / Marathi / Hinglish / English:
- IST date resolution (today/tomorrow/day-after, weekdays, next week, explicit dates)
- Reply language enforcement matching the user's input language (no hard-coded Hindi)
- Negation/cancellation detection (never create a reminder/message when negated)
- Two-task compound detection (clarify honestly instead of silently dropping one task)
- Unknown person detection (never save under Everyone or use raw text as title)
- Truthfulness guard (when needs_clarification=True or created=None, never claim set/sent)
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import re

IST = timezone(timedelta(hours=5, minutes=30))

# Monday=0 .. Sunday=6
_WEEKDAY_PATTERNS: list[tuple[int, tuple[str, ...]]] = [
    (0, ("monday", "mon", "सोमवार", "somwar", "somvaar")),
    (1, ("tuesday", "tue", "tues", "मंगलवार", "मंगळवार", "mangalwar", "mangalvaar")),
    (2, ("wednesday", "wed", "बुधवार", "budhwar", "budhvaar")),
    (3, ("thursday", "thu", "thur", "thurs", "गुरुवार", "बृहस्पतिवार", "guruwar", "guruvaar")),
    (4, ("friday", "fri", "शुक्रवार", "shukrawar", "shukravaar")),
    (5, ("saturday", "sat", "शनिवार", "shaniwar", "shanivaar")),
    (6, ("sunday", "sun", "रविवार", "आइतवार", "raviwar", "ravivaar")),
]

_MONTH_MAP: dict[str, int] = {
    "jan": 1, "january": 1, "जनवरी": 1, "जानेवारी": 1,
    "feb": 2, "february": 2, "फरवरी": 2, "फेब्रुवारी": 2,
    "mar": 3, "march": 3, "मार्च": 3,
    "apr": 4, "april": 4, "अप्रैल": 4, "एप्रिल": 4,
    "may": 5, "मई": 5, "मे": 5,
    "jun": 6, "june": 6, "जून": 6,
    "jul": 7, "july": 7, "जुलाई": 7, "जुलै": 7,
    "aug": 8, "august": 8, "अगस्त": 8, "ऑगस्ट": 8,
    "sep": 9, "sept": 9, "september": 9, "सितंबर": 9, "सप्टेंबर": 9,
    "oct": 10, "october": 10, "अक्टूबर": 10, "ऑक्टोबर": 10,
    "nov": 11, "november": 11, "नवंबर": 11, "नोव्हेंबर": 11,
    "dec": 12, "december": 12, "दिसंबर": 12, "दिसम्बर": 12, "डिसेंबर": 12,
}

_MR_MARKERS = (
    "ळ", "आहे", "नाही", "मला", "तुला", "माझा", "माझी", "तुझा", "उद्या",
    "परवा", "आठवण", "सांग", "पाठव", "नको", "कधी", "कोणाला", "पाहिजे", "करायचा",
)

_NON_PERSON_STOPWORDS = {
    "me", "myself", "us", "everyone", "all", "nobody", "someone", "him", "her",
    "them", "you", "mujhe", "mujhko", "hum", "hume", "sabko", "koi", "kisi",
    "mala", "amhala", "aaj", "kal", "parso", "parva", "udya", "today", "tomorrow",
    "subah", "shaam", "raat", "morning", "evening", "night", "afternoon",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "this", "next", "please", "pls", "just", "ko", "to", "a", "an", "the",
    "medicine", "dawai", "bill", "walk", "call", "yoga", "water", "chai", "tea",
    "baad", "der", "thodi", "ek", "do", "teen", "that", "about", "for",
}

_KNOWN_ALIASES = {
    "mummy", "mom", "mother", "maa", "ma", "माँ", "मम्मी", "आई", "aai",
    "papa", "dad", "father", "pitaji", "पिता", "पापा", "बाबा", "baba",
    "dadi", "grandma", "grandmother", "दादी", "आजी", "aaji",
    "jivhesh", "you", "self",
}

_CONFIRMATION_RE = re.compile(
    r"(?:"
    r"सेट कर दिया|सेट कर दूँगा|सेट कर दी|बना दिया|लगा दिया|जोड़ दिया|"
    r"भेज दिया|भेज दूँगा|संदेश भेज|रिमाइंडर सेट|आठवण लावून देतो|आठवण लावली|"
    r"लावून दिली|पाठवून देतो|पाठवला आहे|सेट केला आहे|"
    r"\bset kar diya\b|\bset kar dunga\b|\bbhej diya\b|\bbhej dunga\b|"
    r"\breminder (?:is )?set\b|\bi(?:'ve| have) set\b|\bmessage (?:has been )?sent\b|"
    r"\bsaved your\b|\bcreated a reminder\b|\bcreated the reminder\b"
    r")",
    re.IGNORECASE,
)

_NEGATION_RE = re.compile(
    r"(?:"
    r"\bdon'?t\s+(?:remind|set|send|message|tell|save|add)\b|"
    r"\bdo\s+not\s+(?:remind|set|send|message|tell|save|add)\b|"
    r"\bnevermind\b|\bnever\s+mind\b|\bcancel\b|\bno\s+reminder\b|\bno\s+message\b|"
    r"\bmat\s+(?:yaad\s+dilana|bhejo|bhejna|lagao|lagana|karna|set\s+karo)\b|"
    r"\byaad\s+mat\s+dilana\b|\bsend\s+mat\s+karo\b|"
    r"मत याद दिलाना|याद मत दिलाना|मत भेजो|मत भेजना|मत लगाओ|मत लगाना|रद्द कर|नहीं चाहिए|नहीं लगाना|"
    r"आठवण नको|नको आठवण|पाठवू नको|लावायची नाही|नको लावू|नको करू|रद्द करा"
    r")",
    re.IGNORECASE,
)

_CLARIFY_TEXT = {
    "mr": "थोडं स्पष्ट सांगाल का? काय आणि कधी आठवण करायची आहे?",
    "hi": "थोड़ा स्पष्ट बताइए, क्या और कब याद दिलाना है?",
    "en": "Could you clarify what and when?",
}

_NEGATION_REPLY = {
    "mr": "ठीक आहे, कोणताही रिमाइंडर किंवा संदेश लावलेला नाही.",
    "hi": "ठीक है, कोई रिमाइंडर या संदेश नहीं बनाया गया है।",
    "en": "Okay, I didn't create any reminder or message.",
}

_TWO_TASK_REPLY = {
    "mr": "तुम्ही दोन गोष्टी सांगितल्या आहेत. आधी कोणतं काम लावू — की एक-एक करून सांगाल?",
    "hi": "आपने दो काम बताए हैं। पहले कौन सा लगाऊँ — या एक-एक करके बता दीजिए?",
    "en": "It sounds like you mentioned two tasks. Which one should I save first, or tell me one at a time?",
}

_PAST_TIME_REPLY = {
    "mr": "ही वेळ निघून गेली आहे. पुढची कोणती वेळ लावायची?",
    "hi": "यह समय बीत चुका है। आगे का कौन सा समय लगाऊँ?",
    "en": "That time has already passed. What future time should I set?",
}

_INVALID_TIME_REPLY = {
    "mr": "कृपया वेळ पुन्हा सांगा.",
    "hi": "कृपया समय दोबारा बताइए।",
    "en": "Could you repeat the time you'd like?",
}

_CONFIRM_REMINDER_REPLY = {
    "mr": "ठीक आहे, आठवण लावून देतो.",
    "hi": "ठीक है, रिमाइंडर सेट कर दिया है।",
    "en": "Got it, I've set the reminder.",
}

_CONFIRM_MESSAGE_SAVED_REPLY = {
    "mr": "ठीक आहे, {name} साठी संदेश जतन केला आहे (केवळ अ‍ॅपमध्ये पूर्वावलोकन).",
    "hi": "ठीक है, {name} के लिए संदेश सेव कर दिया है (केवल ऐप में पूर्वावलोकन)।",
    "en": "Got it, I've saved the message for {name} (preview only in this app).",
}


def resolve_reply_lang(text: str, requested_language: str) -> str:
    """Return canonical language key ('en', 'mr', 'hi') matching the user's input."""
    req = (requested_language or "").strip().lower()
    has_devanagari = bool(re.search(r"[\u0900-\u097F]", text or ""))
    if req.startswith("en") and not has_devanagari:
        return "en"
    if req.startswith("mr"):
        return "mr"
    if has_devanagari and any(m in (text or "") for m in _MR_MARKERS):
        return "mr"
    if req.startswith("en"):
        return "en"
    return "hi"


def _has_devanagari(text: str) -> bool:
    return bool(re.search(r"[\u0900-\u097F]", text or ""))


def _has_word(text: str, token: str) -> bool:
    if any("\u0900" <= ch <= "\u097F" for ch in token):
        return token in text
    return bool(re.search(rf"\b{re.escape(token)}\b", text, re.IGNORECASE))


def _is_next_week_modifier(text: str) -> bool:
    lower = text.lower()
    return bool(
        re.search(
            r"\b(?:next\s+week|agle\s+hafte|agle|next)\b|अगले हफ्ते|पुढच्या आठवड्यात|अगले|पुढच्या",
            lower,
        )
    )


def resolve_ist_date(text: str, current_ist: datetime) -> date | None:
    """Deterministically resolve an explicit, relative, or weekday date from text in IST.

    Returns None when no date cue is present in the utterance.
    """
    today = current_ist.astimezone(IST).date()
    lower = (text or "").lower()

    # 1. Explicit ISO date YYYY-MM-DD
    m_iso = re.search(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b", text)
    if m_iso:
        try:
            return date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
        except ValueError:
            pass

    # 2. Explicit DD Month or Month DD (English/Hindi/Marathi)
    month_names = "|".join(re.escape(k) for k in sorted(_MONTH_MAP, key=len, reverse=True))
    m_dm = re.search(rf"\b(\d{{1,2}})\s*(?:st|nd|rd|th)?\s+({month_names})(?:\s+(20\d{{2}}))?", lower)
    if m_dm:
        day, mon_s, yr_s = int(m_dm.group(1)), m_dm.group(2), m_dm.group(3)
        mon = _MONTH_MAP.get(mon_s)
        if mon:
            year = int(yr_s) if yr_s else today.year
            try:
                candidate = date(year, mon, day)
                if not yr_s and candidate < today:
                    candidate = date(year + 1, mon, day)
                return candidate
            except ValueError:
                pass

    m_md = re.search(rf"({month_names})\s+(\d{{1,2}})\s*(?:st|nd|rd|th)?(?:\s+(20\d{{2}}))?", lower)
    if m_md:
        mon_s, day, yr_s = m_md.group(1), int(m_md.group(2)), m_md.group(3)
        mon = _MONTH_MAP.get(mon_s)
        if mon:
            year = int(yr_s) if yr_s else today.year
            try:
                candidate = date(year, mon, day)
                if not yr_s and candidate < today:
                    candidate = date(year + 1, mon, day)
                return candidate
            except ValueError:
                pass

    # 3. Weekday names (en / hi / mr)
    has_next = _is_next_week_modifier(text)
    for target_wd, tokens in _WEEKDAY_PATTERNS:
        if any(_has_word(text, tok) for tok in tokens):
            delta = (target_wd - today.weekday()) % 7
            if delta == 0:
                delta = 7
            elif has_next and ("next week" in lower or "अगले हफ्ते" in text or "पुढच्या आठवड्यात" in text):
                # "next week Monday" -> push into next calendar week if delta < 7 days from today's week
                days_to_next_monday = 7 - today.weekday()
                candidate = today + timedelta(days=days_to_next_monday + target_wd)
                return candidate
            elif has_next and delta <= 3:
                delta += 7
            return today + timedelta(days=delta)

    # 4. Relative words (check day-after BEFORE tomorrow/today)
    if any(_has_word(text, w) for w in ("परसों", "परवा", "parso", "parva")) or "day after tomorrow" in lower:
        return today + timedelta(days=2)
    if any(_has_word(text, w) for w in ("कल", "उद्या", "kal", "udya", "tomorrow")):
        return today + timedelta(days=1)
    if any(_has_word(text, w) for w in ("आज", "aaj", "today")):
        return today
    if "next week" in lower or "अगले हफ्ते" in text or "पुढच्या आठवड्यात" in text:
        return today + timedelta(days=7)

    return None


def is_negated(text: str) -> bool:
    return bool(_NEGATION_RE.search(text or ""))


def has_multiple_tasks(text: str) -> bool:
    """Detect compound utterances containing two distinct reminder/message actions."""
    t = (text or "").strip()
    if not t:
        return False
    parts = re.split(r"\b(?:and|aur)\b|और|आणि|\s*;\s*", t, flags=re.IGNORECASE)
    if len(parts) < 2:
        return False
    action_cue = re.compile(
        r"(?:\b(?:remind|call|send|message|tell|take|buy|pay|walk|meet|visit|bolo|bhejo|yaad|dawai|bill|doctor|sabji|milk|yoga)\b|"
        r"याद|दिलाना|बोलो|भेजो|आठवण|सांग|पाठव|दवाई|बिल|कॉल|फ़ोन|फोन|सैर|डॉक्टर)",
        re.IGNORECASE,
    )
    time_cue = re.compile(r"\b\d{1,2}(?::\d{2})?\s*(?:am|pm|baje)?\b|बजे|वाजता", re.IGNORECASE)
    action_parts = sum(1 for p in parts if action_cue.search(p))
    time_parts = sum(1 for p in parts if time_cue.search(p))
    return action_parts >= 2 or (time_parts >= 2 and action_parts >= 1)


def detect_unknown_person(text: str, family_names: list[str]) -> str | None:
    """Return an explicitly-named person who is NOT in family_names, or None."""
    known = {n.strip().lower() for n in family_names if n.strip()} | _KNOWN_ALIASES
    candidates: list[str] = []

    patterns = [
        # English: "tell Rajesh ...", "remind Rajesh ...", "message Rajesh ..."
        r"(?i:\b(?:tell|remind|message|text)\b)\s+([A-Z][a-z]{2,20})\b",
        # Hinglish: "Rajesh ko bolo/batao/yaad/message"
        r"\b([A-Za-z]{2,20})\s+ko\s+(?:bolo|bol|batao|bata|yaad|message|msg|bhej|bhejo|send|call)\b",
        # Hindi Devanagari: "राजेश को बोलो/बताओ/याद/संदेश"
        r"([\u0900-\u097F]{2,20})\s+को\s+(?:बोलो|बताओ|बता|याद|संदेश|मैसेज|भेजो|कहना)",
        # Marathi Devanagari: "राजेशला सांग/आठवण/मेसेज"
        r"([\u0900-\u097F]{2,20}?)(?:ला|ना)\s+(?:सांग|आठवण|मेसेज|संदेश|पाठव)",
    ]

    for pat in patterns:
        for m in re.finditer(pat, text or ""):
            name = m.group(1).strip()
            low = name.lower()
            if low in _NON_PERSON_STOPWORDS or low in known:
                continue
            candidates.append(name)

    return candidates[0] if candidates else None


def looks_like_confirmation(reply_text: str) -> bool:
    return bool(_CONFIRMATION_RE.search(reply_text or ""))


def get_clarify_reply(lang_key: str) -> str:
    return _CLARIFY_TEXT.get(lang_key, _CLARIFY_TEXT["hi"])


def get_negation_reply(lang_key: str) -> str:
    return _NEGATION_REPLY.get(lang_key, _NEGATION_REPLY["hi"])


def get_two_task_reply(lang_key: str) -> str:
    return _TWO_TASK_REPLY.get(lang_key, _TWO_TASK_REPLY["hi"])


def get_past_time_reply(lang_key: str) -> str:
    return _PAST_TIME_REPLY.get(lang_key, _PAST_TIME_REPLY["hi"])


def get_invalid_time_reply(lang_key: str) -> str:
    return _INVALID_TIME_REPLY.get(lang_key, _INVALID_TIME_REPLY["hi"])


def get_unknown_person_reply(lang_key: str, unknown_name: str, family_names: list[str]) -> str:
    names = ", ".join(family_names) if family_names else ""
    if lang_key == "mr":
        return (
            f"{unknown_name} कुटुंबाच्या यादीत नाहीत. कोणासाठी लावायचं? कुटुंबात: {names}."
            if names
            else f"{unknown_name} कुटुंबाच्या यादीत नाहीत."
        )
    if lang_key == "en":
        return (
            f"{unknown_name} isn't in your family list. Who did you mean? Family members: {names}."
            if names
            else f"{unknown_name} isn't in your family list."
        )
    return (
        f"{unknown_name} परिवार की सूची में नहीं हैं। किसके लिए करना है? परिवार में: {names}।"
        if names
        else f"{unknown_name} परिवार की सूची में नहीं हैं।"
    )


def get_confirm_reminder_reply(lang_key: str) -> str:
    return _CONFIRM_REMINDER_REPLY.get(lang_key, _CONFIRM_REMINDER_REPLY["hi"])


def get_confirm_message_saved_reply(lang_key: str, person_name: str) -> str:
    tpl = _CONFIRM_MESSAGE_SAVED_REPLY.get(lang_key, _CONFIRM_MESSAGE_SAVED_REPLY["hi"])
    return tpl.format(name=person_name)


def needs_language_fix(reply_text: str, lang_key: str) -> bool:
    """Detect obvious script mismatch (e.g. Devanagari returned for English input)."""
    if not reply_text:
        return True
    if lang_key == "en" and _has_devanagari(reply_text):
        return True
    if lang_key in ("hi", "mr") and not _has_devanagari(reply_text):
        return True
    return False
