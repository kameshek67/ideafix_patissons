"""«Мои дипломы» на базе из настоящего XLSX: подбор льгот, вход через MAX, хранение дипломов."""

import json
import time
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote, urlencode

import httpx
import pytest
from olymp_api.main import create_app
from olymp_api.max_auth import InitDataError, sign, validate_init_data
from olymp_api.settings import Settings
from olymp_db.models import DATA_TABLES

TOKEN = "test-bot-token"


def init_data(user_id: int, *, token: str = TOKEN, auth_date: int | None = None) -> str:
    params = {
        "auth_date": str(int(time.time()) if auth_date is None else auth_date),
        "chat": json.dumps({"id": 1, "type": "DIALOG"}),
        "query_id": "4c0ab423-342b-4e45-aea4-2747dbc500cd",
        "user": json.dumps(
            {
                "id": user_id,
                "first_name": "Маша",
                "last_name": "Иванова",
                "username": None,
                "language_code": "ru",
                "photo_url": None,
            },
            ensure_ascii=False,
        ),
    }
    params["hash"] = sign(params, token)
    return urlencode(params, quote_via=quote)


@pytest.fixture
async def max_client(built_database_url: str) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(
        Settings(
            _env_file=None,
            database_url=built_database_url,
            rate_limit_requests=0,
            max_bot_token=TOKEN,
            max_bot_name="olymp_bot",
        )
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    await app.state.engine.dispose()


async def form(client: httpx.AsyncClient, q: str) -> dict[str, Any]:
    olympiad = (await client.get("/v1/olympiads", params={"q": q, "limit": 1})).json()["items"][0]
    response = await client.get(f"/v1/achievements/olympiads/{olympiad['id']}")
    assert response.status_code == 200
    data: dict[str, Any] = response.json()
    return data


def spec(data: dict[str, Any], profile: str | None, rest: str) -> str:
    key = next(p["key"] for p in data["profiles"] if p["name"] == profile) if profile else "-"
    return f"{data['olympiad']['key']}.{key}.{rest}"


async def match(client: httpx.AsyncClient, *diplomas: str, **params: Any) -> dict[str, Any]:
    response = await client.get(
        "/v1/achievements/match", params={"diploma": list(diplomas), **params}
    )
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


# ---------------------------------------------------------------- форма диплома


async def test_diploma_form_profiles(client: httpx.AsyncClient) -> None:
    hse = await form(client, "вышка")
    assert hse["olympiad"]["short_name"] == "«Высшая проба»"
    assert hse["olympiad"]["key"].endswith("высшаяпроба")
    assert "математика" in [p["name"] for p in hse["profiles"]]

    vsosh = await form(client, "всош")
    names = [p["name"] for p in vsosh["profiles"]]
    assert "математика" in names and "английский язык" in names
    # обрывки разбора таблиц в форму не попадают
    assert "баллов" not in names and "профили: нет" not in names
    assert (await client.get("/v1/achievements/olympiads/999999")).status_code == 404


async def test_diploma_form_and_match_carry_rsosh_2026_27(client: httpx.AsyncClient) -> None:
    hse = await form(client, "вышка")
    assert hse["olympiad"]["in_rsosh_2026_27"] is True
    chemistry = next(p for p in hse["profiles"] if p["name"] == "химия")
    assert chemistry["level_2026_27"] == "I"

    robofest = await form(client, "робофест")
    assert robofest["olympiad"]["in_rsosh_2026_27"] is False
    assert all(p["level_2026_27"] == "" for p in robofest["profiles"])

    data = await match(client, spec(hse, "химия", "w.11.2025"), spec(robofest, None, "w.11.2025"))
    by_olympiad = {d["olympiad"]["short_name"]: d for d in data["diplomas"]}
    assert by_olympiad["«Высшая проба»"]["profile"]["level_2026_27"] == "I"
    assert by_olympiad["«Высшая проба»"]["olympiad"]["in_rsosh_2026_27"] is True
    assert by_olympiad["«Робофест»"]["olympiad"]["in_rsosh_2026_27"] is False
    assert by_olympiad["«Робофест»"]["profile"] is None


# ---------------------------------------------------------------- подбор


async def test_conditions_narrow_the_result(client: httpx.AsyncClient) -> None:
    hse = await form(client, "вышка")
    winner = await match(client, spec(hse, "математика", "w.11.2025"))
    prize = await match(client, spec(hse, "математика", "p.11.2025"))
    tenth = await match(client, spec(hse, "математика", "p.10.2025"))
    old = await match(client, spec(hse, "математика", "p.11.2021"))

    assert winner["totals"]["programs"] > 100 and winner["totals"]["bvi"] > 100
    assert winner["diplomas"][0]["found"] and not winner["diplomas"][0]["expired"]
    # «только победители» призёру не положены; диплом за 10 класс подходит не везде
    assert prize["rejected"]["role"] > 0
    assert prize["totals"]["programs"] <= winner["totals"]["programs"]
    assert tenth["rejected"]["grade"] > prize["rejected"]["grade"]
    assert tenth["totals"]["programs"] < prize["totals"]["programs"]
    # дипломы старше четырёх лет льгот не дают
    assert old["diplomas"][0]["expired"]
    assert old["totals"]["programs"] == 0 and old["rejected"]["year"] > 0

    # итоги вуза складываются из лучших льгот направлений
    for u in winner["results"]:
        assert u["programs"] == u["bvi"] + u["sto"] + u["other"] > 0
    assert sum(u["programs"] for u in winner["results"]) == winner["totals"]["programs"]
    bvi_first = [u["bvi"] for u in winner["results"]]
    assert bvi_first == sorted(bvi_first, reverse=True)


@pytest.fixture
async def client_2026(built_database_url: str) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(
        Settings(
            _env_file=None,
            database_url=built_database_url,
            rate_limit_requests=0,
            admission_year=2026,
        )
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    await app.state.engine.dispose()


async def test_admission_year_sets_valid_diplomas(
    client: httpx.AsyncClient, client_2026: httpx.AsyncClient
) -> None:
    hse = await form(client, "вышка")
    # поступление в 2027 (по умолчанию): диплом сезона 2026/27 действует, 2023 уже нет
    last = await match(client, spec(hse, "математика", "w.11.2027"))
    assert last["admission_year"] == 2027 and last["campaign_year"] == 2026
    assert last["valid_years"] == [2024, 2025, 2026, 2027]
    assert not last["diplomas"][0]["expired"] and last["totals"]["programs"] > 100
    first = await match(client, spec(hse, "математика", "w.11.2024"))
    assert not first["diplomas"][0]["expired"] and first["totals"]["programs"] > 100
    stale = await match(client, spec(hse, "математика", "w.11.2023"))
    # даже у вузов, которые сами назвали 2023 год, срок действия диплома истёк
    assert (
        stale["diplomas"][0]["expired"]
        and stale["totals"]["programs"] == 0
        and stale["rejected"]["year"] > 0
    )

    # год поступления настраивается: для 2026 — олимпиады 2023–2026
    config = (await client_2026.get("/v1/max/config")).json()
    assert config["admission_year"] == 2026 and config["valid_years"] == [2023, 2024, 2025, 2026]
    future = await match(client_2026, spec(hse, "математика", "w.11.2027"))
    assert future["diplomas"][0]["expired"] and future["totals"]["programs"] == 0
    assert (await match(client_2026, spec(hse, "математика", "w.11.2023")))["totals"][
        "programs"
    ] > 0


async def test_regional_vsosh_gives_nothing(client: httpx.AsyncClient) -> None:
    vsosh = await form(client, "всош")
    final = spec(vsosh, "математика", "w.11.2026")
    regional = await match(client, f"{final}.r")
    assert regional["diplomas"][0]["stage"] == "r" and regional["diplomas"][0]["found"]
    assert not regional["diplomas"][0]["expired"]
    assert regional["totals"]["programs"] == 0 and regional["results"] == []
    assert regional["diplomas"][0]["counts"]["programs"] == 0
    assert all(v == 0 for v in regional["rejected"].values())

    # без этапа и с «.f» — заключительный; строка диплома не меняется
    both = await match(client, final, f"{final}.f", f"{final}.r")
    assert [d["stage"] for d in both["diplomas"]] == ["f", "r"]
    assert both["diplomas"][0]["spec"] == final
    assert both["diplomas"][0]["counts"]["programs"] > 50
    assert both["totals"]["programs"] == both["diplomas"][0]["counts"]["programs"]

    # этап есть только у ВсОШ
    hse = await form(client, "вышка")
    response = await client.get(
        "/v1/achievements/match", params={"diploma": spec(hse, "математика", "w.11.2026.r")}
    )
    assert response.status_code == 422


async def test_prize_with_unspecified_role_needs_check(client: httpx.AsyncClient) -> None:
    vsosh = await form(client, "всош")
    winner = await match(client, spec(vsosh, "математика", "w.11.2026"))
    prize = await match(client, spec(vsosh, "математика", "p.11.2026"))
    # строки без «кому» победителю подходят как прежде, призёру — только «проверить»
    assert winner["totals"]["programs"] >= prize["totals"]["programs"]
    assert sum(u["check"] for u in prize["results"]) > sum(u["check"] for u in winner["results"])
    rows = [
        r
        for u in prize["results"]
        for r in (
            await match(
                client, spec(vsosh, "математика", "p.11.2026"), university_id=u["university"]["id"]
            )
        )["rows"]
    ][:400]
    role_rows = [r for r in rows if r["fit"] == "role"]
    assert role_rows and all(not r["benefit"]["winner_role"].strip() for r in role_rows)


async def test_no_table_universities(client: httpx.AsyncClient) -> None:
    hse = await form(client, "вышка")
    data = await match(client, spec(hse, "математика", "w.11.2025"))
    universities = (await client.get("/v1/universities")).json()["items"]
    # вузы из справочника без данных в список не входят: их сотни, список из них не нужен
    expected = sorted(
        u["id"] for u in universities if u["table_rows"] == 0 and u["source"] == "benefits"
    )
    assert sorted(u["id"] for u in data["no_table"]) == expected
    assert len(data["no_table"]) < 20
    assert all(u["name"] for u in data["no_table"])
    # вуз без таблицы не попадает в результаты подбора
    assert not {u["id"] for u in data["no_table"]} & {
        u["university"]["id"] for u in data["results"]
    }


async def test_vsosh_matches_by_subject(client: httpx.AsyncClient) -> None:
    vsosh = await form(client, "всош")
    math = await match(client, spec(vsosh, "математика", "p.11.2026"))
    english = await match(client, spec(vsosh, "английский язык", "w.11.2026"))
    assert math["totals"]["programs"] > 50
    # в таблицах вузов язык часто записан как «иностранный язык»
    assert english["totals"]["sto"] > 50

    top = math["results"][0]["university"]["id"]
    rows = (await match(client, spec(vsosh, "математика", "p.11.2026"), university_id=top))["rows"]
    assert rows and {r["fit"] for r in rows} <= {"exact", "subject", "check", "role"}


async def test_vsosh_law_universities_need_check(client: httpx.AsyncClient) -> None:
    """Вуз без своих строк ВсОШ показан как «по закону, проверь профиль», без выдуманных строк."""
    vsosh = await form(client, "всош")
    diploma = spec(vsosh, "математика", "w.11.2026")
    data = await match(client, diploma)
    law = [r for r in data["results"] if r["law"]]
    own = [r for r in data["results"] if not r["law"]]
    assert law and own
    # у таких вузов нет ни направлений, ни счётчиков, и они идут после вузов со строками
    assert all(r["programs"] == 0 and r["bvi"] == 0 and r["check"] == 0 for r in law)
    assert data["results"][: len(own)] == own
    assert data["totals"]["universities"] == len(own)
    # победитель ВсОШ видит больше вузов, чем призёр «Высшей пробы»
    proba = await form(client, "высшая проба")
    other = await match(client, spec(proba, "математика", "p.11.2026"))
    assert len(data["results"]) > len(other["results"])
    # вуз без таблицы в «по закону» не попадает — по нему отдельная оговорка
    assert not {u["id"] for u in data["no_table"]} & {r["university"]["id"] for r in law}
    # строк у такого вуза нет, а фильтр «100 баллов» вузы по закону скрывает
    detail = await match(client, diploma, university_id=law[0]["university"]["id"])
    assert detail["rows"] == []
    sto = await match(client, diploma, benefit_type="100 баллов")
    assert not [r for r in sto["results"] if r["law"]]


async def test_vsosh_law_needs_valid_diploma(client: httpx.AsyncClient) -> None:
    """«По закону» не появляется по просроченному диплому и по 9 классу 2026/27."""
    vsosh = await form(client, "всош")
    valid = await match(client, spec(vsosh, "математика", "w.11.2027"))
    assert [r for r in valid["results"] if r["law"]]
    # старый и диплом из будущего для года поступления 2027 не действуют
    for year in (2023, 2028):
        data = await match(client, spec(vsosh, "математика", f"w.11.{year}"))
        assert data["diplomas"][0]["expired"]
        assert not [r for r in data["results"] if r["law"]]

    grade9 = spec(vsosh, "математика", "w.9.2027")
    assert [r for r in (await match(client, grade9))["results"] if r["law"]]
    project = await match(client, grade9, rules="project2027")
    assert project["totals"]["programs"] == 0
    assert not [r for r in project["results"] if r["law"]]


async def test_international_team_gets_bvi(client: httpx.AsyncClient) -> None:
    """Диплом международной олимпиады: БВИ членам сборных из листа ВШЭ раскрыт по программам."""
    ioi = await form(client, "международная олимпиада по информатике")
    data = await match(client, spec(ioi, None, "p.0.0"))
    assert data["totals"]["bvi"] > 5
    assert data["rejected"]["team"] == 0
    # лист ВШЭ и перечень МГУ (слой документов)
    assert {r["university"]["short_name"] for r in data["results"] if not r["law"]} == {
        "НИУ ВШЭ (Москва)",
        "МГУ им. М.В. Ломоносова",
    }
    # IMO — отдельная олимпиада, а не «Формула Единства»
    imo = await form(client, "международная математическая олимпиада")
    assert imo["olympiad"]["canonical_name"] == "Международная математическая олимпиада"


async def test_university_rows(client: httpx.AsyncClient) -> None:
    hse = await form(client, "вышка")
    diploma = spec(hse, "математика", "w.11.2025")
    listing = await match(client, diploma)
    top = listing["results"][0]
    detail = await match(client, diploma, university_id=top["university"]["id"])

    assert detail["university"]["id"] == top["university"]["id"]
    assert len({r["program"]["id"] for r in detail["rows"]}) == top["programs"]
    for row in detail["rows"]:
        assert row["diplomas"] == [0]
        assert row["benefit"]["olympiads"][0]["id"] == hse["olympiad"]["id"]
        assert row["benefit"]["matched"]["role"] is not None
    assert listing["rows"] == [] and listing["university"] is None


async def test_benefit_type_filter_and_several_diplomas(client: httpx.AsyncClient) -> None:
    hse = await form(client, "вышка")
    vsosh = await form(client, "всош")
    one = spec(hse, "математика", "w.11.2025")
    two = spec(vsosh, "математика", "p.11.2026")
    bvi = await match(client, one, benefit_type="БВИ")
    assert bvi["totals"]["sto"] == 0 and bvi["totals"]["bvi"] > 0

    both = await match(client, one, two, one)  # повтор убирается
    assert [d["spec"] for d in both["diplomas"]] == [one, two]
    single = await match(client, one)
    assert both["totals"]["programs"] >= single["totals"]["programs"]


async def test_unknown_or_broken_diplomas(client: httpx.AsyncClient) -> None:
    unknown = await match(client, "несуществующаяолимпиада.-.w.0.0")
    assert unknown["diplomas"][0]["found"] is False
    assert unknown["totals"]["programs"] == 0 and unknown["results"] == []

    bad = await client.get("/v1/achievements/match", params={"diploma": "abc"})
    assert bad.status_code == 422
    assert bad.headers["content-type"].startswith("application/problem+json")
    many = [f"олимпиада.-.w.0.{2000 + i}" for i in range(21)]
    assert (await client.get("/v1/achievements/match", params={"diploma": many})).status_code == 422


# ---------------------------------------------------------------- вход через MAX


def test_init_data_signature() -> None:
    raw = init_data(42)
    user = validate_init_data(raw, TOKEN, max_age=3600)
    assert (user.id, user.first_name, user.username) == (42, "Маша", "")

    with pytest.raises(InitDataError):
        validate_init_data(raw, "other-token", max_age=3600)
    with pytest.raises(InitDataError):
        validate_init_data(raw.replace("42", "43", 1), TOKEN, max_age=3600)
    with pytest.raises(InitDataError):
        validate_init_data(raw + "&auth_date=1", TOKEN, max_age=3600)
    with pytest.raises(InitDataError):
        validate_init_data(init_data(42, auth_date=1_000_000), TOKEN, max_age=3600)
    # max_age=0 — срок не проверяется
    assert validate_init_data(init_data(42, auth_date=1_000_000), TOKEN, max_age=0).id == 42


async def test_me_requires_configured_bot(client: httpx.AsyncClient) -> None:
    config = (await client.get("/v1/max/config")).json()
    assert config["enabled"] is False and config["valid_years"] == [2024, 2025, 2026, 2027]
    assert config["campaign_year"] == 2026 and config["admission_year"] == 2027
    response = await client.get("/v1/me/diplomas", headers={"X-Max-Init-Data": init_data(1)})
    assert response.status_code == 503


async def test_me_rejects_bad_init_data(max_client: httpx.AsyncClient) -> None:
    assert (await max_client.get("/v1/me/diplomas")).status_code == 401
    forged = {"X-Max-Init-Data": init_data(1, token="stolen")}
    assert (await max_client.get("/v1/me/diplomas", headers=forged)).status_code == 401


async def test_me_diplomas_round_trip(max_client: httpx.AsyncClient) -> None:
    config = (await max_client.get("/v1/max/config")).json()
    assert config["enabled"] is True and config["bot_name"] == "olymp_bot"

    headers = {"X-Max-Init-Data": init_data(9_000_001)}
    empty = (await max_client.get("/v1/me/diplomas", headers=headers)).json()
    assert empty["user"]["id"] == 9_000_001 and empty["diplomas"] == []

    hse = await form(max_client, "вышка")
    diplomas = [spec(hse, "математика", "w.11.2025"), spec(hse, None, "p.0.0")]
    saved = await max_client.put("/v1/me/diplomas", headers=headers, json={"diplomas": diplomas})
    assert saved.status_code == 200
    assert [d["spec"] for d in saved.json()["diplomas"]] == diplomas
    assert saved.json()["diplomas"][0]["profile_name"] == "математика"

    again = (await max_client.get("/v1/me/diplomas", headers=headers)).json()
    assert [d["spec"] for d in again["diplomas"]] == diplomas
    # другой пользователь чужих дипломов не видит
    other = {"X-Max-Init-Data": init_data(9_000_002)}
    assert (await max_client.get("/v1/me/diplomas", headers=other)).json()["diplomas"] == []

    replaced = await max_client.put(
        "/v1/me/diplomas", headers=headers, json={"diplomas": diplomas[1:]}
    )
    assert [d["spec"] for d in replaced.json()["diplomas"]] == diplomas[1:]
    broken = await max_client.put("/v1/me/diplomas", headers=headers, json={"diplomas": ["x"]})
    assert broken.status_code == 422
    await max_client.put("/v1/me/diplomas", headers=headers, json={"diplomas": []})


async def test_saved_stage_round_trip(max_client: httpx.AsyncClient) -> None:
    headers = {"X-Max-Init-Data": init_data(9_000_003)}
    vsosh = await form(max_client, "всош")
    final = spec(vsosh, "математика", "w.11.2026")
    diplomas = [final, f"{final}.r", spec(vsosh, "физика", "p.10.2025")]
    saved = await max_client.put("/v1/me/diplomas", headers=headers, json={"diplomas": diplomas})
    assert [d["spec"] for d in saved.json()["diplomas"]] == diplomas
    again = (await max_client.get("/v1/me/diplomas", headers=headers)).json()
    # заключительный этап без суффикса: ключи прежних дипломов не меняются
    assert [d["spec"] for d in again["diplomas"]] == diplomas
    assert [d["spec"] for d in again["diplomas"]][0].count(".") == 4
    await max_client.put("/v1/me/diplomas", headers=headers, json={"diplomas": []})


def test_user_tables_survive_rebuild() -> None:
    # olymp-ingest очищает только таблицы данных сборки
    assert "max_users" not in DATA_TABLES and "user_diplomas" not in DATA_TABLES


async def test_parallel_saves_from_two_devices(max_client: httpx.AsyncClient) -> None:
    """Два устройства сохраняют дипломы одновременно: без 500, побеждает последняя запись.

    Сохранения одного пользователя идут по очереди: touch_user (upsert max_users) держит
    блокировку строки пользователя до коммита, поэтому DELETE+INSERT не пересекаются.
    """
    import asyncio

    headers = {"X-Max-Init-Data": init_data(9_000_010)}
    hse = await form(max_client, "вышка")
    lists = [[spec(hse, "математика", f"w.11.{year}")] for year in (2023, 2024, 2025, 2026)] * 3
    responses = await asyncio.gather(
        *(max_client.put("/v1/me/diplomas", headers=headers, json={"diplomas": d}) for d in lists)
    )
    assert [r.status_code for r in responses] == [200] * len(lists)
    final = (await max_client.get("/v1/me/diplomas", headers=headers)).json()["diplomas"]
    assert len(final) == 1 and [final[0]["spec"]] in lists


# ---------------------------------------------------------------- баллы ЕГЭ


async def test_ege_statuses_in_match(client: httpx.AsyncClient) -> None:
    hse = await form(client, "вышка")
    diploma = spec(hse, "математика", "w.11.2025")
    plain = await match(client, diploma)
    assert plain["ege"] is None and all(u["ege_confirmed"] is None for u in plain["results"])

    strong = await match(client, diploma, ege=["math:95", "inf:95", "phys:95"])
    weak = await match(client, diploma, ege=["math:73"])
    # без ege ответ прежний: те же вузы и итоги
    assert [u["university"]["id"] for u in strong["results"]] == [
        u["university"]["id"] for u in plain["results"]
    ]
    assert strong["totals"] == plain["totals"]
    assert strong["ege"]["confirmed_universities"] > weak["ege"]["confirmed_universities"]
    assert weak["ege"]["close_universities"] > 0  # 73 при пороге 75 — «не хватает до 5»
    assert sum(strong["ege"]["statuses"].values()) == sum(weak["ege"]["statuses"].values())

    university = next(u for u in weak["results"] if u["programs"])["university"]["id"]
    rows = (await match(client, diploma, ege=["math:73"], university_id=university))["rows"]
    statuses = {r["ege_status"] for r in rows}
    assert statuses <= {"confirmed", "short", "missing_score", "no_threshold"}
    short = [r for r in rows if r["ege_status"] == "short"]
    if short:
        assert all(r["ege_gap"] and r["ege_subjects"] for r in short)
    plain_rows = (await match(client, diploma, university_id=university))["rows"]
    assert all(r["ege_status"] is None for r in plain_rows)


async def test_ege_validation(client: httpx.AsyncClient) -> None:
    hse = await form(client, "вышка")
    diploma = spec(hse, "математика", "w.11.2025")
    for bad in ("math:101", "latin:80", "math", "math:-1"):
        response = await client.get(
            "/v1/achievements/match", params={"diploma": diploma, "ege": bad}
        )
        assert response.status_code == 422, bad


async def test_ege_saved_in_max_profile(max_client: httpx.AsyncClient) -> None:
    headers = {"X-Max-Init-Data": init_data(9_000_020)}
    hse = await form(max_client, "вышка")
    diplomas = [spec(hse, "математика", "w.11.2025")]
    body = {"diplomas": diplomas, "ege": {"math": 88, "rus": 90}, "ege_is_mock": True}
    saved = (await max_client.put("/v1/me/diplomas", headers=headers, json=body)).json()
    assert saved["ege"] == {"math": 88, "rus": 90} and saved["ege_is_mock"] is True
    # старый клиент без поля ege баллы не стирает
    kept = (
        await max_client.put("/v1/me/diplomas", headers=headers, json={"diplomas": diplomas})
    ).json()
    assert kept["ege"] == {"math": 88, "rus": 90}
    # пустой словарь — удалить
    cleared = await max_client.put(
        "/v1/me/diplomas", headers=headers, json={"diplomas": diplomas, "ege": {}}
    )
    assert cleared.json()["ege"] == {} and cleared.json()["ege_is_mock"] is False
    bad = await max_client.put(
        "/v1/me/diplomas", headers=headers, json={"diplomas": diplomas, "ege": {"math": 140}}
    )
    assert bad.status_code == 422


def test_ege_subject_codes_match_domain() -> None:
    from typing import get_args

    from olymp_api.modules.achievements.schemas import EgeSubject
    from olymp_domain.ege import SUBJECTS

    assert set(get_args(EgeSubject)) == set(SUBJECTS)


# ---------------------------------------------------------------- правила 2027 (проект)


async def test_project_2027_prize_bvi_becomes_hundred(client: httpx.AsyncClient) -> None:
    hse = await form(client, "вышка")
    diploma = spec(hse, "математика", "p.11.2027")
    now = await match(client, diploma)
    project = await match(client, diploma, rules="project2027")

    assert now["rules"] == "current" and now["changes"] is None
    assert project["rules"] == "project2027"
    assert now["totals"]["bvi"] > 0
    changes = project["changes"]
    assert changes["to_hundred"] > 0 and changes["universities"] > 0
    # направления те же, БВИ превратилось в «100 баллов»
    assert project["totals"]["programs"] == now["totals"]["programs"]
    assert project["totals"]["bvi"] < now["totals"]["bvi"]
    assert project["totals"]["sto"] > now["totals"]["sto"]
    assert sum(u["to_hundred"] for u in project["results"]) == changes["to_hundred"]
    assert all(u["to_hundred"] == 0 for u in now["results"])

    # в строках вуза изменённые помечены, benefit остаётся исходным
    uid = next(u["university"]["id"] for u in project["results"] if u["to_hundred"] > 0)
    rows = (await match(client, diploma, rules="project2027", university_id=uid))["rows"]
    changed = [r for r in rows if r["change"] == "hundred"]
    assert changed and all(r["benefit"]["benefit_type"] == "БВИ" for r in changed)
    assert all(
        r["change"] is None for r in (await match(client, diploma, university_id=uid))["rows"]
    )


async def test_project_2027_does_not_touch_winners_vsosh_and_old_diplomas(
    client: httpx.AsyncClient,
) -> None:
    hse = await form(client, "вышка")
    vsosh = await form(client, "всош")
    for diploma in (
        spec(hse, "математика", "w.11.2027"),  # победитель
        spec(hse, "математика", "p.11.2026"),  # олимпиада до 2026/27 — прежние правила
        spec(vsosh, "математика", "p.11.2027"),  # ВсОШ
    ):
        now = await match(client, diploma)
        project = await match(client, diploma, rules="project2027")
        assert project["totals"] == now["totals"], diploma
        assert project["changes"] == {"to_hundred": 0, "universities": 0, "check": 0}


async def test_project_2027_grade_9_gives_no_benefit(client: httpx.AsyncClient) -> None:
    hse = await form(client, "вышка")
    diploma = spec(hse, "математика", "p.9.2027")
    now = await match(client, diploma)
    project = await match(client, diploma, rules="project2027")
    assert now["totals"]["programs"] > 0
    assert project["totals"]["programs"] == 0
    assert project["rejected"]["new_grade"] > 0
    assert now["rejected"]["new_grade"] == 0


async def test_project_2027_unknown_year_needs_check(client: httpx.AsyncClient) -> None:
    hse = await form(client, "вышка")
    diploma = spec(hse, "математика", "p.11.0")
    now = await match(client, diploma)
    project = await match(client, diploma, rules="project2027")
    # год не указан — может оказаться и старым, и новым: БВИ остаётся, строки на проверку
    assert project["totals"] == now["totals"]
    assert project["changes"]["to_hundred"] == 0 and project["changes"]["check"] > 0


async def test_project_2027_one_unchanged_diploma_keeps_bvi(client: httpx.AsyncClient) -> None:
    hse = await form(client, "вышка")
    prize = spec(hse, "математика", "p.11.2027")
    winner = spec(hse, "математика", "w.11.2027")
    both = await match(client, prize, winner, rules="project2027")
    assert both["changes"]["to_hundred"] == 0
    assert both["totals"] == (await match(client, prize, winner))["totals"]


async def test_rules_param_validated(client: httpx.AsyncClient) -> None:
    hse = await form(client, "вышка")
    response = await client.get(
        "/v1/achievements/match",
        params={"diploma": spec(hse, "математика", "p.11.2027"), "rules": "old"},
    )
    assert response.status_code == 422
