"""Deterministic guards for Parivaar intent understanding.

Handles edge cases that LLMs routinely get wrong in Hindi / Marathi / Hinglish / English:
- Script & lexical language detection (input text ALWAYS overrides mismatched language_code)
- IST date resolution (today/tomorrow/day-after, weekdays, next week, explicit dates)
- Person alias matching (बाबा/बाबांना=Papa, आई/मम्मी=Mummy, दादी/आजी=Dadi, etc.)
- Negation/cancellation detection (Marathi करू नको/नको/नाही आठवण, Hindi मत/नहीं, English don't)
- Vague utterance detection (वो काम बाद में, ते काम नंतर, that thing later)
- Two-task compound detection (clarify honestly instead of silently dropping one task)
- Unknown person detection (never save under Everyone or use raw text as title)
- Echo-prefix stripping for warm general replies
- Truthfulness guard (when needs_clarification=True or created=None, never claim set/sent)
- Rich confirmations repeating task + person + IST date/time in the exact input language
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import re

IST = timezone(timedelta(hours=5, minutes=30))

# Monday=0 .. Sunday=6
_WEEKDAY_PATTERNS: list[tuple[int, tuple[str, ...]]] = [
    (0, ("monday", "mon", "सोमवार", "सोमवारी", "somwar", "somvaar")),
    (1, ("tuesday", "tue", "tues", "मंगलवार", "मंगळवार", "मंगळवारी", "mangalwar", "mangalvaar")),
    (2, ("wednesday", "wed", "बुधवार", "बुधवारी", "budhwar", "budhvaar")),
    (3, ("thursday", "thu", "thur", "thurs", "गुरुवार", "गुरुवारी", "बृहस्पतिवार", "guruwar", "guruvaar")),
    (4, ("friday", "fri", "शुक्रवार", "शुक्रवारी", "shukrawar", "shukravaar")),
    (5, ("saturday", "sat", "शनिवार", "शनिवारी", "shaniwar", "shanivaar")),
    (6, ("sunday", "sun", "रविवार", "रविवारी", "आइतवार", "raviwar", "ravivaar")),
]

_WEEKDAY_LABEL = {
    "en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
    "hi": ("सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"),
    "mr": ("सोमवार", "मंगळवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"),
}

_MONTH_LABEL = {
    "en": ("", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
    "hi": ("", "जनवरी", "फरवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"),
    "mr": ("", "जानेवारी", "फेब्रुवारी", "मार्च", "एप्रिल", "मे", "जून", "जुलै", "ऑगस्ट", "सप्टेंबर", "ऑक्टोबर", "नोव्हेंबर", "डिसेंबर"),
}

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

# Family name aliases (canonical lowercase DB name -> accepted tokens incl. Devanagari inflections)
NAME_ALIASES: dict[str, tuple[str, ...]] = {
    "mummy": (
        "mummy", "mom", "mother", "maa", "ma", "mummyji", "aai", "aaila",
        "माँ", "मां", "मम्मी", "मम्मीजी", "मम्मीला", "आई", "आईला", "आईंना", "आइ", "माताजी",
    ),
    "papa": (
        "papa", "dad", "father", "pitaji", "pita", "papaji", "pappa", "baba", "babanna", "babala",
        "पिता", "पिताजी", "पापा", "पापाजी", "पापाला", "बाबा", "बाबांना", "बाबाला", "बाबांची",
    ),
    "dadi": (
        "dadi", "dadiji", "grandma", "grandmother", "aaji", "aajila", "aajinna",
        "दादी", "दादीजी", "दादीला", "आजी", "आजीला", "आजींना",
    ),
}

_KNOWN_ALIASES = {tok.lower() for vals in NAME_ALIASES.values() for tok in vals} | {
    "jivhesh", "you", "self",
}

# Relation synonym groups for dynamic DB relation matching (never hardcoded to seed names).
_RELATION_GROUPS: tuple[tuple[str, ...], ...] = (
    ("uncle", "chacha", "kaka", "mama", "tau", "चाचा", "काका", "मामा", "ताऊ"),
    ("aunt", "aunty", "chachi", "kaki", "mami", "mavshi", "maushi", "bua", "चाची", "काकी", "मामी", "मावशी", "बुआ", "आत्या"),
    ("grandfather", "grandpa", "dada", "dadaji", "ajoba", "aajoba", "atoba", "nana", "nanaji", "दादा", "दादाजी", "आजोबा", "आतोबा", "नाना", "नानाजी"),
    ("grandmother", "grandma", "dadi", "dadiji", "aaji", "nani", "naniji", "दादी", "दादीजी", "आजी", "नानी", "नानीजी"),
    ("mother", "mom", "maa", "aai", "माँ", "मां", "मम्मी", "आई"),
    ("father", "dad", "papa", "baba", "पिता", "पापा", "बाबा"),
    ("sister", "didi", "tai", "behen", "बहन", "दीदी", "ताई"),
    ("brother", "bhai", "bhau", "भाई", "भाऊ"),
    ("friend", "dost", "mitra", "दोस्त", "मित्र"),
    ("wife", "patni", "bayko", "पत्नी", "बायको"),
    ("husband", "pati", "navra", "पति", "पती", "नवरा"),
    ("son", "beta", "mulga", "बेटा", "मुलगा"),
    ("daughter", "beti", "mulgi", "बेटी", "मुलगी"),
    ("cousin", "कजिन"),
)

_DEV_TO_LATIN: dict[str, str] = {
    "अ": "a", "आ": "a", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au",
    "ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "्": "",
    "ं": "n", "ँ": "n", "ः": "h",
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "ळ": "l", "व": "v",
    "श": "sh", "ष": "sh", "स": "s", "ह": "h",
    "ड़": "r", "ढ़": "rh", "क़": "q", "ख़": "kh", "ग़": "g", "ज़": "z", "फ़": "f",
}


def _strip_postposition(token: str) -> str:
    s = (token or "").strip()
    if len(s) <= 2:
        return s
    # Never strip a suffix off a standalone relation word like 'काका', 'काकी', 'नाना', 'मामा'
    low = s.lower()
    for grp in _RELATION_GROUPS:
        if low in grp:
            return s
    stripped = re.sub(r"(?:ंना|ला|ना|जी|को|की|का|च्या|चे|ची)$", "", s).strip()
    return stripped if len(stripped) >= 2 else s


def _phonetic_key(text: str) -> str:
    """Rough Devanagari/Latin phonetic key so dynamic names match across scripts."""
    raw = _strip_postposition((text or "").strip().lower())
    out: list[str] = []
    for ch in raw:
        if ch in _DEV_TO_LATIN:
            out.append(_DEV_TO_LATIN[ch])
        elif "a" <= ch <= "z":
            out.append(ch)
    s = "".join(out)
    # Normalize common Latin spelling variants: oo->u, ee->i, w->v, aa->a
    s = s.replace("oo", "u").replace("ee", "i").replace("aa", "a").replace("w", "v")
    # Strip vowels except leading char to tolerate inherent schwa ('a') differences
    if len(s) <= 1:
        return s
    return s[0] + re.sub(r"[aeiou]", "", s[1:])


def _relation_group_for(token: str) -> tuple[str, ...] | None:
    low = _strip_postposition((token or "").strip().lower())
    if not low:
        return None
    for grp in _RELATION_GROUPS:
        if low in grp:
            return grp
    return None


def _is_self_like(member) -> bool:
    name = (getattr(member, "name", "") or "").strip().lower()
    rel = (getattr(member, "relation", "") or "").strip().lower()
    return name == "jivhesh" or rel in ("you", "self", "मी", "मैं", "आप")


_NO_FAMILY_REPLY = {
    "mr": "अजून कुटुंबातील कोणाचंही नाव जोडलेलं नाही. कृपया आधी कुटुंब विभागात जाऊन एखादं नाव जोडा.",
    "hi": "अभी परिवार का कोई सदस्य नहीं जुड़ा है। कृपया पहले परिवार अनुभाग में जाकर किसी का नाम जोड़ें।",
    "en": "No family members are added yet. Please add a family member first in the Family section.",
}


def get_no_family_reply(lang_key: str) -> str:
    return _NO_FAMILY_REPLY.get(lang_key, _NO_FAMILY_REPLY["hi"])

_MR_DEV_MARKERS = (
    "ळ", "आहे", "आहोत", "नाही", "मला", "तुला", "माझा", "माझी", "माझे", "तुझा", "तुझी", "तुझं",
    "उद्या", "परवा", "आठवण", "सांग", "सांगा", "सांगू", "पाठव", "पाठवा", "पाठवू", "नको", "नका", "नकोस",
    "कधी", "कोणाला", "कोणाशी", "पाहिजे", "करायचा", "करायची", "करायचं", "लावू", "लाव", "लावा",
    "लावून", "बाबांना", "बाबाला", "आईला", "आजीला", "आजींना", "ते काम", "नंतर", "करू नको",
    "करू नका", "होतं", "झालं", "झाली", "येतो", "येते", "येतेय", "बोलणं", "तुमचा", "तुमची", "तुमचं",
    "आपण", "आपल्याला", "सकाळी", "संध्याकाळी", "रात्री", "वाजता", "दुपारी", "असं", "तसं", "कसं",
    "काय", "कुठे", "कोण", "खूप", "थोडं", "छान", "नक्की", "चहा", "जेवण", "औषध", "औषधाची",
    "घरी", "आलो", "आली", "हवं", "हवी", "वेळ", "घ्या", "द्या", "करा", "फिरायला", "मंदिरात",
    "चष्मे", "काळजी", "अवघडली", "चुकली", "उशीर", "पाऊस", "ऊन", "थंड", "गुरुवारी", "सोमवारी",
    "मंगळवारी", "बुधवारी", "शुक्रवारी", "शनिवारी", "रविवारी", "दादीला", "दादाला", "बोलून",
)

_HI_DEV_MARKERS = (
    "है", "हैं", "हूँ", "हुए", "था", "थी", "थे", "नहीं", "मत", "मुझे", "तुझे", "मेरा", "मेरी", "मेरे",
    "तेरा", "तेरी", "आपका", "आपकी", "मैं", "हम", "कल", "परसों", "याद", "दिलाना", "दिलाओ", "दिलाइए",
    "बताओ", "बताइए", "बोलो", "भेजो", "भेजिए", "कब", "किसे", "किसको", "क्या", "क्यों", "कैसे",
    "कहाँ", "कौन", "करना", "करनी", "करने", "दवाई", "दवा", "से ", " को ", " को", "के लिए", "की ",
    "में", "और", "लेकिन", "फिर", "अभी", "बाद में", "वो काम", "वह काम", "बहुत", "थोड़ा", "थोड़ी",
    "अच्छा", "ठीक है", "मम्मी", "पापा", "सकूँ", "दूँगा", "करूँगा", "आऊँगा", "जाऊँगा", "रहा", "रही",
    "रहे", "हुई", "हुआ", "गया", "गई", "गए", "सुबह", "शाम", "रात", "बजे", "दोपहर", "तबीयत",
    "चाहिए", "दीजिए", "कीजिए", "लगाओ", "लगाना", "लगाइए", "रिमाइंडर", "संदेश", "बीत", "चुका",
    "आगे", "चिंता", "समझ", "ध्यान", "रखना", "जल्दी", "कॉल कर", "फोन कर", "फ़ोन कर", "लेना",
    "देना", "हटा", "जोड", "जोड़", "बोलिए", "माँ", "दादी", "पिता",
)

_HINGLISH_MARKERS = {
    "aaj", "kal", "parso", "parva", "udya", "ko", "bolo", "bol", "batao", "bata",
    "yaad", "dilana", "dilao", "dawai", "kise", "kisko", "karna", "karni", "karo",
    "hai", "hain", "hoon", "hun", "nahi", "nahin", "mat", "aapka", "aapki", "mera",
    "meri", "mere", "main", "mujhe", "mujhko", "hum", "baje", "subah", "shaam",
    "raat", "baad", "mein", "thodi", "thoda", "der", "kuch", "koi", "woh", "wo",
    "kaam", "baat", "hui", "hua", "tha", "thi", "bhej", "bhejo", "bhejna", "laga",
    "lagao", "lagana", "aaunga", "aaungi", "jaunga", "jaungi", "raha", "rahi", "rahe",
    "gaya", "gayi", "gaye", "theek", "thik", "accha", "achha", "bahut", "zyada",
    "chahiye", "dekh", "sun", "samajh", "sab", "abhi", "phir", "aur", "lekin",
    "kya", "kab", "kaise", "kaun", "kitne", "kahan", "kyun", "tabiyat", "chhoot",
    "bhool", "ghar", "paani", "chai", "khana", "dost", "aai", "aaji", "baba",
    "babanna", "aaila", "aajila", "sang", "aathvan", "nako", "nakko", "nantar",
    "konala", "ahe", "mala", "tula", "majha", "majhi", "karaycha", "karaychi",
}

_MR_ROMAN_MARKERS = {
    "udya", "parva", "sang", "aathvan", "nako", "nakko", "nantar", "konala",
    "ahe", "mala", "tula", "majha", "majhi", "karaycha", "karaychi", "babanna",
    "aaila", "aajila", "aai", "aaji", "baba", "kiti", "kasa", "kashi",
}

_ENGLISH_MARKERS = {
    "the", "is", "are", "was", "were", "will", "would", "should", "could", "have",
    "has", "had", "did", "does", "don't", "dont", "doesn't", "didn't", "won't",
    "can't", "not", "please", "remind", "tell", "send", "message", "who", "what",
    "when", "where", "why", "how", "today", "tomorrow", "yesterday", "later",
    "thing", "stuff", "that", "this", "with", "from", "about", "for", "your",
    "her", "his", "our", "their", "you", "got", "call", "speak", "spoke", "last",
    "time", "take", "bring", "need", "want", "give", "buy", "pay", "visit", "come",
    "reach", "office", "doctor", "medicine", "glasses", "walk", "bill", "morning",
    "evening", "night", "afternoon", "monday", "tuesday", "wednesday", "thursday",
    "friday", "saturday", "sunday", "next", "week", "first", "maybe", "something",
    "someone", "everyone", "cancel", "never", "mind", "very", "tired", "happy",
    "sad", "rain", "raining", "cold", "hot", "missed", "early", "ready", "tea",
    "coffee", "rest", "well", "health", "thank", "thanks", "hello", "hey", "good",
    "nice", "great", "selected", "reading", "appointment", "checkup", "forget",
    "about", "already", "still", "just", "only", "and", "but", "i'm", "i'll", "i've",
    "remember", "save", "set", "reminder", "skip",
}

_NON_PERSON_STOPWORDS = {
    "me", "myself", "us", "everyone", "all", "nobody", "someone", "him", "her",
    "them", "you", "my", "our", "your", "his", "their", "its",
    "mujhe", "mujhko", "hum", "hume", "humko", "sab", "sabko", "sabhi", "koi", "kisi",
    "kisko", "kis", "un", "unko", "in", "inko", "us", "usko", "is", "isko", "khud", "aap", "tum",
    "mala", "tula", "tila", "tyala", "yala", "amhala", "tumhala", "tyanna", "yanna",
    "saglanna", "saglyanna", "sarvanna", "kunala", "konala", "apnala", "aapnala", "itaranna",
    "lokanna", "aaj", "kal", "parso", "parva", "udya", "today", "tomorrow", "yesterday",
    "subah", "shaam", "raat", "dopahar", "morning", "evening", "night", "afternoon",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "mon", "tue", "wed", "thu", "fri", "sat", "sun",
    "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec",
    "january", "february", "march", "april", "june", "july", "august", "september",
    "october", "november", "december",
    "this", "next", "last", "please", "pls", "just", "ko", "to", "a", "an", "the",
    "on", "at", "in", "of", "for", "about", "not", "no", "maybe", "later", "first",
    "back", "again", "soon", "early", "once", "twice", "tonight", "now", "then", "up",
    "over", "out", "off", "here", "there", "everybody", "anyone", "anybody", "family",
    "parents", "home", "office", "doctor", "hospital", "police", "ambulance", "help",
    "support", "service", "customer", "bank", "plumber", "electrician", "mechanic", "cab",
    "taxi", "delivery", "store", "shop", "clinic", "pharmacy", "school", "college",
    "medicine", "dawai", "bill", "walk", "call", "yoga", "water", "chai", "tea",
    "coffee", "milk", "food", "office", "home", "ghar", "school", "college", "market",
    "station", "train", "bus", "flight", "doctor", "mandir", "temple", "hospital",
    "baad", "der", "thodi", "ek", "do", "teen", "that", "something", "nothing",
    "thing", "stuff", "kaam", "work", "time", "it", "din", "raat", "baje", "month", "week",
    "मुझे", "तुझे", "उनको", "इनको", "उसको", "इसको", "हमको", "हम", "आप", "तुम", "मैं",
    "सबको", "सभी", "किसी", "किसको", "खुद", "लोगों", "बच्चों", "दोस्तों",
    "मला", "तुला", "तिला", "त्याला", "याला", "आम्हाला", "तुम्हाला", "त्यांना", "यांना",
    "सगळ्यांना", "सर्वांना", "कुणाला", "कोणाला", "आपणाला", "इतरांना", "लोकांना",
    "बज", "बजे", "कल", "आज", "परसों", "परवा", "उद्या", "नंतर", "काम", "ते", "वो", "वह",
    "सुबह", "शाम", "रात", "दोपहर", "सकाळ", "संध्याकाळ", "रात्री", "दुपार", "वेळ", "वेळेला",
    "सोमवार", "मंगलवार", "मंगळवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार",
    "डॉक्टर", "ऑफिस", "घर", "घराला", "गावाला", "शाळा", "शाळेला", "दुकान", "मंदिर",
    "स्टेशन", "ट्रेन", "बस", "बाजार", "बिल", "दवाई", "खाना", "चाय", "चहा", "पानी", "पाणी",
    "मन", "मनाला", "जीव", "जीवाला", "तबीयत", "मौसम", "बात", "चीज़", "चीज", "समय", "तारीख",
    "महीने", "हफ्ते", "सप्ताह", "साल", "पैसे", "संदेश", "मैसेज", "रिमाइंडर", "आठवण",
    "खबर", "जवाब", "फोन", "कॉल", "पुस्तक", "फिल्म", "गाना", "गाणे", "जन्मदिन", "मीटिंग",
    "औषध", "औषधा", "औषधाला", "दवाईला", "याद", "बोल", "सांग",
    "बोला", "खोला", "मिला", "निकला", "डाला", "पहला", "अगला", "पिछला", "अकेला",
    "फैसला", "मामला", "ताला", "हिला", "खिला", "पिला", "बुला", "सुला", "रुला",
    "वाला", "वाली", "वाले", "साला", "माला", "नाला", "काला", "थैला", "मेला", "खेला",
    "कितना", "उतना", "इतना", "जितना", "अपना", "सपना", "पुराना", "खाना",
    "अगले", "पिछले", "हर", "व्यक्ती", "व्यक्ति", "चला", "आला", "गेला", "केला", "दिला",
    "झाला", "वाटला", "दिसला", "राहिला", "लागला", "सुटला", "म्हटला", "बोलला", "भेटला",
    "घेतला", "निघाला", "पोहोचला", "संपला", "बदलला", "वाढला", "पडला", "खायला", "प्यायला",
    "जायला", "यायला", "फिरायला", "झोपायला", "बघायला", "बोलायला", "ऐकायला", "वाचायला",
    "घ्यायला", "द्यायला", "करायला", "लावायला", "सांगायला", "पाठवायला", "बसायला",
    "उठायला", "चालायला", "थांबायला", "मिळायला", "राहायला", "लिहायला", "दुखायला",
    "हसला", "रडला", "दिवसाला", "रात्रीला", "महिला", "मुला", "भाऊ",
    "मना", "पायाला", "हाताला", "डोक्याला", "डोळ्याला", "घशाला", "पोटाला", "कानाला",
}

_CONFIRMATION_RE = re.compile(
    r"(?:"
    r"सेट कर दिया|सेट कर दूँगा|सेट कर दी|बना दिया|लगा दिया|जोड़ दिया|"
    r"भेज दिया|भेज दूँगा|संदेश भेज|रिमाइंडर सेट|सेव कर दिया|सेव हो गया|"
    r"आठवण लावून देतो|आठवण लावली|लावून दिली|पाठवून देतो|पाठवला आहे|सेट केला आहे|जतन केला|"
    r"\bset kar diya\b|\bset kar dunga\b|\bbhej diya\b|\bbhej dunga\b|"
    r"\breminder (?:is )?set\b|\bi(?:'ve| have) set\b|\bmessage (?:has been )?sent\b|"
    r"\bsaved your\b|\bi(?:'ve| have) saved\b|\bcreated a reminder\b|\bcreated the reminder\b"
    r")",
    re.IGNORECASE,
)

_NEGATION_RE = re.compile(
    r"(?:"
    r"\bdon'?t\s+(?:remind|set|send|message|tell|save|add|call|create)\b|"
    r"\bdo\s+not\s+(?:remind|set|send|message|tell|save|add|call|create)\b|"
    r"\bdont\s+(?:remind|set|send|message|tell|save|add|call|create)\b|"
    r"\bnevermind\b|\bnever\s+mind\b|\bcancel\b|\bno\s+reminder\b|\bno\s+message\b|"
    r"\bforget\s+(?:it|that|the\s+reminder)\b|\bstop\s+reminding\b|\bskip\s+(?:it|that|the\s+reminder)\b|"
    r"\bmat\s+(?:yaad\s+dilana|bhejo|bhejna|lagao|lagana|karna|karo|set\s+karo|batao)\b|"
    r"\byaad\s+mat\s+dilana\b|\bsend\s+mat\s+karo\b|\breminder\s+mat\b|"
    r"\bnako\b|\bnakko\b|\bkaru\s+nako\b|\blaavu\s+nako\b|\bpathvu\s+nako\b|\bsangu\s+nako\b|"
    r"मत याद दिलाना|याद मत दिलाना|मत भेजो|मत भेजना|मत लगाओ|मत लगाना|मत करो|मत करना|"
    r"नहीं याद|याद नहीं|रद्द कर|रद्द करा|कैंसल|कॅन्सल|नहीं चाहिए|नहीं लगाना|नहीं भेजना|"
    r"रहने दो|राहू दे|छोड़ दो|"
    r"करू नको|करू नका|करू नकोस|नको करू|नको लावू|नको पाठवू|नको सांगू|"
    r"आठवण नको|नको आठवण|नाही आठवण|आठवण नाही|आठवण करू नको|आठवण लावू नको|"
    r"लावू नको|लावू नका|पाठवू नको|पाठवू नका|सांगू नको|सांगू नका|"
    r"लावायची नाही|लावायचं नाही|पाठवायचा नाही|पाठवायचं नाही|"
    r"रिमाइंडर नको|संदेश नको|मेसेज नको|नाही पाहिजे"
    r")",
    re.IGNORECASE,
)

_VAGUE_PATTERNS = (
    r"वो काम बाद में",
    r"वह काम बाद में",
    r"वो बाद में",
    r"वह बाद में",
    r"वो चीज़ बाद में",
    r"वो चीज बाद में",
    r"कुछ याद दिलाना",
    r"बाद में याद दिलाना",
    r"थोड़ी देर बाद",
    r"ते काम नंतर",
    r"नंतर आठवण",
    r"नंतर सांग",
    r"नंतर करू",
    r"थोड्या वेळाने",
    r"काहीतरी आठवण",
    r"काहीतरी सांग",
    r"\bwoh?\s+kaam\s+baad\s+mein\b",
    r"\bbaad\s+mein\s+yaad\s+dilana\b",
    r"\bthodi\s+der\s+baad\b",
    r"\bkuch\s+yaad\s+dilana\b",
    r"\bte\s+kaam\s+nantar\b",
    r"\bnantar\s+aathvan\b",
    r"\bthat\s+(?:thing|stuff|work|task)\s+later\b",
    r"\bdo\s+that\s+later\b",
    r"\bremind\s+me\s+(?:about\s+that\s+)?later\b",
    r"\bremind\s+me\s+something\b",
    r"\bmaybe\s+later\b",
    r"\bsomething\s+later\b",
    r"\breminder\s+lagana\s+hai\b",
    r"\bset\s+a\s+reminder\b",
    r"^\s*kal\s+yaad\s+dilana\s*$",
    r"^\s*कल\s+याद\s+दिलाना\s*$",
    r"^\s*उद्या\s+आठवण\s+कर\s*$",
)

_VAGUE_RE = re.compile("|".join(_VAGUE_PATTERNS), re.IGNORECASE)
_HAS_CLOCK_TIME_RE = re.compile(
    r"\b\d{1,2}(?::\d{2})?\s*(?:am|pm|baje)\b|बजे|वाजता|सकाळी|संध्याकाळी|सुबह|शाम|रात|रात्री",
    re.IGNORECASE,
)
_HAS_CONCRETE_TASK_RE = re.compile(
    r"\b(?:medicine|dawai|pill|tablet|bill|doctor|walk|yoga|tea|coffee|milk|sabji|vegetables|water|temple|meeting|rent|call|exam|birthday|glasses)\b|"
    r"दवाई|दवा|औषध|बिल|डॉक्टर|सैर|फिरायला|योगा|चाय|चहा|दूध|सब्जी|भाजी|पानी|पाणी|मंदिर|चश्मा|चष्मा|भाड़|भाडे|वाढदिवस|जन्मदिन",
    re.IGNORECASE,
)

_CLARIFY_TEXT = {
    "mr": "थोडं स्पष्ट सांगाल का? कोणतं काम आणि कधी आठवण करायची आहे?",
    "hi": "थोड़ा स्पष्ट बताइए, कौन सा काम और कब याद दिलाना है?",
    "en": "Could you clarify what task and what date/time you'd like?",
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

_ECHO_FALLBACKS = {
    "mr": "छान सांगितलंत! घरी कोणाशी तरी आज गप्पा मारल्या का? हवं तर रिमाइंडर किंवा संदेश लावू शकतो.",
    "hi": "अच्छा लगा सुनकर! क्या आज घर पर किसी से बात हुई? चाहें तो मैं रिमाइंडर या संदेश सेव कर सकता हूँ।",
    "en": "Thanks for sharing! Have you caught up with someone at home today? I can also save a reminder or message for you.",
}


def _has_devanagari(text: str) -> bool:
    return bool(re.search(r"[\u0900-\u097F]", text or ""))


def resolve_reply_lang(text: str, requested_language: str) -> str:
    """Return canonical language key ('en', 'mr', 'hi') from the INPUT TEXT first.

    Only falls back to requested_language when the text itself is ambiguous.
    """
    raw = (text or "").strip()
    req = (requested_language or "").strip().lower()
    req_key = "mr" if req.startswith("mr") else ("en" if req.startswith("en") else "hi")

    if not raw or not re.search(r"[A-Za-z\u0900-\u097F]", raw):
        return req_key

    if _has_devanagari(raw):
        mr_score = sum(1 for m in _MR_DEV_MARKERS if m in raw)
        hi_score = sum(1 for m in _HI_DEV_MARKERS if m in raw)
        if mr_score > hi_score:
            return "mr"
        if hi_score > mr_score:
            return "hi"
        return req_key if req_key in ("mr", "hi") else "hi"

    # Pure Latin text: distinguish English vs Hinglish vs Roman Marathi
    words = re.findall(r"[a-zA-Z']+", raw.lower())
    mr_roman = sum(1 for w in words if w in _MR_ROMAN_MARKERS)
    hi_roman = sum(1 for w in words if w in _HINGLISH_MARKERS)
    en_score = sum(1 for w in words if w in _ENGLISH_MARKERS)

    if mr_roman >= 1 and mr_roman >= en_score:
        return "mr"
    if en_score > hi_roman:
        return "en"
    if hi_roman > en_score:
        return "hi"
    return req_key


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
    """Deterministically resolve an explicit, relative, or weekday date from text in IST."""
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
                days_to_next_monday = 7 - today.weekday()
                return today + timedelta(days=days_to_next_monday + target_wd)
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


def match_member_by_alias(members: list, candidate: str | None):
    """Dynamically match a DB family member without alias hijacking or stale seed names.

    Order:
    1. Exact case-insensitive DB name match (prevents 'Baba' from being hijacked to 'Papa').
    2. Postposition-stripped exact DB name match.
    3. Phonetic cross-script match (e.g. 'स्नेहा' -> 'Sneha', 'आजोबा' -> 'Ajoba', 'काका' -> 'Kaka').
    4. Seed-name aliases ONLY when that exact member name still exists in DB.
    5. Dynamic DB relation match (e.g. 'काका'/'मावशी'/'आतोबा' ONLY if a DB member has that relation).
    """
    if not candidate or not members:
        return None
    needle = candidate.strip().lower()
    if not needle:
        return None
    stripped = _strip_postposition(needle)

    # 1. Exact DB name match (highest priority — protects real 'Baba' from aliasing to 'Papa')
    for m in members:
        if m.name.strip().lower() == needle:
            return m

    # 2. Stripped DB name match
    if stripped:
        for m in members:
            if m.name.strip().lower() == stripped:
                return m

    # 3. Phonetic cross-script match for any dynamic DB member name
    cand_key = _phonetic_key(needle)
    if len(cand_key) >= 2:
        phonetic_hits = [m for m in members if _phonetic_key(m.name) == cand_key]
        if len(phonetic_hits) == 1:
            return phonetic_hits[0]

    # 4. Seed aliases ONLY if that member's actual name matches the seed key
    for m in members:
        m_low = m.name.strip().lower()
        if m_low in NAME_ALIASES:
            aliases = tuple(a.lower() for a in NAME_ALIASES[m_low])
            if needle in aliases or (stripped and stripped in aliases):
                return m

    # 5. Dynamic relation matching from DB relation column
    cand_group = _relation_group_for(needle) or _relation_group_for(stripped)
    if cand_group is not None:
        rel_hits = [
            m
            for m in members
            if not _is_self_like(m)
            and _relation_group_for(getattr(m, "relation", "") or "") == cand_group
        ]
        if len(rel_hits) == 1:
            return rel_hits[0]

    return None


def match_member_in_text(text: str, members: list):
    """Find a mentioned family member directly inside the user utterance."""
    if not text or not members:
        return None
    lower = text.lower()
    # 1. Exact DB member names first (so literal 'Baba' always beats alias to 'Papa')
    for m in members:
        m_name = m.name.strip()
        if not m_name:
            continue
        if re.search(rf"\b{re.escape(m_name.lower())}\b", lower):
            return m
    # 2. Devanagari tokens matching exact/phonetic DB member names
    dev_tokens = re.findall(r"[\u0900-\u097F]{2,20}", text)
    for tok in dev_tokens:
        stripped = _strip_postposition(tok)
        if not stripped or stripped.lower() in _NON_PERSON_STOPWORDS:
            continue
        key = _phonetic_key(stripped)
        if len(key) >= 2:
            hits = [m for m in members if _phonetic_key(m.name) == key]
            if len(hits) == 1:
                return hits[0]
    # 3. Seed aliases ONLY for members whose actual name still exists in DB
    for m in members:
        m_low = m.name.strip().lower()
        if m_low in NAME_ALIASES:
            for alias in NAME_ALIASES[m_low]:
                if _has_word(text, alias):
                    return m
    # 4. Dynamic DB relation words (काका, मावशी, आतोबा, आजोबा, etc.)
    all_tokens = re.findall(r"[A-Za-z]+|[\u0900-\u097F]+", text)
    for tok in all_tokens:
        grp = _relation_group_for(tok)
        if grp is not None:
            hits = [
                m
                for m in members
                if not _is_self_like(m)
                and _relation_group_for(getattr(m, "relation", "") or "") == grp
            ]
            if len(hits) == 1:
                return hits[0]
    return None


def is_negated(text: str) -> bool:
    return bool(_NEGATION_RE.search(text or ""))


def is_vague_request(text: str) -> bool:
    t = (text or "").strip()
    if not t or not re.search(r"[A-Za-z\u0900-\u097F]", t):
        return True
    if not _VAGUE_RE.search(t):
        return False
    # If the user gave BOTH a concrete clock time and a concrete task, do not block as vague.
    if _HAS_CLOCK_TIME_RE.search(t) and _HAS_CONCRETE_TASK_RE.search(t):
        return False
    return True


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


def detect_unknown_person(text: str, members_or_names: list) -> str | None:
    """Return an explicitly-named person who does NOT match any live DB member/relation."""
    # Support both live member objects (preferred, dynamic relation matching)
    # and plain string lists (backwards-compatible for older unit tests).
    members: list = []
    names: list[str] = []
    for item in members_or_names or []:
        if isinstance(item, str):
            names.append(item)
        else:
            members.append(item)
            names.append(item.name)

    known_exact = {n.strip().lower() for n in names if n.strip()}
    known_seed_aliases: set[str] = {"jivhesh", "you", "self"}
    for n in known_exact:
        if n in NAME_ALIASES:
            known_seed_aliases.update(a.lower() for a in NAME_ALIASES[n])
    known_phonetic = {_phonetic_key(n) for n in names if len(_phonetic_key(n)) >= 2}
    active_rel_groups = [
        _relation_group_for(getattr(m, "relation", "") or "")
        for m in members
        if not _is_self_like(m)
    ]
    active_rel_groups = [g for g in active_rel_groups if g is not None]

    def _is_known_token(raw_tok: str) -> bool:
        low = raw_tok.strip().lower()
        stripped = _strip_postposition(low)
        if not low or low in _NON_PERSON_STOPWORDS or stripped in _NON_PERSON_STOPWORDS:
            return True
        # Common Marathi infinitive verbs ending in ायला/यला (e.g. फिरायला, खायला, करायला)
        if stripped.endswith("ायला") or low.endswith("ायला") or low.endswith("यला"):
            return True
        if low in known_exact or stripped in known_exact:
            return True
        if low in known_seed_aliases or stripped in known_seed_aliases:
            return True
        pk = _phonetic_key(stripped or low)
        if len(pk) >= 2 and pk in known_phonetic:
            return True
        grp = _relation_group_for(stripped or low)
        if grp is not None and grp in active_rel_groups:
            return True
        return False

    candidates: list[str] = []
    # Highest-priority explicit recipient patterns across EN / HI / Hinglish / MR
    patterns = [
        # English: "tell Rajesh ...", "remind Rajesh ...", "call Zorvax ...", "message Rajesh ...", "send to Rajesh ..."
        r"(?i:\b(?:tell|remind|message|text|call|email|send\s+to|write\s+to)\b)\s+([A-Za-z]{2,24})\b",
        # Hinglish: "Rohan ko kal...", "Rajesh ko bolo..."
        r"\b([A-Za-z]{2,24})\s+ko\b",
        # Hindi Devanagari (or mixed Latin): "रोहनझक्स को कल...", "राजेश को बोलो..."
        r"([\u0900-\u097F]{2,24}|[A-Za-z]{2,24})\s+को(?=\s|$|[.,!?।])",
        # Marathi honorific: "रोहनझक्स यांना उद्या..."
        r"([\u0900-\u097F]{2,24}|[A-Za-z]{2,24})\s+यांना(?=\s|$|[.,!?।])",
        # Marathi dative with verb/next-word boundary: "अज्ञातझक्स व्यक्तीला उद्या...", "बाबांना सांग..."
        # Bare "ना" only before Marathi action verbs so Hindi infinitives (लेना, देना, करना, दिलाना) never trigger.
        r"([\u0900-\u097F]{2,24}?)(?:ंना|ला)(?=\s|$|[.,!?।])",
        r"([\u0900-\u097F]{2,24}?)(?<!ं)ना(?=\s+(?:सांग|आठवण|मेसेज|संदेश|पाठव|कॉल))",
    ]

    for pat in patterns:
        for m in re.finditer(pat, text or ""):
            full = m.group(0).strip().lower()
            if full in _NON_PERSON_STOPWORDS:
                continue
            name = m.group(1).strip()
            # Filter out generic noun "व्यक्ती" after an adjective like "अज्ञातझक्स व्यक्तीला"
            if name in ("व्यक्ती", "व्यक्ति"):
                before = (text or "")[: m.start()].strip().split()
                if before and re.search(r"[\u0900-\u097F]{2,}", before[-1]):
                    name = f"{before[-1]} {name}"
                else:
                    continue
            if _is_known_token(name):
                continue
            candidates.append(name)

    return candidates[0] if candidates else None


def looks_like_confirmation(reply_text: str) -> bool:
    return bool(_CONFIRMATION_RE.search(reply_text or ""))


def strip_echo_prefix(reply_text: str, user_text: str) -> str:
    """Strip an echoed leading copy of the user's input from warm general replies."""
    reply = (reply_text or "").strip()
    user = (user_text or "").strip()
    if not reply or not user:
        return reply
    norm_u = re.sub(r"[।.,!?！？\"'“”‘’]+$", "", user).strip()
    if not norm_u:
        return reply
    if reply.lower().startswith(norm_u.lower()):
        remainder = reply[len(norm_u):].lstrip(" ।.,!?-:—\n\t")
        return remainder
    return reply


