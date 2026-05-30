"""Tests for feedback_collector. Run: venv\\Scripts\\python.exe -m pytest feedback_collector/test_collector.py -v"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from feedback_collector import main as collector
from feedback_store.store import Store


def make_msg(msg_id, text, date, *, out=False, media=None):
    return SimpleNamespace(id=msg_id, text=text, date=date, out=out, media=media)


class FakeAsyncIter:
    def __init__(self, items):
        self._items = list(items)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self._items:
            raise StopAsyncIteration
        return self._items.pop(0)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def tmp_feedback_dir(tmp_path, monkeypatch):
    d = tmp_path / "feedback result"
    monkeypatch.setattr(collector, "FEEDBACK_DIR", d)
    return d


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "feedback_store.json")


# ---------- write_dialog_file ----------

def test_write_dialog_file_payload(tmp_feedback_dir):
    messages = [
        {"msg_id": 1, "timestamp": "2026-05-26T10:00:00Z", "direction": "in", "text": "Hi"},
    ]
    path = collector.write_dialog_file(
        dialog_id="847291234",
        channel="telegram",
        dialog_info={"handle": "@anna_hr", "display_name": "Anna", "is_bot": False},
        messages=messages,
        vacancy_ids=[67],
    )
    assert path.exists()
    # tmp файл должен быть удалён после os.replace
    assert not path.with_suffix(path.suffix + ".tmp").exists()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["dialog_id"] == "847291234"
    assert data["channel"] == "telegram"
    assert data["vacancy_ids"] == [67]
    assert data["messages"] == messages
    assert data["handle"] == "@anna_hr"
    assert data["display_name"] == "Anna"
    assert data["is_bot"] is False
    assert data["fetched_at"].endswith("Z")


def test_write_dialog_file_filename_pattern(tmp_feedback_dir):
    path = collector.write_dialog_file(
        dialog_id="123",
        channel="telegram",
        dialog_info={},
        messages=[{"msg_id": 1, "timestamp": "x", "direction": "in", "text": "x"}],
        vacancy_ids=[1],
    )
    # формат: {YYYY-MM-DDTHHMM}_telegram_123.json
    assert path.name.endswith("_telegram_123.json")
    assert path.suffix == ".json"


# ---------- fetch_new_messages ----------

def test_fetch_new_messages_chronological_with_direction():
    client = AsyncMock()
    entity = SimpleNamespace(username="anna", id=847291234, bot=False)
    client.get_entity = AsyncMock(return_value=entity)
    msgs = [
        make_msg(101, "first", datetime(2026, 5, 26, 10, 0, tzinfo=timezone.utc)),
        make_msg(102, "second", datetime(2026, 5, 26, 11, 0, tzinfo=timezone.utc), out=True),
        make_msg(103, "third", datetime(2026, 5, 26, 12, 0, tzinfo=timezone.utc)),
    ]
    client.iter_messages = MagicMock(return_value=FakeAsyncIter(msgs))

    result, ent = run(collector.fetch_new_messages(client, 847291234, last_msg_id=100))
    assert ent is entity
    assert [m["msg_id"] for m in result] == [101, 102, 103]
    assert [m["direction"] for m in result] == ["in", "out", "in"]
    assert result[0]["timestamp"] == "2026-05-26T10:00:00Z"
    # параметры iter_messages
    args, kwargs = client.iter_messages.call_args
    assert kwargs == {"min_id": 100, "reverse": True}
    assert args[0] is entity


def test_fetch_new_messages_skips_empty_no_media():
    client = AsyncMock()
    entity = SimpleNamespace(username="anna", id=1, bot=False)
    client.get_entity = AsyncMock(return_value=entity)
    msgs = [
        make_msg(1, "", datetime(2026, 5, 26, 10, 0, tzinfo=timezone.utc), media=None),
        make_msg(2, "   ", datetime(2026, 5, 26, 10, 1, tzinfo=timezone.utc), media=None),
        make_msg(3, "real text", datetime(2026, 5, 26, 10, 2, tzinfo=timezone.utc)),
    ]
    client.iter_messages = MagicMock(return_value=FakeAsyncIter(msgs))

    result, _ = run(collector.fetch_new_messages(client, 1, last_msg_id=0))
    assert len(result) == 1
    assert result[0]["msg_id"] == 3


def test_fetch_new_messages_records_media_placeholder():
    client = AsyncMock()
    entity = SimpleNamespace(username="anna", id=1, bot=False)
    client.get_entity = AsyncMock(return_value=entity)

    class FakeDocument:  # имитация telethon.tl.types.MessageMediaDocument
        pass

    msgs = [
        make_msg(5, "", datetime(2026, 5, 26, 10, 0, tzinfo=timezone.utc), media=FakeDocument()),
        make_msg(6, "caption text", datetime(2026, 5, 26, 10, 1, tzinfo=timezone.utc), media=FakeDocument()),
    ]
    client.iter_messages = MagicMock(return_value=FakeAsyncIter(msgs))

    result, _ = run(collector.fetch_new_messages(client, 1, last_msg_id=0))
    assert len(result) == 2
    # медиа без текста → плейсхолдер с именем класса
    assert result[0]["text"] == "[медиа: FakeDocument]"
    # медиа с текстом-caption → берём текст, не плейсхолдер
    assert result[1]["text"] == "caption text"


# ---------- process_dialog ----------

def test_process_dialog_no_messages_returns_false(tmp_feedback_dir, store):
    store.add_contact(
        vacancy_id="67",
        channel="telegram",
        user_id=847291234,
        handle="@anna_hr",
        role="recruiter",
        linked_by="hr-collect",
    )
    client = AsyncMock()
    entity = SimpleNamespace(username="anna_hr", id=847291234, bot=False)
    client.get_entity = AsyncMock(return_value=entity)
    client.iter_messages = MagicMock(return_value=FakeAsyncIter([]))

    dialog_info = store.list_active_dialogs("telegram")[0]
    written, count = run(collector.process_dialog(client, store, dialog_info))
    assert written is False
    assert count == 0
    assert not tmp_feedback_dir.exists() or list(tmp_feedback_dir.iterdir()) == []


def test_process_dialog_renames_handle_on_drift(tmp_feedback_dir, store):
    store.add_contact(
        vacancy_id="67",
        channel="telegram",
        user_id=847291234,
        handle="@anna_OLD",
        role="recruiter",
        linked_by="hr-collect",
    )
    client = AsyncMock()
    entity = SimpleNamespace(username="anna_new", id=847291234, bot=False)
    client.get_entity = AsyncMock(return_value=entity)
    client.iter_messages = MagicMock(return_value=FakeAsyncIter([]))

    dialog_info = store.list_active_dialogs("telegram")[0]
    run(collector.process_dialog(client, store, dialog_info))
    assert store.data["dialogs"]["847291234"]["handle"] == "@anna_new"


def test_process_dialog_updates_is_bot_on_drift(tmp_feedback_dir, store):
    store.add_contact(
        vacancy_id="67",
        channel="telegram",
        user_id=847291234,
        handle="@some_bot",
        role="recruiter",
        linked_by="hr-collect",
        is_bot=False,
    )
    client = AsyncMock()
    entity = SimpleNamespace(username="some_bot", id=847291234, bot=True)
    client.get_entity = AsyncMock(return_value=entity)
    client.iter_messages = MagicMock(return_value=FakeAsyncIter([]))

    dialog_info = store.list_active_dialogs("telegram")[0]
    run(collector.process_dialog(client, store, dialog_info))
    assert store.data["dialogs"]["847291234"]["is_bot"] is True


def test_process_dialog_writes_file_then_marks_fetched(tmp_feedback_dir, store):
    """Критический инвариант: файл записан до mark_fetched. При падении между ними
    при следующем запуске мы перечитываем сообщения, дедуп в correspondence.md спасает."""
    store.add_contact(
        vacancy_id="67",
        channel="telegram",
        user_id=847291234,
        handle="@anna_hr",
        role="recruiter",
        linked_by="hr-collect",
    )
    client = AsyncMock()
    entity = SimpleNamespace(username="anna_hr", id=847291234, bot=False)
    client.get_entity = AsyncMock(return_value=entity)
    msgs = [
        make_msg(201, "hello", datetime(2026, 5, 26, 10, 0, tzinfo=timezone.utc)),
        make_msg(202, "world", datetime(2026, 5, 26, 11, 0, tzinfo=timezone.utc), out=True),
    ]
    client.iter_messages = MagicMock(return_value=FakeAsyncIter(msgs))

    call_order: list[str] = []
    orig_write = collector.write_dialog_file
    orig_mark = store.mark_fetched

    def tracked_write(*a, **kw):
        call_order.append("write")
        return orig_write(*a, **kw)

    def tracked_mark(*a, **kw):
        call_order.append("mark")
        return orig_mark(*a, **kw)

    collector.write_dialog_file = tracked_write
    store.mark_fetched = tracked_mark
    try:
        dialog_info = store.list_active_dialogs("telegram")[0]
        written, count = run(collector.process_dialog(client, store, dialog_info))
    finally:
        collector.write_dialog_file = orig_write
        store.mark_fetched = orig_mark

    assert written is True
    assert count == 2
    assert call_order == ["write", "mark"]
    assert store.data["dialogs"]["847291234"]["last_message_id"] == 202
    files = list(tmp_feedback_dir.iterdir())
    assert len(files) == 1
    payload = json.loads(files[0].read_text(encoding="utf-8"))
    assert payload["vacancy_ids"] == [67]
    assert [m["msg_id"] for m in payload["messages"]] == [201, 202]


def test_process_dialog_fetch_error_returns_false(tmp_feedback_dir, store):
    """Ошибка fetch → не пишем файл, не двигаем last_message_id."""
    store.add_contact(
        vacancy_id="67",
        channel="telegram",
        user_id=847291234,
        handle="@anna_hr",
        role="recruiter",
        linked_by="hr-collect",
    )
    client = AsyncMock()
    client.get_entity = AsyncMock(side_effect=RuntimeError("boom"))

    dialog_info = store.list_active_dialogs("telegram")[0]
    written, count = run(collector.process_dialog(client, store, dialog_info))
    assert written is False
    assert count == 0
    assert store.data["dialogs"]["847291234"]["last_message_id"] is None
    assert not tmp_feedback_dir.exists() or list(tmp_feedback_dir.iterdir()) == []
