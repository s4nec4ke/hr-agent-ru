"""
Cheap pre-filter for raw Telegram messages.
Drops obvious non-vacancies before they reach the LLM analyzer.
"""

from __future__ import annotations

import hashlib
import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.prefilter_roles import STOP_ROLE_PATTERNS

# Filter 1: tags at the very start → message is a CV from a job seeker, not a vacancy.
STOP_TAGS_RE = re.compile(
    r"^\s*#(резюме|resume|ищуработу|cv|lookingforjob|ищу_работу)\b",
    re.IGNORECASE,
)

# Filter 2: roles in the first HEAD_LEN chars that are clearly outside the candidate's
# target. Список ролей — в config/prefilter_roles.py (шаблонный, правится под профиль).
# Пустой список → фильтр по роли отключён (STOP_ROLE_RE = None).
HEAD_LEN = 200
STOP_ROLE_RE = (
    re.compile("|".join(STOP_ROLE_PATTERNS), re.IGNORECASE)
    if STOP_ROLE_PATTERNS
    else None
)

# Filter 3: ad markers — Russian law mandates `erid=` on ad posts; channels also tag #реклама.
AD_RE = re.compile(
    r"(\berid\s*=|#реклама\b|#ad\b|#promo\b|#sponsored\b)",
    re.IGNORECASE,
)

# Filter 3b: промо-маркеры в первых AD_HEAD_LEN символах (промокод / скидка / купон).
# Узкий head (80 символов), потому что в промо-постах эти слова стоят в самом начале,
# а в нормальной вакансии могут встретиться в описании задач (e-com / marketing PM).
AD_HEAD_RE = re.compile(
    r"\b(промокод[ауы]?|скидк[ауи]|купон[ауы]?)\b",
    re.IGNORECASE,
)
AD_HEAD_LEN = 80

# Filter 4: digests / channel roundups — single posts with many vacancy links instead of one role.
DIGEST_RE = re.compile(
    r"^.{0,30}"
    r"(дайджест|подборка|актуальных вакансий|свежие вакансии|сотни вакансий|папка каналов|"
    r"все для роста|от редакции|образовательные возможности|"
    r"weekly\s+digest|jobs\s+digest)",
    re.IGNORECASE | re.DOTALL,
)

# Filter 6: deduplication by hash of the first DEDUP_LEN chars (normalized).
DEDUP_LEN = 300
_NON_WORD_RE = re.compile(r"[^\w\s]", re.UNICODE)
_WS_RE = re.compile(r"\s+")
# Strips a leading post number some channels prepend (e.g. "2291 #Вакансия...").
_LEADING_NUM_RE = re.compile(r"^\s*\d+\s+")


def _normalize_for_hash(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    text = _LEADING_NUM_RE.sub("", text)
    text = _NON_WORD_RE.sub(" ", text)
    text = _WS_RE.sub(" ", text).strip()
    return text[:DEDUP_LEN]


def body_hash(text: str) -> str:
    return hashlib.md5(_normalize_for_hash(text).encode("utf-8")).hexdigest()


def reject_reason(text: str, seen_hashes: set) -> str | None:
    """
    Returns a short reason string if the message should be skipped,
    or None if it passes. On pass, adds the body hash to seen_hashes.
    """
    if STOP_TAGS_RE.search(text):
        return "stop-tag"

    if AD_RE.search(text):
        return "ad"

    if AD_HEAD_RE.search(text[:AD_HEAD_LEN]):
        return "ad"

    head = text[:HEAD_LEN]
    if DIGEST_RE.match(head):
        return "digest"

    if STOP_ROLE_RE:
        m = STOP_ROLE_RE.search(head)
        if m:
            return f"stop-role:{m.group(0).strip()}"

    h = body_hash(text)
    if h in seen_hashes:
        return "duplicate"
    seen_hashes.add(h)

    return None
