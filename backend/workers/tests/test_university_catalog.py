"""Справочник вузов из панели мониторинга: названия, файл в репозитории, загрузка в базу."""

import csv
import shutil
from pathlib import Path
from typing import Any

import psycopg
import pytest
from olymp_db.session import psycopg_dsn
from olymp_workers import monitoring as mon
from olymp_workers import monitoring_universities as mu
from olymp_workers.university_catalog import (
    CATALOG_CSV,
    FIELDS,
    CatalogError,
    check_rows,
    load_catalog,
    read_rows,
)

DATA = Path(__file__).resolve().parents[3] / "data"
FORM = "Федеральное государственное бюджетное образовательное учреждение высшего образования"


def test_head_name_drops_legal_form_and_quotes() -> None:
    assert mu.head_name(f"{FORM} «Смоленский государственный институт искусств»") == (
        "Смоленский государственный институт искусств"
    )
    assert mu.head_name(f'{FORM} "Алтайский государственный университет"') == (
        "Алтайский государственный университет"
    )
    # кавычки внутри названия уходят вместе с внешними
    assert mu.head_name(
        f"{FORM} «Балтийский технический университет «ВОЕНМЕХ» им. Д.Ф. Устинова»"
    ) == ("Балтийский технический университет ВОЕНМЕХ им. Д.Ф. Устинова")
    # без кавычек: форма и ведомство в хвосте не нужны
    assert mu.head_name(
        "Федеральное государственное автономное образовательное учреждение высшего образования "
        "Первый Московский государственный медицинский университет имени И.М. Сеченова "
        "Министерства здравоохранения Российской Федерации"
    ) == ("Первый Московский государственный медицинский университет имени И.М. Сеченова")


def test_head_name_fixes_initials() -> None:
    assert mu.head_name(
        f"{FORM} «Астраханский государственный университет имени В.Н.Татищева»"
    ) == ("Астраханский государственный университет имени В.Н. Татищева")
    assert mu.head_name(
        f"{FORM} «Российский государственный педагогический университет им. А. И. Герцена»"
    ) == ("Российский государственный педагогический университет им. А.И. Герцена")


@pytest.mark.parametrize(
    ("official", "part"),
    [
        (
            'Бийский технологический институт (филиал) федерального государственного бюджетного образовательного учреждения высшего образования "Алтайский государственный технический университет"',
            "Бийский технологический институт",
        ),
        (
            'Липецкий филиал федерального государственного бюджетного образовательного учреждения высшего образования "РАНХиГС"',
            "Липецкий филиал",
        ),
        (
            "Нижегородский институт управления – филиал федерального государственного бюджетного образовательного учреждения высшего образования «РАНХиГС»",
            "Нижегородский институт управления",
        ),
        (
            'Рубцовский индустриальный институт(филиал) ФГБОУ ВО " Алтайский государственный технический университет"',
            "Рубцовский индустриальный институт",
        ),
        (
            'Филиал федерального государственного бюджетного образовательного учреждения высшего образования "Удмуртский государственный университет" в городе Воткинске',
            "Филиал в г. Воткинске",
        ),
        ("БИРСКИЙ ФИЛИАЛ", "Бирский филиал"),
    ],
)
def test_branch_part(official: str, part: str) -> None:
    assert mu.branch_part(official) == part


def panel_row(
    vuz: int, name: str, region: str, *, head: int = 0, year: int = 2024
) -> dict[str, Any]:
    return {
        "ID": vuz,
        "VUZ_name": name,
        "region": region,
        "year": year,
        "filial": 1 if head else 0,
        "headID": head,
    }


def test_build_rows_takes_last_year_and_links_branch_to_head() -> None:
    panel = [
        panel_row(1, f"{FORM} «Томский государственный университет»", "Томская область", year=2022),
        panel_row(1, f"{FORM} «Томский государственный университет»", "Томская область"),
        panel_row(
            2, f"{FORM} «Смоленский государственный институт искусств»", "Смоленская область"
        ),
        panel_row(
            3,
            'Северский институт (филиал) федерального государственного бюджетного образовательного учреждения высшего образования "Томский государственный университет"',
            "Томская область",
            head=1,
        ),
    ]
    mapping = [{"university": "ТГУ (в базе)", "ids": [1], "kind": "head"}]
    rows = {r["panel_id"]: r for r in mu.build_rows(panel, mapping)}
    assert len(rows) == 3
    assert rows[1]["our_university"] == "ТГУ (в базе)"
    assert rows[1]["city"] == "Томск"
    assert rows[2]["name"] == "Смоленский государственный институт искусств"
    assert rows[2]["city"] == "Смоленск"
    # филиал вуза базы называется по нашему названию вуза
    assert rows[3]["name"] == "ТГУ (в базе) — Северский институт"
    assert (rows[3]["kind"], rows[3]["head_panel_id"]) == ("filial", 1)
    assert rows[3]["our_university"] == ""


