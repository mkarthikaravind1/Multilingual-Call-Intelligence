"""Romanised South Indian Language Detector.

Detects whether Latin-script tokens / phrases represent English (en),
Romanised Tamil (ta), Romanised Telugu (te), Romanised Kannada (kn),
or Romanised Malayalam (ml).

Words that occur in several of the Indic word lists carry no discriminative
signal, so they are treated as ambiguous and given no vote instead of being
assigned to whichever language happens to be checked first.

License: Apache-2.0
"""

import re
from typing import Dict, List, Optional, Tuple

# High-frequency Romanised lexicons for automotive customer service calls
ROMANIZED_LEXICONS = {
    "ta": {
        # Greetings & conversational
        "vanakkam", "solunga", "sollunga", "aama", "aamam", "illai", "illa",
        "seri", "sari", "romba", "nalla", "enna", "edhu", "epdi", "eppo", "enga", "yaar",
        "ethuku", "edhukku", "ippo", "appo", "aprom", "adhu", "idhu", "oru", "dhaan", "thaan",
        # Automotive & service verbs/nouns in Tanglish
        "sariya", "aagala", "aagiduchu", "aachu", "irukku", "irukkum", "illama", "theriyala",
        "purila", "pannunga", "pannanum", "kudunga", "kuduthom", "vandhu", "vandha", "vandi",
        "paathen", "paatha", "paathu", "kekkudhu", "kekkala", "kaasu", "panam", "selavu",
        "kooda", "mattum", "mudiyum", "mudiyathu", "mudiyala", "kelvi", "solli", "kettan",
        "kettanga", "potrukanga", "maathunga", "maathanum", "maathi", "anupunga", "pesaren",
        "pesuringa", "ungaluku", "ungaloda", "engaluku", "enakku", "namma", "kitta",
    },
    "te": {
        # Greetings & conversational
        "namaskaram", "cheppandi", "enti", "ela", "eppudu", "ekkada", "enduku", "avunu", "kadu",
        "ledu", "undhi", "undi", "unnara", "chala", "babu", "gari", "andi", "adi", "idi",
        # Automotive & service in Tenglish
        "avvaledu", "ayipoyindi", "chesaru", "chestharu", "cheyandi", "ivvandi", "ippudu",
        "choosi", "pettandi", "vastundi", "raaledu", "baga", "bagundi", "kavala", "kavali",
        "thondaraga", "dabbu", "billu", "kottandi", "marchandi", "sahayam", "matladuthunnanu",
        "meeru", "naaku", "maaku", "manaki", "garu", "vachindi", "pani", "cheyatam",
    },
    "kn": {
        # Greetings & conversational
        "namaskara", "helidhe", "heli", "enu", "hege", "yaavaga", "elli", "yaake", "houdu",
        "alla", "illa", "ide", "agide", "aythu", "aayithu", "thumba", "tumba", "swalpa",
        # Automotive & service in Kanglish
        "agilla", "beku", "beda", "madilla", "madabeku", "madidhe", "nodona", "kodi",
        "thondre", "nimma", "namma", "illi", "baralla", "bandide", "banni", "kelasa",
        "koduva", "kottidhe", "maduthidhe", "matanaduthiddini", "gottilla", "bekagide",
    },
    "ml": {
        # Greetings & conversational
        "namaskaram", "parayu", "entha", "engane", "eppol", "evide", "enthukondu", "athe",
        "alla", "illa", "undu", "aanu", "valare", "kurachu", "pinne", "athaanu", "ithaanu",
        # Automotive & service in Manglish
        "cheyyanam", "cheythu", "cheyyilla", "kazhinju", "vannu", "varilla", "patti",
        "ariyo", "nokkam", "sahayikkamo", "tharam", "tharilla", "poyi", "kittilla", "kittumo",
        "pani", "nannayi", "ingane", "enikku", "njangalkku", "ningalude", "samsarikkunnu",
    },
}

