"""
Telegram vacancy collector.
For each new message: writes a per-vacancy .txt file and appends an entry
to the dated JSON log. AI (/hr-collect) processes .txt files and updates
JSON entries with accepted/rejected status. Tracks last message id per
channel in tg_state.json (no database needed).
"""

from __future__ import annotations

import asyncio
import csv
import json
import logging
import sys
from datetime import date, datetime, timezone, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from telethon import TelegramClient
from telethon.errors import FloodWaitError

from config.settings import TELEGRAM_API_ID, TELEGRAM_API_HASH, SESSION_PATH, get_proxy, BASE_DIR, PROJECT_ROOT
from config.tg_channels import CHANNELS
from tg_collector.prefilter import reject_reason

logging.basicConfig(format="%(asctime)s %(levelname)s: %(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)

VACANCIES_DIR = PROJECT_ROOT / "vacancies" / "parsing result"
CSV_FILE      = PROJECT_ROOT / "vacancies" / "vacancies.csv"
STATE_FILE    = BASE_DIR / "data" / "tg_state.json"
LOOKBACK_DAYS = 30
CSV_URL_COL   = 7  # колонка «Вакансия» в 10-колоночной CSV (0-indexed)


def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {}


def save_state(state: dict):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")


def load_log(log_file: Path) -> list[dict]:
    if log_file.exists():
        return json.loads(log_file.read_text(encoding="utf-8"))
    return []


def save_log(log_file: Path, entries: list[dict]):
    log_file.write_text(json.dumps(entries, indent=2, ensure_ascii=False), encoding="utf-8")


def load_csv_urls() -> set[str]:
    """URL уже добавленных вакансий из vacancies.csv — для cross-day дедупа."""
    if not CSV_FILE.exists():
        return set()
    urls: set[str] = set()
    with CSV_FILE.open(encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        next(reader, None)  # пропустить заголовок
        for row in reader:
            if len(row) > CSV_URL_COL and row[CSV_URL_COL]:
                urls.add(row[CSV_URL_COL].strip())
    return urls


async def collect(client: TelegramClient, state: dict,
                  today: str, log_file: Path) -> tuple[int, dict]:
    """Collect new messages from all channels. For each one: write a per-vacancy
    .txt file and append an entry to log_file. Returns (passed_count, filter_stats)."""
    total = 0
    cutoff = datetime.now(timezone.utc) - timedelta(days=LOOKBACK_DAYS)
    seen_hashes: set = set()
    filter_stats: dict = {"stop-tag": 0, "ad": 0, "digest": 0, "stop-role": 0, "duplicate": 0}

    log_entries = load_log(log_file)
    existing_urls = {e["url"] for e in log_entries} | load_csv_urls()

    for ch in CHANNELS:
        if not ch.get("active", True):
            continue

        username = ch["username"]
        username_clean = username.lstrip("@")
        last_id  = state.get(username, 0)

        try:
            entity = await client.get_entity(username)
        except Exception as e:
            logger.error(f"{username}: cannot access — {e}")
            continue

        logger.info(f"{username}: fetching (after msg #{last_id})...")

        new_last_id = last_id
        found = 0

        try:
            async for msg in client.iter_messages(entity, limit=100, min_id=last_id):
                # на первом запуске ограничиваем 30 днями
                if last_id == 0 and msg.date < cutoff:
                    break
                if not msg.text:
                    continue

                new_last_id = max(new_last_id, msg.id)

                reason = reject_reason(msg.text, seen_hashes)
                if reason:
                    key = reason.split(":", 1)[0]
                    filter_stats[key] = filter_stats.get(key, 0) + 1
                    continue

                url = f"https://t.me/{username_clean}/{msg.id}"
                if url in existing_urls:
                    continue

                # per-vacancy txt file
                txt_file = VACANCIES_DIR / f"{today}_{username_clean}_{msg.id}.txt"
                block = (
                    f"КАНАЛ: {username} | MSG: {msg.id} | {url}\n"
                    f"{'='*60}\n"
                    f"{msg.text.strip()}\n"
                )
                txt_file.write_text(block, encoding="utf-8")

                # append to JSON log
                log_entries.append({
                    "url": url,
                    "msg_id": msg.id,
                    "status": "pending",
                    "id": None,
                    "reason": None,
                })
                existing_urls.add(url)
                save_log(log_file, log_entries)

                found += 1

        except FloodWaitError as e:
            logger.warning(f"FloodWait {e.seconds}s, skipping {username}")
            await asyncio.sleep(e.seconds)
            continue
        except Exception as e:
            logger.error(f"{username}: error — {e}")
            continue

        if new_last_id > last_id:
            state[username] = new_last_id

        logger.info(f"{username}: saved {found} new messages")
        total += found

    return total, filter_stats


async def main():
    VACANCIES_DIR.mkdir(parents=True, exist_ok=True)

    today    = date.today().isoformat()          # 2026-04-20
    log_file = VACANCIES_DIR / f"{today}.json"
    state    = load_state()

    proxy  = get_proxy()
    client = TelegramClient(SESSION_PATH, TELEGRAM_API_ID, TELEGRAM_API_HASH, proxy=proxy)
    await client.start()

    total, filter_stats = await collect(client, state, today, log_file)
    save_state(state)
    await client.disconnect()

    skipped = sum(filter_stats.values())
    print(f"\nDone! Collected {total} new vacancies -> {VACANCIES_DIR}")
    print(f"Log: {log_file.name}")
    print(f"Pre-filter skipped {skipped} messages: "
          f"stop-tag={filter_stats['stop-tag']}, "
          f"ad={filter_stats['ad']}, "
          f"digest={filter_stats['digest']}, "
          f"stop-role={filter_stats['stop-role']}, "
          f"duplicate={filter_stats['duplicate']}")
    print(f"Open Claude Code and run: /hr-collect")


if __name__ == "__main__":
    asyncio.run(main())
