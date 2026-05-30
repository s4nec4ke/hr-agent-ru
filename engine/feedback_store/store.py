from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

from .schema import (
    InvalidArgs,
    NotFound,
    StoreCorruption,
    compose_dialog_id,
    now_utc_iso,
    parse_dialog_id,
    validate_channel,
    validate_linked_by,
    validate_role,
)

SCHEMA_VERSION = 1


def _empty_store() -> dict:
    return {
        "version": SCHEMA_VERSION,
        "global": {"last_full_scan_utc": None},
        "dialogs": {},
        "vacancies": {},
    }


class Store:
    """Wraps the feedback_store.json file: read once on init, write atomically on save."""

    def __init__(self, path: str | os.PathLike):
        self.path = Path(path)
        self.data: dict[str, Any] = self._load()

    def _load(self) -> dict:
        if not self.path.exists():
            return _empty_store()
        try:
            with self.path.open("r", encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError as e:
            raise StoreCorruption(f"cannot parse {self.path}: {e}") from e
        if not isinstance(data, dict) or "version" not in data:
            raise StoreCorruption(f"missing version key in {self.path}")
        for key in ("global", "dialogs", "vacancies"):
            data.setdefault(key, {} if key != "global" else {"last_full_scan_utc": None})
        return data

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    # ---------- Read ----------

    def get_vacancy(self, vacancy_id: str) -> dict:
        vac = self.data["vacancies"].get(vacancy_id)
        if vac is None:
            raise NotFound(f"vacancy {vacancy_id} not found")
        contacts = []
        for c in vac.get("contacts", []):
            dialog = self.data["dialogs"].get(c["dialog_id"])
            hydrated = dict(c)
            hydrated["dialog"] = dialog
            contacts.append(hydrated)
        return {
            "vacancy_id": vacancy_id,
            "active": vac.get("active", True),
            "contacts": contacts,
        }

    def get_dialog(self, dialog_id: str) -> dict:
        dialog = self.data["dialogs"].get(dialog_id)
        if dialog is None:
            raise NotFound(f"dialog {dialog_id} not found")
        linked = sorted(
            int(vid)
            for vid, vac in self.data["vacancies"].items()
            if any(c["dialog_id"] == dialog_id for c in vac.get("contacts", []))
        )
        return {"dialog_id": dialog_id, **dialog, "linked_vacancies": linked}

    def find_dialog(
        self,
        *,
        handle: str | None = None,
        address: str | None = None,
        slug: str | None = None,
        user_id: int | None = None,
    ) -> str | None:
        if user_id is not None:
            did = str(int(user_id))
            return did if did in self.data["dialogs"] else None
        if address:
            did = f"email:{address.strip().lower()}"
            return did if did in self.data["dialogs"] else None
        if slug:
            did = f"linkedin:{slug.strip()}"
            return did if did in self.data["dialogs"] else None
        if handle:
            handle_norm = handle.strip().lstrip("@").lower()
            for did, dialog in self.data["dialogs"].items():
                h = (dialog.get("handle") or "").strip().lstrip("@").lower()
                if h == handle_norm:
                    return did
            return None
        raise InvalidArgs("find-dialog requires one of --handle/--address/--slug/--user-id")

    def list_active_dialogs(self, channel: str) -> list[dict]:
        validate_channel(channel)
        active_vacancies = {
            vid for vid, vac in self.data["vacancies"].items() if vac.get("active", True)
        }
        result = []
        for did, dialog in self.data["dialogs"].items():
            if dialog.get("channel") != channel:
                continue
            if not dialog.get("active", True):
                continue
            linked = any(
                c["dialog_id"] == did
                for vid in active_vacancies
                for c in self.data["vacancies"][vid].get("contacts", [])
            )
            if not linked:
                continue
            entry = {"dialog_id": did}
            entry.update(dialog)
            result.append(entry)
        return result

    def list_vacancies(self, active_only: bool = False) -> list[dict]:
        out = []
        for vid, vac in sorted(self.data["vacancies"].items(), key=lambda kv: int(kv[0])):
            if active_only and not vac.get("active", True):
                continue
            out.append(
                {
                    "vacancy_id": vid,
                    "active": vac.get("active", True),
                    "contacts_count": len(vac.get("contacts", [])),
                }
            )
        return out

    # ---------- Write ----------

    def add_vacancy(self, vacancy_id: str) -> dict:
        if vacancy_id in self.data["vacancies"]:
            return {"vacancy_id": vacancy_id, "created": False}
        self.data["vacancies"][vacancy_id] = {"active": True, "contacts": []}
        return {"vacancy_id": vacancy_id, "created": True}

    def add_contact(
        self,
        *,
        vacancy_id: str,
        channel: str,
        role: str,
        linked_by: str,
        user_id: int | None = None,
        handle: str | None = None,
        address: str | None = None,
        slug: str | None = None,
        display_name: str | None = None,
        is_bot: bool = False,
    ) -> dict:
        validate_channel(channel)
        validate_role(role)
        validate_linked_by(linked_by)
        dialog_id = compose_dialog_id(channel, user_id=user_id, address=address, slug=slug)

        if vacancy_id not in self.data["vacancies"]:
            self.add_vacancy(vacancy_id)

        dialog_created = False
        dialog = self.data["dialogs"].get(dialog_id)
        if dialog is None:
            dialog = {
                "channel": channel,
                "active": True,
            }
            if channel == "telegram":
                dialog["handle"] = handle
                dialog["display_name"] = display_name or handle
                dialog["is_bot"] = bool(is_bot)
                dialog["last_message_id"] = None
                dialog["last_fetched_utc"] = None
                dialog["last_message_utc"] = None
            elif channel == "email":
                dialog["address"] = address.strip().lower()
                dialog["display_name"] = display_name or address
                dialog["last_paste_utc"] = None
                dialog["last_message_utc"] = None
            elif channel == "linkedin":
                dialog["profile_slug"] = slug.strip()
                dialog["display_name"] = display_name or slug
                dialog["last_paste_utc"] = None
                dialog["last_message_utc"] = None
            self.data["dialogs"][dialog_id] = dialog
            dialog_created = True
        else:
            if display_name:
                dialog["display_name"] = display_name
            if channel == "telegram" and handle and dialog.get("handle") != handle:
                dialog["handle"] = handle
            if channel == "telegram" and is_bot:
                dialog["is_bot"] = True

        contacts = self.data["vacancies"][vacancy_id]["contacts"]
        already = any(c["dialog_id"] == dialog_id for c in contacts)
        contact_added = False
        if not already:
            contacts.append(
                {
                    "dialog_id": dialog_id,
                    "role": role,
                    "linked_at": now_utc_iso()[:10],
                    "linked_by": linked_by,
                }
            )
            contact_added = True

        return {
            "dialog_id": dialog_id,
            "dialog_created": dialog_created,
            "contact_added": contact_added,
        }

    def mark_fetched(self, dialog_id: str, msg_id: int, msg_utc: str | None = None) -> dict:
        dialog = self.data["dialogs"].get(dialog_id)
        if dialog is None:
            raise NotFound(f"dialog {dialog_id} not found")
        if dialog.get("channel") != "telegram":
            raise InvalidArgs("mark-fetched only valid for telegram dialogs")
        dialog["last_message_id"] = int(msg_id)
        dialog["last_fetched_utc"] = now_utc_iso()
        if msg_utc:
            dialog["last_message_utc"] = msg_utc
        return {
            "dialog_id": dialog_id,
            "last_message_id": int(msg_id),
            "last_message_utc": dialog.get("last_message_utc"),
        }

    def mark_pasted(self, dialog_id: str, msg_utc: str | None = None) -> dict:
        dialog = self.data["dialogs"].get(dialog_id)
        if dialog is None:
            raise NotFound(f"dialog {dialog_id} not found")
        if dialog.get("channel") not in ("email", "linkedin"):
            raise InvalidArgs("mark-pasted only valid for email/linkedin dialogs")
        dialog["last_paste_utc"] = now_utc_iso()
        if msg_utc:
            dialog["last_message_utc"] = msg_utc
        return {
            "dialog_id": dialog_id,
            "last_paste_utc": dialog["last_paste_utc"],
            "last_message_utc": dialog.get("last_message_utc"),
        }

    def set_vacancy_active(self, vacancy_id: str, active: bool) -> dict:
        vac = self.data["vacancies"].get(vacancy_id)
        if vac is None:
            raise NotFound(f"vacancy {vacancy_id} not found")
        vac["active"] = bool(active)
        dialogs_deactivated: list[str] = []
        dialogs_reactivated: list[str] = []
        for did, dialog in self.data["dialogs"].items():
            linked = [
                vid
                for vid, v in self.data["vacancies"].items()
                if any(c["dialog_id"] == did for c in v.get("contacts", []))
            ]
            any_active = any(self.data["vacancies"][vid].get("active", True) for vid in linked)
            if linked and not any_active and dialog.get("active", True):
                dialog["active"] = False
                dialogs_deactivated.append(did)
            elif any_active and not dialog.get("active", True):
                dialog["active"] = True
                dialogs_reactivated.append(did)
        return {
            "vacancy_id": vacancy_id,
            "active": bool(active),
            "dialogs_deactivated": dialogs_deactivated,
            "dialogs_reactivated": dialogs_reactivated,
        }

    def rename_handle(self, dialog_id: str, handle: str) -> dict:
        dialog = self.data["dialogs"].get(dialog_id)
        if dialog is None:
            raise NotFound(f"dialog {dialog_id} not found")
        if dialog.get("channel") != "telegram":
            raise InvalidArgs("rename-handle only valid for telegram dialogs")
        old = dialog.get("handle")
        dialog["handle"] = handle
        return {"dialog_id": dialog_id, "old_handle": old, "new_handle": handle}
