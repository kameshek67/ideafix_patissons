"""Справочник вузов из панели мониторинга: data/monitoring/universities_all.csv.

Файл строит monitoring_universities.py. Здесь его читает и загружает olymp-ingest в той же
транзакции, что и остальная сборка: вузы, которых ещё нет в базе, заводятся как «вузы без таблицы
льгот» (source = 'monitoring'), у вузов базы только проставляются ID панели и головной вуз.
Новых строк льгот загрузка не добавляет.
"""

import csv
from collections import Counter
from pathlib import Path
from typing import Any

import psycopg
from olymp_domain.textutils import squash

CATALOG_CSV = "monitoring/universities_all.csv"
FIELDS = (
    "panel_id",
    "name",
    "short_name",
    "region",
    "city",
    "kind",
    "head_panel_id",
    "our_university",
)
KINDS = ("head", "filial")
SOURCE = "monitoring"


class CatalogError(ValueError):
    """Справочник не читается или не согласуется с базой."""


def region_group(region: str) -> str:
    """Укрупнённый фильтр для фронта: Москва / Санкт-Петербург / Регионы."""
    r = " ".join(region.split())
    if "Москва" in r and "область" not in r.lower():
        return "Москва"
    if "Петербург" in r:
        return "Санкт-Петербург"
    return "Регионы"


def check_rows(rows: list[dict[str, Any]], label: str = "universities_all.csv") -> None:
    """ID и названия новых вузов уникальны (в базе name — уникальный ключ), филиал ссылается на вуз."""
    ids = [int(r["panel_id"]) for r in rows]
    if len(set(ids)) != len(ids):
        raise CatalogError(f"{label}: повтор ID панели")
    seen: dict[str, int] = {}
    for r in rows:
        if r["kind"] not in KINDS:
            raise CatalogError(f"{label}: вид «{r['kind']}» у {r['panel_id']}")
        if not str(r["name"]).strip():
            raise CatalogError(f"{label}: у {r['panel_id']} нет названия")
        if (r["kind"] == "filial") != bool(str(r["head_panel_id"])):
            raise CatalogError(f"{label}: {r['panel_id']} — вид и головной вуз не согласованы")
        if r["our_university"]:
            continue
        key = squash(r["name"])
        if key in seen:
            raise CatalogError(f"{label}: одно название у {seen[key]} и {r['panel_id']}")
        seen[key] = int(r["panel_id"])
    head_ids = {int(r["panel_id"]) for r in rows if r["kind"] == "head"}
    for r in rows:
        if r["head_panel_id"] and int(r["head_panel_id"]) not in head_ids:
            raise CatalogError(f"{label}: у {r['panel_id']} головного вуза нет в справочнике")


def write_rows(rows: list[dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def read_rows(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise CatalogError(f"{path.name}: колонки {reader.fieldnames}, нужны {FIELDS}")
        rows = list(reader)
    check_rows(rows, path.name)
    return rows


def load_catalog(conn: psycopg.Connection[Any], data_dir: Path) -> dict[str, int]:
    """Заводит вузы из справочника. Нет файла — ничего не грузим (панель необязательна)."""
    path = data_dir / CATALOG_CSV
    if not path.exists():
        return {"rows": 0, "added": 0, "linked": 0, "branches": 0}
    rows = read_rows(path)
    by_name: dict[str, int] = {}
    by_key: dict[str, int] = {}
    for uid, name in conn.execute("SELECT id, name FROM universities").fetchall():
        by_name[name] = uid
        by_key[squash(name)] = uid

    uni_of: dict[int, int] = {}  # ID панели -> вуз в базе
    rows_of: Counter[int] = Counter()
    added = 0
    # головные раньше филиалов: id новых вузов идут по ID панели, а головной вуз нужен филиалу
    for r in sorted(rows, key=lambda r: (r["kind"] != "head", int(r["panel_id"]))):
        panel_id = int(r["panel_id"])
        if r["our_university"]:
            if r["our_university"] not in by_name:
                raise CatalogError(f"{CATALOG_CSV}: вуза «{r['our_university']}» нет в базе")
            uid = by_name[r["our_university"]]
        elif squash(r["name"]) in by_key:
            uid = by_key[squash(r["name"])]  # то же название, что у вуза базы: дубль не заводим
        else:
            region = r["region"].strip()
            head = uni_of.get(int(r["head_panel_id"])) if r["head_panel_id"] else None
            uid = int(
                conn.execute(
                    """INSERT INTO universities
                         (name, short_name, region, city, note, region_group, source, head_id)
                       VALUES (%s, %s, %s, %s, '', %s, %s, %s) RETURNING id""",
                    (
                        r["name"],
                        r["short_name"] or r["name"],
                        region,
                        r["city"],
                        region_group(region),
                        SOURCE,
                        head,
                    ),
                ).fetchone()[0]  # type: ignore[index]
            )
            by_key[squash(r["name"])] = uid
            added += 1
        uni_of[panel_id] = uid
        rows_of[uid] += 1

    for r in rows:
        uid = uni_of[int(r["panel_id"])]
        # ID панели — только если организация одна на вуз базы (у «НИЯУ МИФИ — филиалы» их несколько)
        if rows_of[uid] == 1:
            conn.execute(
                "UPDATE universities SET panel_id = %s WHERE id = %s", (int(r["panel_id"]), uid)
            )
        if r["head_panel_id"]:
            head = uni_of[int(r["head_panel_id"])]
            if head != uid:
                conn.execute(
                    "UPDATE universities SET head_id = %s WHERE id = %s AND head_id IS NULL",
                    (head, uid),
                )
    branches = sum(1 for r in rows if r["head_panel_id"])
    return {"rows": len(rows), "added": added, "linked": len(rows) - added, "branches": branches}
