"""
One-shot migration: walk vacancies.csv + items/*/card.md, populate feedback_store
with vacancies and their original contacts.

Default mode is dry-run. Pass --apply to actually write.

Examples:
    python -m feedback_store.migrate                  # dry-run, resolves TG handles
    python -m feedback_store.migrate --skip-telegram  # dry-run, no Telegram auth needed
    python -m feedback_store.migrate --apply          # actually write
    python -m feedback_store.migrate --apply --force  # overwrite existing store
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import logging
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.settings import (
    BASE_DIR,
    PROJECT_ROOT,
    SESSION_PATH,
    TELEGRAM_API_HASH,
    TELEGRAM_API_ID,
    get_proxy,
)
from feedback_store.store import Store

logging.basicConfig(format="%(asctime)s %(levelname)s: %(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)

CSV_FILE = PROJECT_ROOT / "vacancies" / "vacancies.csv"
ITEMS_DIR = PROJECT_ROOT / "vacancies" / "items"
STORE_PATH = BASE_DIR / "data" / "feedback_store.json"

INACTIVE_STATUSES = {"отказ"}
CHANNEL_TYPES_FOR_STORE = {"telegram", "email", "linkedin"}


def parse_card_header(card_path: Path) -> dict[str, str]:
    """Extract `**Key:** value` lines from the top of card.md (before first --- separator)."""
    text = card_path.read_text(encoding="utf-8")
    header = text.split("\n---\n", 1)[0] if "\n---\n" in text else text
    result: dict[str, str] = {}
    for line in header.splitlines():
        m = re.match(r"\*\*([^:]+):\*\*\s*(.*)", line)
        if m:
            result[m.group(1).strip()] = m.group(2).strip()
    return result


def find_item_folder(vacancy_id: str) -> Path | None:
    matches = sorted(ITEMS_DIR.glob(f"{vacancy_id} *"))
    return matches[0] if matches else None


def normalize_handle(value: str) -> str | None:
    v = value.strip()
    if not v or v.lower() in ("не указано", "—", "-"):
        return None
    if v.startswith("@"):
        h = v.split()[0].rstrip(",.;")
        return h if len(h) > 1 else None
    return None


def normalize_email(value: str) -> str | None:
    v = value.strip().lower()
    v = v.split()[0] if v else v
    if "@" in v and "." in v.rsplit("@", 1)[-1]:
        return v.rstrip(",.;")
    return None


LINKEDIN_IN_RE = re.compile(r"linkedin\.com/in/([\w\-\.%]+)", re.I)
LINKEDIN_POSTS_RE = re.compile(r"linkedin\.com/posts/([\w\-\.%]+?)_", re.I)
LINKEDIN_COMPANY_RE = re.compile(r"linkedin\.com/company/([\w\-\.%]+)", re.I)


def normalize_linkedin_slug(url: str) -> str | None:
    for rx in (LINKEDIN_IN_RE, LINKEDIN_POSTS_RE, LINKEDIN_COMPANY_RE):
        m = rx.search(url)
        if m:
            return m.group(1).lower()
    return None


async def resolve_telegram(client, handle: str):
    """Return (user_id, is_bot, resolved_handle) or (None, False, None) on failure."""
    try:
        entity = await client.get_entity(handle)
    except Exception as e:
        logger.warning(f"  cannot resolve {handle}: {e}")
        return None, False, None
    # Only User entities are valid contacts (no channels/chats)
    from telethon.tl.types import User
    if not isinstance(entity, User):
        logger.warning(
            f"  {handle} resolved to {type(entity).__name__}, not a User — skipping"
        )
        return None, False, None
    actual = f"@{entity.username}" if entity.username else handle
    return entity.id, bool(entity.bot), actual


def read_csv_rows() -> list[dict[str, str]]:
    if not CSV_FILE.exists():
        logger.error(f"{CSV_FILE} not found")
        return []
    rows: list[dict[str, str]] = []
    with CSV_FILE.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows.append(row)
    return rows


async def build_plan(skip_telegram: bool) -> tuple[list[dict], list[dict], dict]:
    """Returns (vacancies, contacts, stats)."""
    rows = read_csv_rows()
    vacancies: list[dict] = []
    contacts: list[dict] = []
    telegram_targets: list[tuple[str, str]] = []
    stats = {
        "rows_total": len(rows),
        "no_folder": 0,
        "no_card": 0,
        "unparseable": 0,
        "skipped_channel": {"форма": 0, "ats": 0, "агрегатор": 0, "другое": 0, "": 0},
    }

    for row in rows:
        vid = row.get("id", "").strip()
        if not vid:
            continue
        status = (row.get("Статус") or "").strip()
        vacancies.append(
            {"id": vid, "status": status, "active": status not in INACTIVE_STATUSES}
        )

        folder = find_item_folder(vid)
        if folder is None:
            stats["no_folder"] += 1
            logger.warning(f"#{vid}: folder not found")
            continue
        card = folder / "card.md"
        if not card.exists():
            stats["no_card"] += 1
            logger.warning(f"#{vid}: card.md not found")
            continue

        header = parse_card_header(card)
        ctype = (header.get("Тип контакта") or "").strip().lower()
        cval = header.get("Контакт", "")

        if ctype not in CHANNEL_TYPES_FOR_STORE:
            key = ctype if ctype in stats["skipped_channel"] else ""
            stats["skipped_channel"][key] = stats["skipped_channel"].get(key, 0) + 1
            continue

        if ctype == "telegram":
            h = normalize_handle(cval)
            if not h:
                stats["unparseable"] += 1
                logger.warning(f"#{vid}: telegram contact unparseable: {cval!r}")
                continue
            telegram_targets.append((vid, h))
            continue

        if ctype == "email":
            addr = normalize_email(cval)
            if not addr:
                stats["unparseable"] += 1
                logger.warning(f"#{vid}: email unparseable: {cval!r}")
                continue
            contacts.append({"vacancy": vid, "channel": "email", "address": addr})
            continue

        if ctype == "linkedin":
            slug = normalize_linkedin_slug(cval)
            if not slug:
                stats["unparseable"] += 1
                logger.warning(f"#{vid}: linkedin unparseable: {cval!r}")
                continue
            contacts.append({"vacancy": vid, "channel": "linkedin", "slug": slug})
            continue

    stats["telegram_to_resolve"] = len(telegram_targets)

    if skip_telegram:
        for vid, h in telegram_targets:
            logger.info(f"#{vid}: would resolve {h} (skipped)")
        return vacancies, contacts, stats

    if not telegram_targets:
        return vacancies, contacts, stats

    from telethon import TelegramClient
    proxy = get_proxy()
    client = TelegramClient(SESSION_PATH, TELEGRAM_API_ID, TELEGRAM_API_HASH, proxy=proxy)
    await client.start()
    resolved_count = 0
    try:
        for vid, h in telegram_targets:
            user_id, is_bot, actual = await resolve_telegram(client, h)
            if user_id is None:
                continue
            contacts.append(
                {
                    "vacancy": vid,
                    "channel": "telegram",
                    "user_id": user_id,
                    "handle": actual or h,
                    "is_bot": is_bot,
                }
            )
            resolved_count += 1
    finally:
        await client.disconnect()
    stats["telegram_resolved"] = resolved_count
    stats["telegram_failed"] = len(telegram_targets) - resolved_count
    return vacancies, contacts, stats


def apply_plan(vacancies: list[dict], contacts: list[dict]) -> None:
    store = Store(STORE_PATH)
    for vac in vacancies:
        store.add_vacancy(vac["id"])
    for c in contacts:
        kwargs = {
            "vacancy_id": c["vacancy"],
            "channel": c["channel"],
            "role": "original_from_post",
            "linked_by": "manual",
        }
        if c["channel"] == "telegram":
            kwargs.update(
                user_id=c["user_id"],
                handle=c["handle"],
                is_bot=c.get("is_bot", False),
            )
        elif c["channel"] == "email":
            kwargs.update(address=c["address"])
        elif c["channel"] == "linkedin":
            kwargs.update(slug=c["slug"])
        store.add_contact(**kwargs)
    for vac in vacancies:
        if not vac["active"]:
            store.set_vacancy_active(vac["id"], False)
    store.save()


def print_plan(vacancies, contacts, stats, apply: bool) -> None:
    by_ch = {"telegram": 0, "email": 0, "linkedin": 0}
    for c in contacts:
        by_ch[c["channel"]] += 1
    inactive = sum(1 for v in vacancies if not v["active"])

    print("\n=== Migration plan ===")
    print(f"CSV rows processed:    {stats['rows_total']}")
    print(f"Vacancies to add:      {len(vacancies)} ({inactive} marked inactive)")
    print(f"Contacts to add:       {sum(by_ch.values())} total")
    for ch, n in by_ch.items():
        print(f"  {ch}: {n}")
    print(f"\nSkipped (no DM channel):")
    for k, n in stats["skipped_channel"].items():
        if n:
            print(f"  {k or '(empty)'}: {n}")
    if stats["no_folder"]:
        print(f"Folder missing:        {stats['no_folder']}")
    if stats["no_card"]:
        print(f"card.md missing:       {stats['no_card']}")
    if stats["unparseable"]:
        print(f"Contact unparseable:   {stats['unparseable']}")
    if "telegram_resolved" in stats:
        print(
            f"Telegram resolved:     "
            f"{stats['telegram_resolved']}/{stats['telegram_to_resolve']} "
            f"(failed: {stats['telegram_failed']})"
        )
    elif stats.get("telegram_to_resolve"):
        print(f"Telegram (skipped):    {stats['telegram_to_resolve']} handles")

    if not apply:
        print("\nDry run. Re-run with --apply to write.")


async def main_async(args) -> int:
    if args.apply and STORE_PATH.exists() and not args.force:
        logger.error(
            f"Store {STORE_PATH} already exists. Re-run with --force to overwrite."
        )
        return 2

    vacancies, contacts, stats = await build_plan(skip_telegram=args.skip_telegram)
    print_plan(vacancies, contacts, stats, apply=args.apply)

    if not args.apply:
        return 0

    if STORE_PATH.exists() and args.force:
        STORE_PATH.unlink()
    apply_plan(vacancies, contacts)
    print(f"\nApplied. Store: {STORE_PATH}")
    return 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--apply", action="store_true", help="Actually write changes")
    p.add_argument(
        "--skip-telegram", action="store_true", help="Skip Telethon resolution"
    )
    p.add_argument(
        "--force", action="store_true", help="Overwrite existing store on --apply"
    )
    args = p.parse_args()
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