def test_build_rows_needs_panel_ids_of_mapping() -> None:
    panel = [panel_row(1, f"{FORM} «Вуз»", "Москва")]
    with pytest.raises(CatalogError):
        mu.build_rows(panel, [{"university": "Вуз", "ids": [999], "kind": "head"}])


def test_check_rows_rejects_same_name_and_unknown_head() -> None:
    def make(panel_id: int, name: str, kind: str = "head", head: str = "") -> dict[str, Any]:
        return dict.fromkeys(FIELDS, "") | {
            "panel_id": panel_id,
            "name": name,
            "kind": kind,
            "head_panel_id": head,
        }

    check_rows([make(1, "Вуз"), make(2, "Вуз — филиал", "filial", "1")])
    with pytest.raises(CatalogError, match="одно название"):
        check_rows([make(1, "Вуз"), make(2, "вуз")])
    with pytest.raises(CatalogError, match="головного вуза нет"):
        check_rows([make(2, "Вуз — филиал", "filial", "1")])
    with pytest.raises(CatalogError, match="не согласованы"):
        check_rows([make(1, "Вуз", "head", "5")])


# ---------------------------------------------------------------- файл в репозитории


def test_committed_catalog_covers_the_whole_panel_and_our_mapping() -> None:
    rows = read_rows(DATA / CATALOG_CSV)
    assert [r["kind"] for r in rows].count("head") == 501
    assert [r["kind"] for r in rows].count("filial") == 137
    assert all(r["name"] and r["region"] for r in rows)
    mapping = mon.load_mapping(DATA / "monitoring" / "universities.csv")
    linked = {int(r["panel_id"]): r["our_university"] for r in rows if r["our_university"]}
    # каждый ID панели из связки с нашими вузами указывает на тот же вуз
    expected = {i: m["university"] for m in mapping for i in m["ids"]}
    assert linked == expected
    # организации, уже заведённые в базу, не создаются заново под другим названием
    ours = {m["university"] for m in mapping}
    new_names = {r["name"] for r in rows if not r["our_university"]}
    assert new_names.isdisjoint(ours)
    assert len(new_names) == 638 - len(expected)


def test_committed_catalog_names_are_short_and_clean() -> None:
    rows = read_rows(DATA / CATALOG_CSV)
    ours = sorted({r["our_university"] for r in rows if r["our_university"]}, key=len, reverse=True)
    for r in rows:
        # название вуза базы (там бывают кавычки: «МЭИ») оставляем как есть
        own = next((r["name"].replace(o, "") for o in ours if o in r["name"]), r["name"])
        assert not any(q in own for q in '«»"'), r["name"]
        assert "учреждение" not in r["name"].lower(), r["name"]
        assert "Министерства" not in r["name"], r["name"]
        assert r["name"] == " ".join(r["name"].split())
    names = {r["panel_id"]: r["name"] for r in rows}
    assert names["110395"] == "Смоленский государственный институт искусств"
    assert names["294"] == "Национальный исследовательский Томский государственный университет"
    # филиалы называются по головному вузу
    filials = [r for r in rows if r["kind"] == "filial" and not r["our_university"]]
    heads = {r["panel_id"]: r for r in rows}
    assert filials
    for r in filials:
        head = heads[r["head_panel_id"]]
        assert r["name"].split(" — ")[0] in (
            head["name"],
            head["our_university"],
            head["short_name"],
            head["name"].rsplit(" (", 1)[0],
        ), r["name"]


# ---------------------------------------------------------------- загрузка в базу


