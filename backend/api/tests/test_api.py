"""API на базе, собранной из настоящего XLSX: контракт и основные сценарии."""

import httpx
import pytest
from olymp_api.main import create_app
from olymp_api.settings import Settings


async def test_health(client: httpx.AsyncClient) -> None:
    assert (await client.get("/healthz")).json() == {"status": "ok"}
    ready = (await client.get("/readyz")).json()
    assert ready["status"] == "ready" and ready["built_at"]


async def test_stats(client: httpx.AsyncClient) -> None:
    data = (await client.get("/v1/stats")).json()
    assert data["totals"]["universities"] == 46
    assert data["totals"]["universities_directory"] == 635
    # строки-списки направлений разложены на отдельные направления (см. test_ingest.EXPECTED)
    assert data["totals"]["rows"] == 90079
    assert len(data["universities"]) == 46
    assert len(data["top_olympiads"]) == 15
    assert data["sheets"][0]["sheet"] == "База"


async def test_regions_order(client: httpx.AsyncClient) -> None:
    names = [g["name"] for g in (await client.get("/v1/regions")).json()["items"]]
    assert names == ["Москва", "Санкт-Петербург", "Регионы"]


async def test_universities_and_programs(client: httpx.AsyncClient) -> None:
    unis = (await client.get("/v1/universities", params={"region": "Москва"})).json()
    assert unis["count"] > 0
    assert {u["region_group"] for u in unis["items"]} == {"Москва"}
    hse = next(u for u in unis["items"] if u["name"] == "НИУ ВШЭ (Москва)")

    programs = (await client.get("/v1/programs", params={"university_id": hse["id"]})).json()
    assert programs["count"] == hse["programs"]
    found = (
        await client.get("/v1/programs", params={"university_id": hse["id"], "q": "01.03.02"})
    ).json()
    assert found["count"] >= 1
    assert all(
        "01.03.02" in p["code"] or "01.03.02" in p["faculty_or_direction"] for p in found["items"]
    )


@pytest.mark.parametrize(
    ("query", "expected"),
    [("пвг", "«Покори Воробьёвы горы!»"), ("вышка", "«Высшая проба»"), ("всош", "ВсОШ")],
)
async def test_olympiad_aliases(client: httpx.AsyncClient, query: str, expected: str) -> None:
    items = (await client.get("/v1/olympiads", params={"q": query, "limit": 5})).json()["items"]
    assert items[0]["short_name"] == expected
    assert items[0]["rank"] == 0
    assert items[0]["profiles"] > 0


async def test_profiles(client: httpx.AsyncClient) -> None:
    nto = (await client.get("/v1/olympiads", params={"q": "нто"})).json()["items"][0]
    data = (await client.get(f"/v1/olympiads/{nto['id']}/profiles")).json()
    assert data["olympiad"]["id"] == nto["id"]
    assert data["count"] == len(data["items"]) > 10
    mentions = [p["mentions"] for p in data["items"]]
    assert mentions == sorted(mentions, reverse=True)


async def test_rsosh_2026_27_flag_and_profile_level(client: httpx.AsyncClient) -> None:
    """Каталог, профили и поиск по олимпиаде отдают признак перечня РСОШ на 2026/27."""

    async def first(q: str) -> dict:
        return (await client.get("/v1/olympiads", params={"q": q, "limit": 1})).json()["items"][0]

    hse, robofest, vsosh = await first("вышка"), await first("робофест"), await first("всош")
    assert hse["in_rsosh_2026_27"] is True
    assert robofest["in_rsosh_2026_27"] is False
    assert vsosh["in_rsosh_2026_27"] is None  # перечень не применим

    profiles = (await client.get(f"/v1/olympiads/{hse['id']}/profiles")).json()
    assert profiles["olympiad"]["in_rsosh_2026_27"] is True
    chemistry = next(p for p in profiles["items"] if p["name"] == "химия")
    assert (chemistry["level"], chemistry["level_2026_27"]) == ("II", "I")

    found = (
        await client.get("/v1/search/by-olympiad", params={"q": "вышка", "olympiad_id": hse["id"]})
    ).json()
    assert found["matched_olympiads"][0]["in_rsosh_2026_27"] is True
    assert {"level", "level_2026_27"} <= set(found["profiles"][0])
    off = (
        await client.get(
            "/v1/search/by-olympiad", params={"q": "робофест", "olympiad_id": robofest["id"]}
        )
    ).json()
    assert off["matched_olympiads"][0]["in_rsosh_2026_27"] is False