# Common English words strongly indicating English context
ENGLISH_VOCAB = {
    "the", "be", "to", "of", "and", "a", "in", "that", "have", "i", "it", "for", "not", "on",
    "with", "he", "as", "you", "do", "at", "this", "but", "his", "by", "from", "they", "we",
    "say", "her", "she", "or", "an", "will", "my", "one", "all", "would", "there", "their",
    "what", "so", "up", "out", "if", "about", "who", "get", "which", "go", "me", "when", "make",
    "can", "like", "time", "no", "just", "him", "know", "take", "people", "into", "year", "your",
    "good", "some", "could", "them", "see", "other", "than", "then", "now", "look", "only", "come",
    "its", "over", "think", "also", "back", "after", "use", "two", "how", "our", "work", "first",
    "well", "way", "even", "new", "want", "because", "any", "these", "give", "day", "most", "us",
    # Automotive service specific English
    "car", "vehicle", "brake", "brakes", "engine", "oil", "service", "problem", "issue", "bill",
    "charge", "charges", "cost", "customer", "executive", "battery", "clutch", "gear", "filter",
    "noise", "sound", "light", "indicator", "bumper", "door", "wheel", "alignment", "ac",
    "cooling", "air", "conditioning", "mechanic", "advisor", "manager", "turnaround", "time",
    "delivery", "delay", "hygiene", "wash", "cleaning", "hospitality", "behaviour", "staff",
    "documentation", "estimate", "quotation", "warranty", "insurance", "claim", "appointment",
    "morning", "evening", "today", "tomorrow", "check", "checked", "replace", "replaced", "fixed",
    "hello", "hi", "sir", "madam", "please", "thanks", "thank", "okay", "ok", "yes", "sure",
}

# Characteristic n-grams for Romanised Indic languages vs English
INDIC_CHAR_NGRAMS = {
    "ta": ["aag", "gala", "achu", "rkku", "llai", "padi", "enga", "unga", "dhan", "than", "athu", "ithu", "kku", "nnu", "ttu"],
    "te": ["andi", "ppan", "valo", "endu", "ledh", "ledu", "undh", "undi", "adam", "tund", "thun"],
    "kn": ["gide", "agil", "beku", "didd", "dhe", "ndid", "tumb", "ttid"],
    "ml": ["yyan", "nnam", "zhin", "aanu", "kkam", "yumo", "kkun"],
}

# Suffix rules for South Indian languages
SUFFIX_RULES = {
    "ta": ("aagala", "udhu", "anga", "unga", "aachu", "kitta", "romba"),
    "te": ("thundi", "tundi", "aledu", "avvaledu", "andi", "gari"),
    "kn": ("beku", "agilla", "agide", "iddini"),
    "ml": ("anam", "unnu", "ichu", "undu"),
}

# Word -> languages that list it. Words listed by more than one language
# (e.g. "illa", "alla", "namma") cannot tell us which language is spoken.
LEXICON_INDEX: Dict[str, Tuple[str, ...]] = {}
for _lang, _words in ROMANIZED_LEXICONS.items():
    for _word in _words:
        _langs = LEXICON_INDEX.get(_word, ())
        if _lang not in _langs:
            LEXICON_INDEX[_word] = _langs + (_lang,)


def tokenize_latin(text: str) -> List[str]:
    """Extract lowercased Latin alphabetic tokens."""
    return [w.lower() for w in re.findall(r"[A-Za-z]+", text)]


def classify_latin_token(token: str) -> Optional[Tuple[str, float]]:
    """Classify a single Latin word into ta, te, kn, ml, or en.

    Returns (language_code, confidence_weight), or None when the word is
    ambiguous (it belongs to several Indic word lists and gives no signal).
    """
    token_lower = token.lower()

    # English words come first so words like "sir" and "madam" never count
    # towards an Indian language.
    if token_lower in ENGLISH_VOCAB:
        return "en", 1.0

    lexicon_langs = LEXICON_INDEX.get(token_lower)
    if lexicon_langs:
        if len(lexicon_langs) == 1:
            return lexicon_langs[0], 1.0
        return None

    # N-gram matching; only a unique winner is trusted
    ngram_scores: Dict[str, int] = {lang: 0 for lang in INDIC_CHAR_NGRAMS}
    for lang, ngrams in INDIC_CHAR_NGRAMS.items():
        for ng in ngrams:
            if ng in token_lower:
                ngram_scores[lang] += 1

    best_score = max(ngram_scores.values())
    if best_score >= 1:
        winners = [lang for lang, score in ngram_scores.items() if score == best_score]
        if len(winners) == 1:
            return winners[0], 0.7
        # A tie between languages is ambiguous; try the suffix rules instead.

    suffix_langs = [
        lang for lang, suffixes in SUFFIX_RULES.items()
        if any(token_lower.endswith(sfx) for sfx in suffixes)
    ]
    if len(suffix_langs) == 1:
        return suffix_langs[0], 0.8
    if len(suffix_langs) > 1:
        return None

    if best_score >= 1:
        # Indic-looking word that several languages could claim
        return None

    # Default fallback for unrecognised Latin word
    return "en", 0.5

