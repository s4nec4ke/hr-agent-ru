"""
Feedback collector.

Per active Telegram dialog in feedback_store: fetch messages with msg_id > last_message_id,
write a JSON file under vacancies/feedback result/, then update last_message_id in the store.

Order per dialog is strict: write file first (atomic temp+rename), then mark-fetched.
If the process dies between, next run re-fetches the same messages — the consuming skill
deduplicates by msg_id when appending to correspondence.md.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from telethon import TelegramClient
from telethon.errors import FloodWaitError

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

FEEDBACK_DIR = PROJECT_ROOT / "vacancies" / "feedback result"
STORE_PATH = BASE_DIR / "data" / "feedback_store.json"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_now_compact() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%M")


def write_dialog_file(
    dialog_id: str,
    channel: str,
    dialog_info: dict,
    messages: list[dict],
    vacancy_ids: list[int],
) -> Path:
    FEEDBACK_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"{utc_now_compact()}_{channel}_{dialog_id}.json"
    path = FEEDBACK_DIR / filename
    payload = {
        "dialog_id": dialog_id,
        "channel": channel,
        "handle": dialog_info.get("handle"),
        "display_name": dialog_info.get("display_name"),
        "is_bot": dialog_info.get("is_bot", False),
        "fetched_at": utc_now_iso(),
        "vacancy_ids": vacancy_ids,
        "messages": messages,
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return path


def _message_body(msg) -> str | None:
    """Return text body or media placeholder. None means skip (empty service message)."""
    text = (msg.text or "").strip()
    if text:
        return msg.text
    media = getattr(msg, "media", None)
    if media is not None:
        return f"[медиа: {type(media).__name__}]"
    return None


async def fetch_new_messages(client: TelegramClient, user_id: int, last_msg_id: int):
    """Returns (messages_in_chrono_order, entity). Media-only messages logged as placeholders."""
    entity = await client.get_entity(user_id)
    messages: list[dict] = []
    # reverse=True → старые → новые, начиная с min_id+1
    async for msg in client.iter_messages(entity, min_id=last_msg_id or 0, reverse=True):
        body = _message_body(msg)
        if body is None:
            continue
        messages.append(
            {
                "msg_id": msg.id,
                "timestamp": msg.date.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "direction": "out" if msg.out else "in",
                "text": body,
            }
        )
    return messages, entity


async def process_dialog(
    client: TelegramClient, store: Store, dialog_info: dict
) -> tuple[bool, int]:
    """Returns (file_written, message_count)."""
    dialog_id = dialog_info["dialog_id"]
    user_id = int(dialog_id)
    last_id = dialog_info.get("last_message_id") or 0

    try:
        messages, entity = await fetch_new_messages(client, user_id, last_id)
    except FloodWaitError as e:
        logger.warning(f"FloodWait {e.seconds}s, skipping dialog {dialog_id}")
        await asyncio.sleep(e.seconds)
        return False, 0
    except Exception as e:
        logger.error(f"dialog {dialog_id}: cannot fetch — {e}")
        return False, 0

    # Sync handle/is_bot if they drifted
    actual_handle = (
        f"@{entity.username}" if getattr(entity, "username", None) else None
    )
    stored_handle = dialog_info.get("handle")
    if actual_handle and actual_handle != stored_handle:
        logger.info(
            f"dialog {dialog_id}: handle changed {stored_handle} → {actual_handle}"
        )
        store.rename_handle(dialog_id, actual_handle)

    actual_is_bot = bool(getattr(entity, "bot", False))
    if actual_is_bot != bool(dialog_info.get("is_bot", False)):
        store.data["dialogs"][dialog_id]["is_bot"] = actual_is_bot

    if not messages:
        # Save in case rename/is_bot drift was recorded
        store.save()
        return False, 0

    # Refresh linked_vacancies after any handle/bot update
    full = store.get_dialog(dialog_id)
    vacancy_ids = full["linked_vacancies"]

    # 1) atomic file write FIRST
    path = write_dialog_file(dialog_id, "telegram", full, messages, vacancy_ids)
    logger.info(
        f"dialog {dialog_id}: {len(messages)} new messages → {path.name}"
    )

    # 2) only after a successful file write — bump last_message_id in store
    last_msg = max(messages, key=lambda m: m["msg_id"])
    store.mark_fetched(dialog_id, last_msg["msg_id"], msg_utc=last_msg["timestamp"])
    store.save()

    return True, len(messages)


def _entity_display_name(entity) -> str | None:
    parts = [getattr(entity, "first_name", None), getattr(entity, "last_name", None)]
    name = " ".join(p for p in parts if p).strip()
    if name:
        return name
    return getattr(entity, "title", None) or getattr(entity, "username", None)


async def resolve_async(handle: str) -> int:
    """Resolve a public @handle to a numeric Telegram user_id and print JSON to stdout."""
    norm = handle.strip().lstrip("@")
    if not norm:
        logger.error("empty handle")
        return 2

    proxy = get_proxy()
    client = TelegramClient(SESSION_PATH, TELEGRAM_API_ID, TELEGRAM_API_HASH, proxy=proxy)
    await client.start()
    try:
        entity = await client.get_entity(norm)
    except Exception as exc:  # UsernameNotOccupied, network, FloodWait, etc.
        logger.error(f"could not resolve @{norm}: {type(exc).__name__}: {exc}")
        return 1
    finally:
        await client.disconnect()

    user_id = getattr(entity, "id", None)
    if user_id is None:
        logger.error(f"@{norm} resolved but has no numeric id")
        return 1

    result = {
        "user_id": int(user_id),
        "handle": getattr(entity, "username", None) or norm,
        "is_bot": bool(getattr(entity, "bot", False)),
        "display_name": _entity_display_name(entity),
    }
    print(json.dumps(result, ensure_ascii=False))
    return 0


async def main_async() -> int:
    if not STORE_PATH.exists():
        logger.info(f"Store {STORE_PATH} does not exist yet — nothing to do.")
        return 0

    store = Store(STORE_PATH)
    dialogs = store.list_active_dialogs("telegram")
    if not dialogs:
        logger.info("No active Telegram dialogs in feedback_store — nothing to do.")
        return 0

    proxy = get_proxy()
    client = TelegramClient(SESSION_PATH, TELEGRAM_API_ID, TELEGRAM_API_HASH, proxy=proxy)
    await client.start()

    files_written = 0
    total_messages = 0
    try:
        for d in dialogs:
            written, count = await process_dialog(client, store, d)
            if written:
                files_written += 1
                total_messages += count
    finally:
        await client.disconnect()

    print(
        f"\nDone! Wrote {files_written} files / {total_messages} new messages "
        f"-> {FEEDBACK_DIR}"
    )
    print("Open Claude Code and run: /feedback-update")
    return 0


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="feedback_collector")
    sub = parser.add_subparsers(dest="cmd")
    p_resolve = sub.add_parser("resolve", help="Resolve a public @handle to a numeric user_id")
    p_resolve.add_argument("--handle", required=True)
    args = parser.parse_args()

    if args.cmd == "resolve":
        return asyncio.run(resolve_async(args.handle))
    return asyncio.run(main_async())


if __name__ == "__main__":
    raise SystemExit(main())