def format_ist_datetime(due_ist: datetime, lang_key: str) -> str:
    dt = due_ist.astimezone(IST)
    wd = _WEEKDAY_LABEL[lang_key][dt.weekday()]
    mon = _MONTH_LABEL[lang_key][dt.month]
    hour12 = dt.hour % 12 or 12
    minute = f"{dt.minute:02d}"
    if lang_key == "en":
        ampm = "AM" if dt.hour < 12 else "PM"
        return f"{wd}, {dt.day} {mon}, {hour12}:{minute} {ampm} IST"
    if lang_key == "mr":
        period = "सकाळी" if dt.hour < 12 else ("दुपारी" if dt.hour < 16 else ("संध्याकाळी" if dt.hour < 20 else "रात्री"))
        return f"{wd}, {dt.day} {mon}, {period} {hour12}:{minute} वाजता"
    period = "सुबह" if dt.hour < 12 else ("दोपहर" if dt.hour < 16 else ("शाम" if dt.hour < 20 else "रात"))
    return f"{wd}, {dt.day} {mon}, {period} {hour12}:{minute} बजे"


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


def get_echo_fallback(lang_key: str) -> str:
    return _ECHO_FALLBACKS.get(lang_key, _ECHO_FALLBACKS["hi"])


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


def get_confirm_reminder_reply(
    lang_key: str,
    task: str,
    person_name: str | None,
    due_ist: datetime,
) -> str:
    when_str = format_ist_datetime(due_ist, lang_key)
    clean_task = task.strip()
    if lang_key == "en":
        who = f" for {person_name}" if person_name else ""
        return f"Got it, reminder set for {clean_task}{who} on {when_str}."
    if lang_key == "mr":
        who = f"{person_name} साठी " if person_name else ""
        clean_task = re.sub(r"\s*(?:ची\s+)?आठवण(?:\s+कर)?$", "", clean_task).strip() or clean_task
        return f"ठीक आहे, {who}{clean_task} ची आठवण {when_str} साठी लावली आहे."
    who = f"{person_name} के लिए " if person_name else ""
    clean_task = re.sub(r"\s*(?:की|का)?\s*याद(?:\s+दिलाना)?$", "", clean_task).strip() or clean_task
    return f"ठीक है, {who}{clean_task} का रिमाइंडर {when_str} के लिए सेट कर दिया है।"


def get_confirm_message_saved_reply(lang_key: str, person_name: str, message_text: str) -> str:
    snippet = message_text.strip()
    if len(snippet) > 80:
        snippet = snippet[:77].rstrip() + "…"
    if lang_key == "mr":
        return f'ठीक आहे, {person_name} साठी "{snippet}" हा संदेश जतन केला आहे (केवळ अ‍ॅपमध्ये पूर्वावलोकन).'
    if lang_key == "en":
        return f'Got it, saved your message for {person_name}: "{snippet}" (preview only in this app).'
    return f'ठीक है, {person_name} के लिए "{snippet}" संदेश सेव कर दिया है (केवल ऐप में पूर्वावलोकन)।'


def needs_language_fix(reply_text: str, lang_key: str) -> bool:
    """Detect obvious script mismatch (e.g. Devanagari returned for English input)."""
    if not reply_text:
        return True
    if lang_key == "en" and _has_devanagari(reply_text):
        return True
    if lang_key in ("hi", "mr") and not _has_devanagari(reply_text):
        return True
    return False
