"""Применяет решения accept/reject к JSON-логам парсера (parsing result).

Использование:
    python update_json_log.py <updates.json>

updates.json — это UTF-8 массив операций:
    [
      {"date": "2026-05-19", "url": "https://...", "status": "accepted", "id": 72},
      {"date": "2026-05-19", "url": "https://...", "status": "rejected", "reason": "score < 75%"}
    ]

Операции группируются по дате; каждый дневной лог открывается и перезаписывается один раз.
Скрипт вызывается скиллом /hr-collect вместо генерации временного скрипта
на каждом прогоне (кириллические пути ломают PowerShell heredoc -> Python stdin).
"""

import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PARSING_DIR = ROOT / "vacancies" / "parsing result"


def main() -> int:
    if len(sys.argv) != 2:
        print("Использование: python update_json_log.py <updates.json>", file=sys.stderr)
        return 2

    updates_path = Path(sys.argv[1])
    if not updates_path.exists():
        print(f"Файл с обновлениями не найден: {updates_path}", file=sys.stderr)
        return 2

    updates = json.loads(updates_path.read_text(encoding="utf-8"))

    by_date: dict[str, list[dict]] = defaultdict(list)
    for op in updates:
        by_date[op["date"]].append(op)

    total_applied = 0
    total_missed = 0

    for date, ops in by_date.items():
        log_path = PARSING_DIR / f"{date}.json"
        if not log_path.exists():
            print(f"ВНИМАНИЕ: лог за дату {date} не найден: {log_path}", file=sys.stderr)
            total_missed += len(ops)
            continue

        log = json.loads(log_path.read_text(encoding="utf-8"))
        url_to_idx = {rec.get("url"): i for i, rec in enumerate(log)}

        for op in ops:
            idx = url_to_idx.get(op["url"])
            if idx is None:
                print(f"ВНИМАНИЕ: url не найден в {date}.json: {op['url']}", file=sys.stderr)
                total_missed += 1
                continue

            rec = log[idx]
            status = op["status"]
            rec["status"] = status
            if status == "accepted":
                rec["id"] = op["id"]
                rec["reason"] = None
            elif status == "rejected":
                rec["id"] = None
                rec["reason"] = op["reason"]
            else:
                print(f"ВНИМАНИЕ: неизвестный статус {status!r} для {op['url']}", file=sys.stderr)
                total_missed += 1
                continue
            total_applied += 1

        log_path.write_text(
            json.dumps(log, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    print(f"Применено: {total_applied}, пропущено: {total_missed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
