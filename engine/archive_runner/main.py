"""
Archive runner.

Архивирует вакансии: переносит строки CSV → vacancies_archive.csv и папки
items/{id} ... → items_archive/{id} .... feedback_store.json НЕ трогает.

Правило: today - last_activity > THRESHOLD_DAYS И статус ≠ "назначено интервью".

last_activity = МАКСИМУМ из двух дат:
  (1) max(last_message_utc) по всем диалогам контактов вакансии в feedback_store.json
  (2) "Дата добавления" из CSV
Берётся более свежая дата. Это защищает и свеже-добавленные вакансии,
привязанные к старым диалогам, и старые вакансии с активной перепиской.
Если ни одной даты нет — вакансия остаётся в активной CSV.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import sys
from datetime import date, datetime, timezone
from pathlib import Path

THRESHOLD_DAYS = 30
NEVER_ARCHIVE_STATUSES = {"назначено интервью"}

BASE_DIR = Path(__file__).resolve().parent.parent           # engine/
PROJECT_ROOT = BASE_DIR.parent                              # hr/
STORE_PATH = BASE_DIR / "data" / "feedback_store.json"
VAC_DIR = PROJECT_ROOT / "vacancies"
CSV_PATH = VAC_DIR / "vacancies.csv"
ARCHIVE_CSV_PATH = VAC_DIR / "vacancies_archive.csv"
ITEMS_DIR = VAC_DIR / "items"
ITEMS_ARCHIVE_DIR = VAC_DIR / "items_archive"


def load_store_vac_to_msg_utc() -> dict[str, str]:
    """vacancy_id (str) → max last_message_utc (ISO) по контактам этой вакансии. Без записи → нет ключа."""
    if not STORE_PATH.exists():
        return {}
    with STORE_PATH.open("r", encoding="utf-8") as f:
        data = json.load(f)
    dialogs = data.get("dialogs", {})
    result: dict[str, str] = {}
    for vid, vac in data.get("vacancies", {}).items():
        utcs = []
        for c in vac.get("contacts", []):
            did = c.get("dialog_id")
            d = dialogs.get(did) if did else None
            if d:
                u = d.get("last_message_utc")
                if u:
                    utcs.append(u)
        if utcs:
            result[str(vid)] = max(utcs)
    return result


def parse_iso_to_date(value: str) -> date | None:
    """Принимает 'YYYY-MM-DD' или ISO timestamp 'YYYY-MM-DDTHH:MM:SSZ'."""
    if not value:
        return None
    try:
        if "T" in value:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
        return date.fromisoformat(value)
    except ValueError:
        return None


def read_csv(path: Path) -> tuple[list[str], list[list[str]]]:
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        rows = list(reader)
    if not rows:
        return [], []
    return rows[0], rows[1:]


def write_csv_atomic(path: Path, header: list[str], rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def find_item_folder(vacancy_id: str) -> Path | None:
    """Glob items/{id} * — должен быть ровно один матч (или ни одного, если папка не создавалась)."""
    matches = list(ITEMS_DIR.glob(f"{vacancy_id} *"))
    if not matches:
        return None
    if len(matches) > 1:
        print(f"WARN: vacancy #{vacancy_id}: найдено {len(matches)} папок, использую первую: {matches[0].name}",
              file=sys.stderr)
    return matches[0]


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(prog="archive_runner")
    parser.add_argument("--dry-run", action="store_true",
                        help="Show what would be archived but don't move anything")
    parser.add_argument("--threshold-days", type=int, default=THRESHOLD_DAYS)
    args = parser.parse_args()
    threshold = args.threshold_days

    if not CSV_PATH.exists():
        print(f"ERROR: {CSV_PATH} не найден", file=sys.stderr)
        return 1

    today = datetime.now(timezone.utc).date()
    vac_msg_utc = load_store_vac_to_msg_utc()

    header, rows = read_csv(CSV_PATH)
    if not header:
        print("ERROR: CSV пустой", file=sys.stderr)
        return 1

    # Ожидаемые колонки: id, Роль, Компания, Зарплата, Формат, Совпадение, Статус, Вакансия, Дата добавления, язык
    try:
        IDX_ID = header.index("id")
        IDX_ROLE = header.index("Роль")
        IDX_COMPANY = header.index("Компания")
        IDX_STATUS = header.index("Статус")
        IDX_DATE_ADDED = header.index("Дата добавления")
    except ValueError as e:
        print(f"ERROR: CSV header mismatch — {e}", file=sys.stderr)
        return 1

    kept_rows: list[list[str]] = []
    to_archive: list[tuple[list[str], date, str]] = []  # (row, last_activity, source: 'msg'|'added')
    skipped_interview: list[list[str]] = []

    for row in rows:
        if len(row) < len(header):
            row = row + [""] * (len(header) - len(row))
        vid = row[IDX_ID].strip()
        status = row[IDX_STATUS].strip()

        if status in NEVER_ARCHIVE_STATUSES:
            kept_rows.append(row)
            skipped_interview.append(row)
            continue

        msg_utc = vac_msg_utc.get(vid)
        msg_date = parse_iso_to_date(msg_utc) if msg_utc else None
        add_date = parse_iso_to_date(row[IDX_DATE_ADDED].strip())

        # last_activity = САМАЯ ПОЗДНЯЯ из двух дат. Так свежая вакансия,
        # привязанная к старому диалогу, не уходит в архив моментально;
        # старая вакансия с активной перепиской — тоже не уходит.
        candidates: list[tuple[date, str]] = []
        if msg_date:
            candidates.append((msg_date, "msg"))
        if add_date:
            candidates.append((add_date, "added"))

        if not candidates:
            # ни даты сообщений, ни даты добавления — оставляем в основной CSV
            kept_rows.append(row)
            continue

        last_activity, source = max(candidates, key=lambda x: x[0])

        age_days = (today - last_activity).days
        if age_days > threshold:
            to_archive.append((row, last_activity, source))
        else:
            kept_rows.append(row)

    if not to_archive:
        print("Нечего архивировать.")
        print(f"Активных вакансий: {len(rows)} (включая {len(skipped_interview)} 'назначено интервью')")
        print(f"SUMMARY: archived=0 kept={len(rows)} dry_run={int(args.dry_run)}")
        return 0

    moved_folders = 0
    folder_errors: list[str] = []
    archive_rows: list[list[str]] = []

    if not args.dry_run:
        # --- Перенос папок ---
        ITEMS_ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
        for row, _, _ in to_archive:
            vid = row[IDX_ID].strip()
            src = find_item_folder(vid)
            if src is None:
                continue  # папки нет — норм, бывает у rejected/чистого "новая"
            dst = ITEMS_ARCHIVE_DIR / src.name
            if dst.exists():
                folder_errors.append(f"#{vid}: {dst} уже существует, папка не перенесена")
                continue
            try:
                shutil.move(str(src), str(dst))
                moved_folders += 1
            except OSError as e:
                folder_errors.append(f"#{vid}: {e}")

        # --- Архивная CSV (append) ---
        if ARCHIVE_CSV_PATH.exists():
            arch_header, archive_rows = read_csv(ARCHIVE_CSV_PATH)
            if arch_header != header:
                print(f"ERROR: шапка {ARCHIVE_CSV_PATH} не совпадает с {CSV_PATH}", file=sys.stderr)
                return 1
        for row, _, _ in to_archive:
            archive_rows.append(row)

        write_csv_atomic(ARCHIVE_CSV_PATH, header, archive_rows)
        write_csv_atomic(CSV_PATH, header, kept_rows)

    # --- Отчёт ---
    mode = "DRY-RUN" if args.dry_run else "APPLIED"
    print(f"=== /archive-vacancies [{mode}] — {today.isoformat()} ===")
    print(f"Порог: {threshold} дней. Архивируется всё кроме статуса 'назначено интервью'.\n")

    print(f"Архивировано: {len(to_archive)} вакансий")
    for row, last_activity, source in to_archive:
        vid = row[IDX_ID]
        role = row[IDX_ROLE]
        company = row[IDX_COMPANY] or "—"
        status = row[IDX_STATUS]
        age = (today - last_activity).days
        src_note = "посл. сообщение" if source == "msg" else "дата добавления"
        print(f"  #{vid:>4} [{status:>20}] {role[:35]:<35} {company[:25]:<25}  {age}d ({src_note})")

    if skipped_interview:
        print(f"\nПропущено (назначено интервью): {len(skipped_interview)}")
        for row in skipped_interview:
            print(f"  #{row[IDX_ID]:>4} {row[IDX_ROLE][:40]} {row[IDX_COMPANY]}")

    if args.dry_run:
        print(f"\n[DRY-RUN] Будет перенесено {len(to_archive)} строк в vacancies_archive.csv "
              f"и {sum(1 for r,_,_ in to_archive if find_item_folder(r[IDX_ID].strip()))} папок в items_archive/.")
        print("Чтобы применить — запусти без --dry-run.")
    else:
        print(f"\nCSV: {len(rows)} → {len(kept_rows)} строк в основной, +{len(to_archive)} в архив "
              f"(всего в архиве: {len(archive_rows)})")
        print(f"Папки items → items_archive: {moved_folders} перенесено")
        if folder_errors:
            print(f"\nОшибки при переносе папок ({len(folder_errors)}):")
            for err in folder_errors:
                print(f"  - {err}")
        print("feedback_store.json: не тронут.")
    print(f"\nSUMMARY: archived={len(to_archive)} kept={len(kept_rows)} folders_moved={moved_folders}"
          f" folder_errors={len(folder_errors)} dry_run={int(args.dry_run)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