def test_catalog_adds_universities_without_tables(built_database_url: str) -> None:
    with psycopg.connect(psycopg_dsn(built_database_url)) as conn:
        total, added = conn.execute(
            "SELECT count(*), count(*) FILTER (WHERE source = 'monitoring') FROM universities"
        ).fetchone()
        stray = conn.execute(
            """SELECT count(*) FROM universities u WHERE u.source = 'monitoring'
               AND (EXISTS (SELECT 1 FROM programs p WHERE p.university_id = u.id)
                    OR u.panel_id IS NULL OR u.region = '' OR u.docs_url <> '')"""
        ).fetchone()[0]
        # вузы базы остались прежними и идут первыми: у вузов из справочника id больше
        first_new = conn.execute(
            "SELECT min(id) FROM universities WHERE source = 'monitoring'"
        ).fetchone()[0]
        last_old = conn.execute(
            "SELECT max(id) FROM universities WHERE source = 'benefits'"
        ).fetchone()[0]
        duplicate_panel = conn.execute(
            "SELECT count(*) - count(DISTINCT panel_id) FROM universities WHERE panel_id IS NOT NULL"
        ).fetchone()[0]
    assert (total, added) == (635, 589)
    assert stray == 0
    assert last_old < first_new
    assert duplicate_panel == 0


def test_catalog_does_not_add_benefits(built_database_url: str) -> None:
    with psycopg.connect(psycopg_dsn(built_database_url)) as conn:
        rows = conn.execute(
            """SELECT count(*) FROM benefits b JOIN programs p ON p.id = b.program_id
               JOIN universities u ON u.id = p.university_id WHERE u.source = 'monitoring'"""
        ).fetchone()[0]
    assert rows == 0


def test_catalog_links_branches_to_heads(built_database_url: str) -> None:
    with psycopg.connect(psycopg_dsn(built_database_url)) as conn:
        pairs = dict(
            conn.execute(
                """SELECT b.name, h.name FROM universities b JOIN universities h ON h.id = b.head_id"""
            ).fetchall()
        )
        linked_new = conn.execute(
            "SELECT count(*) FROM universities WHERE source = 'monitoring' AND head_id IS NOT NULL"
        ).fetchone()[0]
    # филиалы вузов базы — по связке с панелью
    assert pairs["НИУ ВШЭ — Пермь"] == "НИУ ВШЭ (Москва)"
    # новый филиал — к головному вузу, который тоже новый
    assert pairs["ВлГУ — Муромский институт"].startswith("Владимирский государственный университет")
    assert len(pairs) == 129
    assert linked_new == 124  # все новые филиалы панели привязаны к головному вузу


def copy_catalog(tmp_path: Path) -> Path:
    data = tmp_path / "data"
    (data / "monitoring").mkdir(parents=True)
    shutil.copy(DATA / CATALOG_CSV, data / CATALOG_CSV)
    return data


def test_catalog_without_file_loads_nothing(built_database_url: str, tmp_path: Path) -> None:
    with psycopg.connect(psycopg_dsn(built_database_url)) as conn:
        assert load_catalog(conn, tmp_path) == {"rows": 0, "added": 0, "linked": 0, "branches": 0}


def test_catalog_with_unknown_university_is_an_error(
    built_database_url: str, tmp_path: Path
) -> None:
    data = copy_catalog(tmp_path)
    path = data / CATALOG_CSV
    path.write_text(
        path.read_text(encoding="utf-8").replace(",МФТИ", ",Несуществующий вуз", 1), "utf-8"
    )
    with psycopg.connect(psycopg_dsn(built_database_url)) as conn:
        with pytest.raises(CatalogError, match="Несуществующий вуз"):
            load_catalog(conn, data)
        conn.rollback()


def test_catalog_same_name_is_not_added_twice(built_database_url: str, tmp_path: Path) -> None:
    """Вуз с названием, которое уже есть в базе, не заводится второй раз, даже если связки нет."""
    data = copy_catalog(tmp_path)
    path = data / CATALOG_CSV
    with path.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    first_new = next(r for r in rows if not r["our_university"])
    first_new["name"] = "мфти"
    first_new["short_name"] = "мфти"
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    with psycopg.connect(psycopg_dsn(built_database_url)) as conn:
        before = conn.execute("SELECT count(*) FROM universities").fetchone()[0]
        conn.execute("DELETE FROM universities WHERE source = 'monitoring'")
        result = load_catalog(conn, data)
        after = conn.execute("SELECT count(*) FROM universities").fetchone()[0]
        conn.rollback()  # общая база тестов остаётся нетронутой
    assert result["added"] == 589 - 1
    assert after == before - 1