async def test_search_ignores_case(client: httpx.AsyncClient) -> None:
    async def names(q: str) -> list[str]:
        data = (await client.get("/v1/universities", params={"q": q})).json()
        return [u["name"] for u in data["items"]]

    assert await names("мгу") == await names("МГУ") != []
    hse = (await client.get("/v1/universities", params={"q": "ниу вшэ (москва)"})).json()
    university_id = hse["items"][0]["id"]

    async def programs(q: str) -> int:
        params = {"university_id": university_id, "q": q}
        return len((await client.get("/v1/programs", params=params)).json()["items"])

    assert await programs("МАТЕМАТИКА") == await programs("математика") > 0
    # % в запросе — обычный символ, а не «что угодно»
    assert await programs("%") == 0


async def test_by_program(client: httpx.AsyncClient) -> None:
    hse = (await client.get("/v1/universities", params={"q": "НИУ ВШЭ (Москва)"})).json()["items"][
        0
    ]
    program = (
        await client.get("/v1/programs", params={"university_id": hse["id"], "q": "01.03.02"})
    ).json()["items"][0]
    data = (await client.get("/v1/search/by-program", params={"program_id": program["id"]})).json()
    assert data["program"]["id"] == program["id"]
    assert data["university"]["name"] == "НИУ ВШЭ (Москва)"
    types = [g["type"] for g in data["groups"]]
    assert types[0] == "БВИ"
    assert data["total_benefits"] == sum(g["count"] for g in data["groups"])
    assert data["sources"][0]["kind"] == "page"
    row = data["groups"][0]["rows"][0]
    assert row["olympiads"] and row["layer"] in ("detailed", "derived")


async def test_by_program_not_found(client: httpx.AsyncClient) -> None:
    response = await client.get("/v1/search/by-program", params={"program_id": 10**9})
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["title"] == "Направление не найдено"


async def test_by_olympiad_list_and_university(client: httpx.AsyncClient) -> None:
    olympiad = (await client.get("/v1/olympiads", params={"q": "вышка"})).json()["items"][0]
    params = {"q": olympiad["short_name"], "olympiad_id": olympiad["id"]}
    data = (await client.get("/v1/search/by-olympiad", params=params)).json()
    assert data["matched_olympiads"][0]["id"] == olympiad["id"]
    assert data["total_universities"] == len(data["results"]) > 1
    totals = [r["bvi"] + r["sto"] + r["other"] for r in data["results"]]
    assert totals == sorted(totals, reverse=True)

    bvi_only = (
        await client.get("/v1/search/by-olympiad", params={**params, "benefit_type": "БВИ"})
    ).json()
    assert all(r["sto"] == 0 for r in bvi_only["results"])

    uni = data["results"][0]["university"]
    one = (
        await client.get("/v1/search/by-olympiad", params={**params, "university_id": uni["id"]})
    ).json()
    assert [r["university"]["id"] for r in one["results"]] == [uni["id"]]
    benefit = one["results"][0]["programs"][0]["benefits"][0]
    assert benefit["matched"]["via"] in ("column", "text")


async def test_by_olympiad_fallback(client: httpx.AsyncClient) -> None:
    data = (await client.get("/v1/search/by-olympiad", params={"q": "абракадабра"})).json()
    assert data["matched_olympiads"] == []
    assert data["fallback"] == []
    # слово из условий, но не название олимпиады — запасной полнотекстовый поиск
    words = (await client.get("/v1/search/by-olympiad", params={"q": "робототехника"})).json()
    assert words["matched_olympiads"] == [] and words["fallback"]


async def test_validation_error_is_problem_json(client: httpx.AsyncClient) -> None:
    response = await client.get("/v1/search/by-olympiad", params={"q": "a"})
    assert response.status_code == 422
    assert response.json()["title"] == "Validation error"


