"""
RSS-based web vacancy collector.

Параллельный аналог `tg_collector/main.py` для не-Telegram источников. Для каждой
новой записи в RSS-фиде, которая прошла title-фильтр (PM/Analyst/BD/Growth и
т.п.), пишет .txt файл в том же формате, что Telegram-парсер, и добавляет
запись в дневной JSON-лог со статусом "pending". /hr-collect подхватывает их
вместе с Telegram-вакансиями и не различает источник.

State: data/rss_state.json — {source_name: {"seen_links": [...]}}
"""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import date, datetime, timezone, timedelta
from html import unescape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import feedparser

from config.settings import BASE_DIR, PROJECT_ROOT
from config.rss_sources import RSS_SOURCES
from config.prefilter_roles import POSITIVE_KW, NEGATIVE_KW

logging.basicConfig(format="%(asctime)s %(levelname)s: %(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)

VACANCIES_DIR = PROJECT_ROOT / "vacancies" / "parsing result"
STATE_FILE = BASE_DIR / "data" / "rss_state.json"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

# Title pre-filter: списки ролей — в config/prefilter_roles.py (шаблонный,
# правится под профиль). Регистронезависимо.


def load_json(path: Path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def save_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def title_passes_filter(title: str) -> bool:
    t = " " + title.lower() + " "
    if POSITIVE_KW and not any(p in t for p in POSITIVE_KW):
        return False
    if any(n in t for n in NEGATIVE_KW):
        return False
    return True


def html_to_text(html: str) -> str:
    """Грубое HTML→plaintext преобразование, достаточно для job-описаний."""
    s = html
    s = re.sub(r"<\s*br\s*/?\s*>", "\n", s, flags=re.I)
    s = re.sub(r"</\s*(p|div|h[1-6])\s*>", "\n\n", s, flags=re.I)
    s = re.sub(r"</\s*li\s*>", "\n", s, flags=re.I)
    s = re.sub(r"<\s*li\s*[^>]*>", "- ", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    s = unescape(s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    s = re.sub(r"[ \t]+\n", "\n", s)
    return s.strip()


def safe_msg_id(entry, fallback_url: str) -> str:
    """Файло-безопасный короткий ID для имени .txt файла."""
    raw = entry.get("id") or entry.get("guid") or fallback_url
    if "/" in raw:
        raw = raw.rstrip("/").rsplit("/", 1)[-1]
    raw = raw.split("?", 1)[0].split("#", 1)[0]
    raw = re.sub(r"[^A-Za-z0-9_\-]", "-", raw)
    return raw[:80] or "entry"


def extract_tags(entry) -> str:
    tags = []
    for t in entry.get("tags", []) or []:
        term = t.get("term") if isinstance(t, dict) else getattr(t, "term", None)
        if term:
            tags.append(str(term))
    return ", ".join(tags)


def collect_source(source: dict, today: str, log_file: Path,
                   state: dict) -> tuple[int, dict]:
    name = source["name"]
    url = source["url"]
    lookback_days = source.get("lookback_days", 30)

    src_state = state.setdefault(name, {"seen_links": []})
    seen = set(src_state.get("seen_links", []))
    is_first_run = len(seen) == 0
    cutoff = (
        datetime.now(timezone.utc) - timedelta(days=lookback_days)
        if is_first_run else None
    )

    log_entries = load_json(log_file, [])
    existing_urls = {e["url"] for e in log_entries}

    logger.info(f"{name}: fetching {url}")
    feed = feedparser.parse(url, agent=USER_AGENT)
    if feed.bozo and feed.bozo_exception:
        logger.warning(f"{name}: feed parse warning — {feed.bozo_exception}")
    if not feed.entries:
        logger.warning(f"{name}: no entries in feed")
        return 0, {"filter": 0, "seen": 0, "old": 0, "duplicate": 0, "no-link": 0}

    stats = {"filter": 0, "seen": 0, "old": 0, "duplicate": 0, "no-link": 0}
    accepted = 0

    for entry in feed.entries:
        link = (entry.get("link") or "").strip()
        if not link:
            stats["no-link"] += 1
            continue
        if link in seen:
            stats["seen"] += 1
            continue
        if cutoff is not None:
            pp = entry.get("published_parsed") or entry.get("updated_parsed")
            if pp:
                dt = datetime(*pp[:6], tzinfo=timezone.utc)
                if dt < cutoff:
                    stats["old"] += 1
                    seen.add(link)
                    continue

        title = (entry.get("title") or "").strip()
        if not title_passes_filter(title):
            stats["filter"] += 1
            seen.add(link)
            continue

        if link in existing_urls:
            stats["duplicate"] += 1
            seen.add(link)
            continue

        # Сборка блока .txt — формат совместим с Telegram-парсером.
        msg_id = safe_msg_id(entry, link)
        tags_str = extract_tags(entry)
        location = (entry.get("location") or "").strip()
        pub = (entry.get("published") or entry.get("updated") or "").strip()
        body_html = entry.get("summary") or entry.get("description") or ""
        body_text = html_to_text(body_html)

        block_lines = [
            f"КАНАЛ: {name} | MSG: {msg_id} | {link}",
            "=" * 60,
            f"**{title}**",
        ]
        if tags_str: block_lines.append(f"Tags: {tags_str}")
        if location: block_lines.append(f"Location: {location}")
        if pub: block_lines.append(f"PubDate: {pub}")
        block_lines.append("")
        block_lines.append(body_text)
        block_lines.append("")
        block_lines.append(f"Apply: {link}")
        block = "\n".join(block_lines) + "\n"

        # Имя файла + защита от коллизий
        txt_file = VACANCIES_DIR / f"{today}_{name}_{msg_id}.txt"
        suffix = 1
        while txt_file.exists():
            txt_file = VACANCIES_DIR / f"{today}_{name}_{msg_id}_{suffix}.txt"
            suffix += 1
        txt_file.write_text(block, encoding="utf-8")

        log_entries.append({
            "url": link,
            "msg_id": msg_id,
            "status": "pending",
            "id": None,
            "reason": None,
        })
        existing_urls.add(link)
        save_json(log_file, log_entries)

        seen.add(link)
        accepted += 1

    src_state["seen_links"] = sorted(seen)
    src_state["last_run"] = datetime.now(timezone.utc).isoformat()
    logger.info(
        f"{name}: accepted {accepted} new "
        f"(filter={stats['filter']}, seen={stats['seen']}, "
        f"old={stats['old']}, duplicate={stats['duplicate']})"
    )
    return accepted, stats


def main():
    VACANCIES_DIR.mkdir(parents=True, exist_ok=True)
    today = date.today().isoformat()
    log_file = VACANCIES_DIR / f"{today}.json"
    state = load_json(STATE_FILE, {})

    total = 0
    grand_stats = {"filter": 0, "seen": 0, "old": 0, "duplicate": 0, "no-link": 0}

    for source in RSS_SOURCES:
        if not source.get("active", True):
            continue
        try:
            accepted, stats = collect_source(source, today, log_file, state)
            total += accepted
            for k, v in stats.items():
                grand_stats[k] = grand_stats.get(k, 0) + v
        except Exception as e:
            logger.error(f"{source.get('name')}: error — {e}")

    save_json(STATE_FILE, state)

    print(f"\nDone! Collected {total} new web vacancies -> {VACANCIES_DIR}")
    print(f"Log: {log_file.name}")
    print(
        f"Filtered: filter={grand_stats['filter']}, "
        f"seen={grand_stats['seen']}, old={grand_stats['old']}, "
        f"duplicate={grand_stats['duplicate']}, "
        f"no-link={grand_stats['no-link']}"
    )


if __name__ == "__main__":
    main()
