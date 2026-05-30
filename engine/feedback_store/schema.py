from __future__ import annotations

from datetime import datetime, timezone

CHANNELS = ("telegram", "email", "linkedin")

ROLES = (
    "original_from_post",
    "recruiter",
    "hiring_manager",
    "team_member",
    "bot",
)

LINKED_BY = ("hr-collect", "add-vacancy", "feedback-update", "manual")


class StoreError(Exception):
    pass


class NotFound(StoreError):
    pass


class InvalidArgs(StoreError):
    pass


class StoreCorruption(StoreError):
    pass


def now_utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def compose_dialog_id(channel: str, *, user_id=None, address=None, slug=None) -> str:
    if channel == "telegram":
        if user_id is None:
            raise InvalidArgs("telegram channel requires --user-id")
        return str(int(user_id))
    if channel == "email":
        if not address:
            raise InvalidArgs("email channel requires --address")
        return f"email:{address.strip().lower()}"
    if channel == "linkedin":
        if not slug:
            raise InvalidArgs("linkedin channel requires --slug")
        return f"linkedin:{slug.strip()}"
    raise InvalidArgs(f"unknown channel: {channel}")


def parse_dialog_id(dialog_id: str) -> tuple[str, str]:
    """Return (channel, key) — key is user_id for tg, address for email, slug for linkedin."""
    if dialog_id.startswith("email:"):
        return "email", dialog_id[len("email:"):]
    if dialog_id.startswith("linkedin:"):
        return "linkedin", dialog_id[len("linkedin:"):]
    if dialog_id.isdigit():
        return "telegram", dialog_id
    raise InvalidArgs(f"malformed dialog_id: {dialog_id}")


def validate_role(role: str) -> None:
    if role not in ROLES:
        raise InvalidArgs(f"role must be one of {ROLES}, got {role!r}")


def validate_channel(channel: str) -> None:
    if channel not in CHANNELS:
        raise InvalidArgs(f"channel must be one of {CHANNELS}, got {channel!r}")


def validate_linked_by(value: str) -> None:
    if value not in LINKED_BY:
        raise InvalidArgs(f"linked_by must be one of {LINKED_BY}, got {value!r}")