async def test_rate_limit(built_database_url: str) -> None:
    app = create_app(
        Settings(_env_file=None, database_url=built_database_url, rate_limit_requests=2)
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        codes = [(await c.get("/v1/regions")).status_code for _ in range(3)]
        assert (await c.get("/healthz")).status_code == 200  # служебные пути без лимита
    await app.state.engine.dispose()
    assert codes == [200, 200, 429]


async def test_without_database() -> None:
    app = create_app(Settings(_env_file=None, database_url=None))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/v1/stats")).status_code == 503


async def test_table_rows_separate_text_rules_from_tables(client: httpx.AsyncClient) -> None:
    """У МФТИ в базе только текстовое правило: `table_rows` = 0, чтобы интерфейс не писал «0 БВИ»."""
    items = {u["short_name"]: u for u in (await client.get("/v1/universities")).json()["items"]}
    assert items["МФТИ"]["table_rows"] == 0 and items["МФТИ"]["benefits"] > 0
    assert items["НИУ ВШЭ (Москва)"]["table_rows"] > 1000
    programs = (
        await client.get("/v1/programs", params={"university_id": items["МФТИ"]["id"]})
    ).json()
    assert programs["items"] and all(p["table_rows"] == 0 for p in programs["items"])


async def test_universities_beyond_limit_have_full_card(client: httpx.AsyncClient) -> None:
    """Вузы, чьи направления не влезли в лимит, приходят в том же формате карточки."""
    data = (await client.get("/v1/search/by-olympiad", params={"q": "вышка", "limit": 1})).json()
    assert data["truncated"] and len(data["results"]) > 1
    empty = [r for r in data["results"] if not r["programs"]]
    assert empty, "нужен вуз без показанных направлений"
    keys = {frozenset(r["university"]) for r in data["results"]}
    assert len(keys) == 1


@pytest.mark.parametrize(
    ("query", "olympiad", "profile"),
    [
        ("нто ии", "НТО", "искусственный интеллект"),
        ("НТО искусственный интеллект", "НТО", "искусственный интеллект"),
        ("ии нто", "НТО", "искусственный интеллект"),
        ("нто иб", "НТО", "информационная безопасность"),
        ("нто мобильные", "НТО", "разработка мобильных приложений"),
        ("нто бпла", "НТО", "беспилотные авиационные системы"),
        ("высшая проба матем", "«Высшая проба»", "математика"),
        ("вышка математика", "«Высшая проба»", "математика"),
        ("высшая проба инфа", "«Высшая проба»", "информатика"),
        ("ломоносов физика", "«Ломоносов»", "физика"),
        ("всош математика", "ВсОШ", "математика"),
    ],
)
async def test_olympiad_suggest_with_profile(
    client: httpx.AsyncClient, query: str, olympiad: str, profile: str
) -> None:
    items = (await client.get("/v1/olympiads", params={"q": query, "with_profile": True})).json()[
        "items"
    ]
    assert (items[0]["short_name"], items[0]["profile_name"]) == (olympiad, profile)
    # Enter без выбора подсказки даёт то же: олимпиада и профиль найдены по тексту запроса
    data = (await client.get("/v1/search/by-olympiad", params={"q": query})).json()
    assert data["matched_olympiads"][0]["id"] == items[0]["id"]
    assert data["profile_id"] == items[0]["profile_id"]


@pytest.mark.parametrize("query", ["нто", "высшая проба", "олимпиада по ии"])
async def test_olympiad_suggest_without_profile(client: httpx.AsyncClient, query: str) -> None:
    items = (await client.get("/v1/olympiads", params={"q": query, "with_profile": True})).json()[
        "items"
    ]
    assert items and items[0]["profile_id"] is None
    # профиль, которого нет у олимпиады, ничего не придумываем
    nothing = await client.get("/v1/olympiads", params={"q": "нто кулинария", "with_profile": True})
    assert all(i["profile_id"] is None for i in nothing.json()["items"])
    # без with_profile ответ прежний
    plain = (await client.get("/v1/olympiads", params={"q": "нто ии"})).json()["items"]
    assert all(i["profile_id"] is None for i in plain)


async def test_profile_chips_hide_junk(client: httpx.AsyncClient) -> None:
    nto = (await client.get("/v1/olympiads", params={"q": "нто"})).json()["items"][0]
    data = (
        await client.get("/v1/search/by-olympiad", params={"q": "нто", "olympiad_id": nto["id"]})
    ).json()
    names = [p["name"] for p in data["profiles"]]
    assert all(p["mentions"] > 0 for p in data["profiles"])
    assert "летающая" not in names and "разработка мобильных предложений" not in names
    assert "разработка мобильных приложений" in names
    assert len(names) < nto["profiles"] and all(
        p["level_2026_27"] is not None for p in data["profiles"]
    )
    listed = (await client.get(f"/v1/olympiads/{nto['id']}/profiles")).json()
    assert [p["name"] for p in listed["items"]] == names


async def test_merged_profile_includes_rows_of_its_duplicates(client: httpx.AsyncClient) -> None:
    nto = (await client.get("/v1/olympiads", params={"q": "нто"})).json()["items"][0]
    profiles = (await client.get(f"/v1/olympiads/{nto['id']}/profiles")).json()["items"]
    target = next(p for p in profiles if p["name"] == "летающая робототехника")
    base = {"q": "нто", "olympiad_id": nto["id"], "view": "summary"}
    one = await client.get("/v1/search/by-olympiad", params={**base, "profile_id": target["id"]})
    assert one.json()["total_universities"] > 0


async def test_by_olympiad_summary_has_no_rows(client: httpx.AsyncClient) -> None:
    params = {"q": "нто"}
    full = await client.get("/v1/search/by-olympiad", params=params)
    summary = await client.get("/v1/search/by-olympiad", params={**params, "view": "summary"})
    a, b = full.json(), summary.json()
    assert len(summary.content) * 20 < len(full.content)
    assert b["total_programs"] == a["total_programs"] > 0
    assert b["total_universities"] == a["total_universities"] == len(b["results"])
    assert not b["truncated"] and all(r["programs"] == [] for r in b["results"])
    assert [
        (r["university"]["id"], r["bvi"], r["sto"], r["other"], r["programs_total"])
        for r in b["results"]
    ] == [
        (r["university"]["id"], r["bvi"], r["sto"], r["other"], r["programs_total"])
        for r in a["results"]
    ]
    # вуз раскрывают отдельным запросом: строки приходят и при view=summary
    uni = b["results"][0]["university"]["id"]
    one = (
        await client.get(
            "/v1/search/by-olympiad", params={**params, "view": "summary", "university_id": uni}
        )
    ).json()
    assert one["results"][0]["programs"] and one["results"][0]["programs"][0]["benefits"]


async def test_by_olympiad_view_is_validated(client: httpx.AsyncClient) -> None:
    response = await client.get("/v1/search/by-olympiad", params={"q": "нто", "view": "x"})
    assert response.status_code == 422


async def test_olympiad_card_in_search(client: httpx.AsyncClient) -> None:
    data = (
        await client.get("/v1/search/by-olympiad", params={"q": "нто", "view": "summary"})
    ).json()
    card = data["card"]
    assert card["site_url"].startswith("https://") and card["summary"] and card["grades"]
    assert card["source_url"].startswith("https://") and card["checked"]
    assert card["formats"] and isinstance(card["tracks"], list)
    # у олимпиады с треками профиль трека есть и среди профилей
    with_tracks = (
        await client.get("/v1/search/by-olympiad", params={"q": "покори воробьевы горы"})
    ).json()
    assert all(t["profile_id"] and t["name"] for t in with_tracks["card"]["tracks"])


async def test_olympiad_without_card_has_none(client: httpx.AsyncClient) -> None:
    items = (await client.get("/v1/olympiads", params={"limit": 200})).json()["items"]
    without = None
    for item in items:
        data = (
            await client.get(
                "/v1/search/by-olympiad",
                params={"q": item["short_name"], "olympiad_id": item["id"], "view": "summary"},
            )
        ).json()
        if data["card"] is None:
            without = data
            break
    assert without is not None and without["matched_olympiads"]
