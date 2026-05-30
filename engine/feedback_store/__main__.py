from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .schema import (
    CHANNELS,
    InvalidArgs,
    LINKED_BY,
    NotFound,
    ROLES,
    StoreCorruption,
)
from .store import Store

DEFAULT_STORE_PATH = (
    Path(__file__).resolve().parent.parent / "data" / "feedback_store.json"
)


def _print(obj, quiet: bool) -> None:
    if quiet:
        return
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def cmd_list_active_dialogs(store: Store, args) -> None:
    _print(store.list_active_dialogs(args.channel), args.quiet)


def cmd_get_vacancy(store: Store, args) -> None:
    _print(store.get_vacancy(str(args.id)), args.quiet)


def cmd_get_dialog(store: Store, args) -> None:
    _print(store.get_dialog(args.id), args.quiet)


def cmd_find_dialog(store: Store, args) -> None:
    did = store.find_dialog(
        handle=args.handle, address=args.address, slug=args.slug, user_id=args.user_id
    )
    _print({"dialog_id": did}, args.quiet)


def cmd_list_vacancies(store: Store, args) -> None:
    _print(store.list_vacancies(active_only=args.active), args.quiet)


def cmd_add_vacancy(store: Store, args) -> None:
    result = store.add_vacancy(str(args.id))
    store.save()
    _print(result, args.quiet)


def cmd_add_contact(store: Store, args) -> None:
    result = store.add_contact(
        vacancy_id=str(args.vacancy),
        channel=args.channel,
        role=args.role,
        linked_by=args.linked_by,
        user_id=args.user_id,
        handle=args.handle,
        address=args.address,
        slug=args.slug,
        display_name=args.display_name,
        is_bot=args.is_bot,
    )
    store.save()
    _print(result, args.quiet)


def cmd_mark_fetched(store: Store, args) -> None:
    result = store.mark_fetched(args.dialog_id, args.msg_id, msg_utc=args.msg_utc)
    store.save()
    _print(result, args.quiet)


def cmd_mark_pasted(store: Store, args) -> None:
    result = store.mark_pasted(args.dialog_id, msg_utc=args.msg_utc)
    store.save()
    _print(result, args.quiet)


def cmd_set_vacancy_active(store: Store, args) -> None:
    active = {"true": True, "false": False}[args.active]
    result = store.set_vacancy_active(str(args.id), active)
    store.save()
    _print(result, args.quiet)


def cmd_rename_handle(store: Store, args) -> None:
    result = store.rename_handle(args.dialog_id, args.handle)
    store.save()
    _print(result, args.quiet)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="feedback_store")
    p.add_argument("--store-path", default=str(DEFAULT_STORE_PATH))
    p.add_argument("--quiet", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("list-active-dialogs")
    sp.add_argument("--channel", choices=CHANNELS, required=True)
    sp.set_defaults(func=cmd_list_active_dialogs)

    sp = sub.add_parser("get-vacancy")
    sp.add_argument("id")
    sp.set_defaults(func=cmd_get_vacancy)

    sp = sub.add_parser("get-dialog")
    sp.add_argument("id")
    sp.set_defaults(func=cmd_get_dialog)

    sp = sub.add_parser("find-dialog")
    sp.add_argument("--handle")
    sp.add_argument("--address")
    sp.add_argument("--slug")
    sp.add_argument("--user-id", type=int)
    sp.set_defaults(func=cmd_find_dialog)

    sp = sub.add_parser("list-vacancies")
    sp.add_argument("--active", action="store_true")
    sp.set_defaults(func=cmd_list_vacancies)

    sp = sub.add_parser("add-vacancy")
    sp.add_argument("--id", required=True)
    sp.set_defaults(func=cmd_add_vacancy)

    sp = sub.add_parser("add-contact")
    sp.add_argument("--vacancy", required=True)
    sp.add_argument("--channel", choices=CHANNELS, required=True)
    sp.add_argument("--user-id", type=int)
    sp.add_argument("--handle")
    sp.add_argument("--address")
    sp.add_argument("--slug")
    sp.add_argument("--display-name")
    sp.add_argument("--is-bot", action="store_true")
    sp.add_argument("--role", choices=ROLES, required=True)
    sp.add_argument("--linked-by", choices=LINKED_BY, required=True)
    sp.set_defaults(func=cmd_add_contact)

    sp = sub.add_parser("mark-fetched")
    sp.add_argument("--dialog-id", required=True)
    sp.add_argument("--msg-id", type=int, required=True)
    sp.add_argument("--msg-utc", help="ISO timestamp of the latest message (UTC)")
    sp.set_defaults(func=cmd_mark_fetched)

    sp = sub.add_parser("mark-pasted")
    sp.add_argument("--dialog-id", required=True)
    sp.add_argument("--msg-utc", help="ISO timestamp of the latest message (UTC)")
    sp.set_defaults(func=cmd_mark_pasted)

    sp = sub.add_parser("set-vacancy-active")
    sp.add_argument("--id", required=True)
    sp.add_argument("--active", choices=["true", "false"], required=True)
    sp.set_defaults(func=cmd_set_vacancy_active)

    sp = sub.add_parser("rename-handle")
    sp.add_argument("--dialog-id", required=True)
    sp.add_argument("--handle", required=True)
    sp.set_defaults(func=cmd_rename_handle)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    store = Store(args.store_path)
    try:
        args.func(store, args)
    except NotFound as e:
        print(str(e), file=sys.stderr)
        return 1
    except InvalidArgs as e:
        print(str(e), file=sys.stderr)
        return 2
    except StoreCorruption as e:
        print(str(e), file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
