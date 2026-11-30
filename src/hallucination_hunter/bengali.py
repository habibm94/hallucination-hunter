"""Deterministic Bengali (বাংলা) language checks.

No LLM calls: every check here is rule-based, fast, free, and repeatable,
so it can run on every audit and in CI.

Checks
------
* **Script / language** - share of Bengali vs Latin letters.
* **Code-switching** - English words inside an answer that should be
  Bengali only. Short all-caps acronyms (AI, PDF, BRTA) are listed
  separately and not counted as violations.
* **Register drift** - Sadhu Bhasha (সাধু ভাষা) and Cholito Bhasha
  (চলিত ভাষা) forms mixed in one answer. Standard writing uses one register.
* **Numerals** - Bengali digits (০-৯) and ASCII digits (0-9) mixed in one answer.

The marker lists target high-precision forms (pronouns and verb
inflections that only occur in one register). They will miss some
cases; they should rarely fire on correct text.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any

BN_LETTER = re.compile(r"[অ-হৎড়-য়ৠৡৰৱ]")
LATIN_LETTER = re.compile(r"[A-Za-z]")
BN_DIGIT = re.compile(r"[০-৯]")
ASCII_DIGIT = re.compile(r"[0-9]")
LATIN_WORD = re.compile(r"[A-Za-z][A-Za-z'\-]*")
BN_WORD = re.compile(r"[ঀ-৿]+")

_DIGIT_MAP = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

# --- Register markers (high-precision forms only) ------------------------
_SADHU_WORDS = {
    "তাহা",
    "তাহার",
    "তাহাকে",
    "তাহাদের",
    "তাহারা",
    "যাহা",
    "যাহার",
    "যাহাকে",
    "যাহারা",
    "ইহা",
    "ইহার",
    "ইহাকে",
    "ইহারা",
    "উহা",
    "উহার",
    "কাহার",
    "কাহাকে",
    "কেহ",
    "হইয়া",
    "হইতে",
    "হইবে",
    "হইল",
    "হইলে",
    "হইয়াছে",
    "হইয়াছিল",
    "হইতেছে",
    "লইয়া",
    "সহিত",
    "নিকট",
    "করিয়া",
    "করিতে",
    "করিবে",
    "করিল",
    "করিলে",
    "দিয়া",
    "যাইয়া",
    "আসিয়া",
    "বলিয়া",
    "দেখিয়া",
    "থাকিয়া",
    "ফিরিয়া",
    "গিয়া",
    "খাইয়া",
    "পাইয়া",
    "চাহিয়া",
    "রাখিয়া",
    "লিখিয়া",
    "পড়িয়া",
    "শুনিয়া",
    "ধরিয়া",
    "ছাড়িয়া",
    "উঠিয়া",
    "বসিয়া",
}
_SADHU_SUFFIX = re.compile(r"(?:িয়াছ|িতেছ|ইয়াছ|ইতেছ)[ঀ-৿]*$")

_CHOLITO_WORDS = {
    "তার",
    "তাকে",
    "তাদের",
    "তারা",
    "যার",
    "যাকে",
    "যারা",
    "এটা",
    "ওটা",
    "এটি",
    "ওটি",
    "হয়ে",
    "হতে",
    "হবে",
    "হলো",
    "হল",
    "হলে",
    "হয়েছে",
    "হয়েছিল",
    "হচ্ছে",
    "নিয়ে",
    "সাথে",
    "কাছে",
    "করতে",
    "করবে",
    "করল",
    "করলো",
    "করলে",
    "দিয়ে",
    "গিয়ে",
    "এসে",
    "থেকে",
    # Not listed: present-tense forms such as করে / বলে / দেখে, which are
    # identical in both registers and would cause false drift flags.
}
_CHOLITO_SUFFIX = re.compile(r"(?:েছে|েছিল|েছিলেন|েছেন|চ্ছে|চ্ছিল|চ্ছেন)$")


class Language(str, Enum):
    BENGALI = "bn"
    ENGLISH = "en"
    MIXED = "mixed"
    UNKNOWN = "unknown"


class Register(str, Enum):
    SADHU = "sadhu"
    CHOLITO = "cholito"
    MIXED = "mixed"
    NONE = "none"


@dataclass
class BengaliReport:
    language: Language
    bengali_ratio: float  # Bengali letters / (Bengali + Latin)
    expected: Language | None = None
    english_words: list[str] = field(default_factory=list)
    acronyms: list[str] = field(default_factory=list)
    register: Register = Register.NONE
    sadhu_markers: list[str] = field(default_factory=list)
    cholito_markers: list[str] = field(default_factory=list)
    bengali_digits: int = 0
    ascii_digits: int = 0
    flags: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.flags

    @property
    def relevant(self) -> bool:
        """True when Bengali is involved, so the report is worth showing."""
        return self.bengali_ratio > 0 or self.expected is Language.BENGALI

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["language"] = self.language.value
        d["expected"] = self.expected.value if self.expected else None
        d["register"] = self.register.value
        d["passed"] = self.passed
        return d


def normalize_digits(text: str) -> str:
    """Convert Bengali digits to ASCII (১৮৮৯ -> 1889)."""
    return text.translate(_DIGIT_MAP)


def detect_language(text: str) -> tuple[Language, float]:
    """Return (language, bengali_ratio) from letter counts."""
    bn = len(BN_LETTER.findall(text or ""))
    la = len(LATIN_LETTER.findall(text or ""))
    total = bn + la
    if total == 0:
        return Language.UNKNOWN, 0.0
    ratio = bn / total
    if ratio >= 0.85:
        return Language.BENGALI, ratio
    if ratio <= 0.15:
        return Language.ENGLISH, ratio
    return Language.MIXED, ratio


def _is_acronym(word: str) -> bool:
    return word.isupper() and 2 <= len(word) <= 6


def _register(text: str) -> tuple[Register, list[str], list[str]]:
    sadhu: list[str] = []
    cholito: list[str] = []
    for w in BN_WORD.findall(text):
        if w in _SADHU_WORDS or _SADHU_SUFFIX.search(w):
            sadhu.append(w)
        elif w in _CHOLITO_WORDS or _CHOLITO_SUFFIX.search(w):
            cholito.append(w)
    if sadhu and cholito:
        reg = Register.MIXED
    elif sadhu:
        reg = Register.SADHU
    elif cholito:
        reg = Register.CHOLITO
    else:
        reg = Register.NONE
    return reg, _uniq(sadhu), _uniq(cholito)


def _uniq(items: list[str], limit: int = 6) -> list[str]:
    seen: list[str] = []
    for i in items:
        if i not in seen:
            seen.append(i)
        if len(seen) >= limit:
            break
    return seen


def _parse_expected(expected: str | Language | None) -> Language | None:
    if expected is None or isinstance(expected, Language):
        return expected
    v = str(expected).strip().lower()
    return {
        "bn": Language.BENGALI,
        "bengali": Language.BENGALI,
        "bangla": Language.BENGALI,
        "en": Language.ENGLISH,
        "english": Language.ENGLISH,
    }.get(v)  # "auto" / unknown -> None


def check_text(text: str, expected: str | Language | None = None) -> BengaliReport:
    """Run all Bengali checks on ``text``.

    Args:
        text: Usually the LLM answer.
        expected: ``"bn"``, ``"en"`` or ``None``/``"auto"``. When set,
            a language mismatch and code-switching are flagged.
    """
    text = text or ""
    exp = _parse_expected(expected)
    lang, ratio = detect_language(text)

    words = LATIN_WORD.findall(text)
    acronyms = _uniq([w for w in words if _is_acronym(w)], 10)
    english = _uniq([w for w in words if not _is_acronym(w)], 10)
    reg, sadhu, cholito = _register(text)
    bn_d = len(BN_DIGIT.findall(text))
    as_d = len(ASCII_DIGIT.findall(text))

    rep = BengaliReport(
        language=lang,
        bengali_ratio=round(ratio, 3),
        expected=exp,
        english_words=english,
        acronyms=acronyms,
        register=reg,
        sadhu_markers=sadhu,
        cholito_markers=cholito,
        bengali_digits=bn_d,
        ascii_digits=as_d,
    )

    if exp is Language.BENGALI:
        if lang is Language.ENGLISH:
            rep.flags.append("Expected Bengali, but the answer is in English.")
        elif english:
            rep.flags.append(
                f"Code-switching: {len(english)} English word(s) in a Bengali-only answer "
                f"({', '.join(english[:5])})."
            )
    elif exp is Language.ENGLISH and lang in (Language.BENGALI, Language.MIXED):
        rep.flags.append("Expected English, but the answer contains Bengali.")

    if reg is Register.MIXED:
        rep.flags.append(
            "Register drift: Sadhu forms "
            f"({', '.join(sadhu[:3])}) mixed with Cholito forms ({', '.join(cholito[:3])})."
        )
    if bn_d and as_d:
        rep.flags.append("Mixed numerals: Bengali (০-৯) and English (0-9) digits in one answer.")
    return rep


def check_answer(
    answer: str,
    expected: str | Language | None = None,
    source: str | None = None,
) -> BengaliReport:
    """Check an answer. With ``expected='auto'``, infer it from the source."""
    exp = _parse_expected(expected)
    if exp is None and source:
        src_lang, _ = detect_language(source)
        if src_lang in (Language.BENGALI, Language.ENGLISH):
            # Auto mode only enforces Bengali: an English answer to a Bengali
            # source is a legitimate cross-lingual case, so it is not flagged.
            exp = (
                Language.BENGALI
                if src_lang is Language.BENGALI
                and detect_language(answer)[0] is not Language.ENGLISH
                else None
            )
    return check_text(answer, exp)
