"""Tests for feedback_store. Run: python -m pytest test_store.py -v"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from .schema import InvalidArgs, NotFound
from .store import Store


@pytest.fixture
def store_path(tmp_path: Path) -> Path:
    return tmp_path / "feedback_store.json"


@pytest.fixture
def store(store_path: Path) -> Store:
    return Store(store_path)


def test_empty_init(store: Store):
    assert store.data["version"] == 1
    assert store.data["dialogs"] == {}
    assert store.data["vacancies"] == {}


def test_save_creates_file(store: Store, store_path: Path):
    store.add_vacancy("1")
    store.save()
    assert store_path.exists()
    data = json.loads(store_path.read_text(encoding="utf-8"))
    assert data["vacancies"]["1"]["active"] is True


def test_add_vacancy_idempotent(store: Store):
    r1 = store.add_vacancy("67")
    assert r1["created"] is True
    r2 = store.add_vacancy("67")
    assert r2["created"] is False


def test_add_contact_telegram(store: Store):
    result = store.add_contact(
        vacancy_id="67",
        channel="telegram",
        user_id=847291234,
        handle="@anna_hr",
        display_name="Anna HR",
        role="recruiter",
        linked_by="hr-collect",
    )
    assert result["dialog_id"] == "847291234"
    assert result["dialog_created"] is True
    assert result["contact_added"] is True

    dialog = store.data["dialogs"]["847291234"]
    assert dialog["channel"] == "telegram"
    assert dialog["handle"] == "@anna_hr"
    assert dialog["last_message_id"] is None


def test_add_contact_email(store: Store):
    result = store.add_contact(
        vacancy_id="67",
        channel="email",
        address="HR@Example.COM",
        role="recruiter",
        linked_by="hr-collect",
    )
    assert result["dialog_id"] == "email:hr@example.com"
    assert store.data["dialogs"]["email:hr@example.com"]["address"] == "hr@example.com"


def test_add_contact_idempotent(store: Store):
    kwargs = dict(
        vacancy_id="67",
        channel="telegram",
        user_id=847291234,
        handle="@anna_hr",
        role="recruiter",
        linked_by="hr-collect",
    )
    r1 = store.add_contact(**kwargs)
    r2 = store.add_contact(**kwargs)
    assert r1["contact_added"] is True
    assert r2["contact_added"] is False
    assert r2["dialog_created"] is False
    assert len(store.data["vacancies"]["67"]["contacts"]) == 1


def test_add_contact_updates_display(store: Store):
    store.add_contact(
        vacancy_id="67",
        channel="telegram",
        user_id=847291234,
        handle="@anna_hr",
        display_name="Anna",
        role="recruiter",
        linked_by="hr-collect",
    )
    store.add_contact(
        vacancy_id="91",
        channel="telegram",
        user_id=847291234,
        handle="@anna_hr",
        display_name="Anna HR (updated)",
        role="recruiter",
        linked_by="feedback-update",
    )
    assert store.data["dialogs"]["847291234"]["display_name"] == "Anna HR (updated)"
    assert len(store.data["vacancies"]["67"]["contacts"]) == 1
    assert len(store.data["vacancies"]["91"]["contacts"]) == 1


def test_mark_fetched(store: Store):
    store.add_contact(
        vacancy_id="67",
        channel="telegram",
        user_id=847291234,
        handle="@anna_hr",
        role="recruiter",
        linked_by="hr-collect",
    )
    store.mark_fetched("847291234", 4291)
    assert store.data["dialogs"]["847291234"]["last_message_id"] == 4291
    assert store.data["dialogs"]["847291234"]["last_fetched_utc"] is not None


def test_mark_fetched_not_found(store: Store):
    with pytest.raises(NotFound):
        store.mark_fetched("nonexistent", 1)


def test_mark_fetched_wrong_channel(store: Store):
    store.add_contact(
        vacancy_id="67",
        channel="email",
        address="hr@example.com",
        role="recruiter",
        linked_by="hr-collect",
    )
    with pytest.raises(InvalidArgs):
        store.mark_fetched("email:hr@example.com", 1)


def test_mark_pasted(store: Store):
    store.add_contact(
        vacancy_id="67",
        channel="email",
        address="hr@example.com",
        role="recruiter",
        linked_by="hr-collect",
    )
    store.mark_pasted("email:hr@example.com")
    assert store.data["dialogs"]["email:hr@example.com"]["last_paste_utc"] is not None


def test_set_vacancy_active_cascade_deactivates_dialog(store: Store):
    store.add_contact(
        vacancy_id="67",
        channel="telegram",
        user_id=847291234,
        handle="@anna_hr",
        role="recruiter",
        linked_by="hr-collect",
    )
    result = store.set_vacancy_active("67", False)
    assert result["dialogs_deactivated"] == ["847291234"]
    assert store.data["dialogs"]["847291234"]["active"] is False


def test_set_vacancy_active_keeps_dialog_if_other_vacancy_active(store: Store):
    for vid in ("67", "91"):
        store.add_contact(
            vacancy_id=vid,
            channel="telegram",
            user_id=847291234,
            handle="@anna_hr",
            role="recruiter",
            linked_by="hr-collect",
        )
    result = store.set_vacancy_active("67", False)
    assert result["dialogs_deactivated"] == []
    assert store.data["dialogs"]["847291234"]["active"] is True


def test_set_vacancy_active_reactivates_dialog(store: Store):
    store.add_contact(
        vacancy_id="67",
        channel="telegram",
        user_id=847291234,
        handle="@anna_hr",
        role="recruiter",
        linked_by="hr-collect",
    )
    store.set_vacancy_active("67", False)
    result = store.set_vacancy_active("67", True)
    assert result["dialogs_reactivated"] == ["847291234"]
    assert store.data["dialogs"]["847291234"]["active"] is True


def test_rename_handle(store: Store):
    store.add_contact(
        vacancy_id="67",
        channel="telegram",
        user_id=847291234,
        handle="@anna_hr",
        role="recruiter",
        linked_by="hr-collect",
    )
    result = store.rename_handle("847291234", "@anna_new")
    assert result["old_handle"] == "@anna_hr"
    assert store.data["dialogs"]["847291234"]["handle"] == "@anna_new"


def test_find_dialog_by_handle(store: Store):
    store.add_contact(
        vacancy_id="67",
        channel="telegram",
        user_id=847291234,
        handle="@anna_hr",
        role="recruiter",
        linked_by="hr-collect",
    )
    assert store.find_dialog(handle="@anna_hr") == "847291234"
    assert store.find_dialog(handle="anna_hr") == "847291234"
    assert store.find_dialog(handle="@unknown") is None


def test_find_dialog_by_address(store: Store):
    store.add_contact(
        vacancy_id="67",
        channel="email",
        address="hr@example.com",
        role="recruiter",
        linked_by="hr-collect",
    )
    assert store.find_dialog(address="hr@example.com") == "email:hr@example.com"
    assert store.find_dialog(address="HR@Example.COM") == "email:hr@example.com"


def test_get_vacancy_hydrates_contacts(store: Store):
    store.add_contact(
        vacancy_id="67",
        channel="telegram",
        user_id=847291234,
        handle="@anna_hr",
        display_name="Anna HR",
        role="recruiter",
        linked_by="hr-collect",
    )
    vac = store.get_vacancy("67")
    assert len(vac["contacts"]) == 1
    assert vac["contacts"][0]["dialog"]["handle"] == "@anna_hr"


def test_get_vacancy_not_found(store: Store):
    with pytest.raises(NotFound):
        store.get_vacancy("999")


def test_list_active_dialogs_filters(store: Store):
    store.add_contact(
        vacancy_id="67",
        channel="telegram",
        user_id=847291234,
        handle="@anna_hr",
        role="recruiter",
        linked_by="hr-collect",
    )
    store.add_contact(
        vacancy_id="68",
        channel="email",
        address="hr@example.com",
        role="recruiter",
        linked_by="hr-collect",
    )
    tg = store.list_active_dialogs("telegram")
    assert len(tg) == 1
    assert tg[0]["dialog_id"] == "847291234"
    email = store.list_active_dialogs("email")
    assert len(email) == 1


def test_list_active_dialogs_skips_inactive_vacancies(store: Store):
    store.add_contact(
        vacancy_id="67",
        channel="telegram",
        user_id=847291234,
        handle="@anna_hr",
        role="recruiter",
        linked_by="hr-collect",
    )
    store.set_vacancy_active("67", False)
    assert store.list_active_dialogs("telegram") == []


def test_get_dialog_lists_linked_vacancies(store: Store):
    for vid in ("67", "91"):
        store.add_contact(
            vacancy_id=vid,
            channel="telegram",
            user_id=847291234,
            handle="@anna_hr",
            role="recruiter",
            linked_by="hr-collect",
        )
    dialog = store.get_dialog("847291234")
    assert dialog["linked_vacancies"] == [67, 91]


def test_reload_after_save(store_path: Path):
    s1 = Store(store_path)
    s1.add_contact(
        vacancy_id="67",
        channel="telegram",
        user_id=847291234,
        handle="@anna_hr",
        role="recruiter",
        linked_by="hr-collect",
    )
    s1.save()
    s2 = Store(store_path)
    assert "847291234" in s2.data["dialogs"]
    assert "67" in s2.data["vacancies"]


def test_corruption_raises(store_path: Path):
    store_path.write_text("not json", encoding="utf-8")
    from .schema import StoreCorruption
    with pytest.raises(StoreCorruption):
        Store(store_path)
