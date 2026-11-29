"""Справочник вузов из панели мониторинга: список вузов, поиск, порядок, вузы без данных."""

import httpx


async def universities(client: httpx.AsyncClient, q: str | None = None) -> list[dict]:
    response = await client.get("/v1/universities", params={"q": q} if q else None)
    assert response.status_code == 200
    return response.json()["items"]


async def test_all_universities_are_listed_with_source(client: httpx.AsyncClient) -> None:
    items = await universities(client)
    assert len(items) == 635
    sources = [u["source"] for u in items]
    assert sources.count("monitoring") == 589
    # сначала вузы с данными, потом вузы из справочника: порядок первых не изменился
    assert sources == ["benefits"] * 46 + ["monitoring"] * 589
    assert items[0]["table_rows"] > 0


async def test_directory_university_has_no_programs_and_no_benefits(
    client: httpx.AsyncClient,
) -> None:
    [item] = await universities(client, "Смоленский государственный институт искусств")
    assert item["source"] == "monitoring"
    assert item["region"] == "Смоленская область"
    assert item["city"] == "Смоленск"
    assert (item["programs"], item["benefits"], item["bvi"], item["sto"]) == (0, 0, 0, 0)
    assert item["table_rows"] == 0
    assert item["region_group"] == "Регионы"
    programs = (await client.get("/v1/programs", params={"university_id": item["id"]})).json()
    assert programs["items"] == []


async def test_branch_is_found_by_head_name(client: httpx.AsyncClient) -> None:
    """Филиал называется «ВлГУ — Муромский институт», а искать его можно и по полному названию головного."""
    for q in ("Владимирский государственный университет", "ВлГУ", "Муромский"):
        names = [u["name"] for u in await universities(client, q)]
        assert "ВлГУ — Муромский институт" in names, q
    branch = next(
        u
        for u in await universities(client, "Муромский")
        if u["name"] == "ВлГУ — Муромский институт"
    )
    assert branch["head_name"].startswith("Владимирский государственный университет")
    assert branch["city"] == "Муром"


async def test_branch_of_our_university_is_found_by_nickname(client: httpx.AsyncClient) -> None:
    names = [u["name"] for u in await universities(client, "вышка")]
    assert any("Пермь" in n for n in names)


async def test_regions_count_directory_universities(client: httpx.AsyncClient) -> None:
    groups = (await client.get("/v1/regions")).json()["items"]
    assert sum(g["universities"] for g in groups) == 635


async def test_directory_universities_are_not_in_olympiad_results(
    client: httpx.AsyncClient,
) -> None:
    """Выдача по олимпиадам строится по направлениям: вузов без данных там нет, их не считают."""
    directory = {u["id"] for u in await universities(client) if u["source"] == "monitoring"}
    first = (await client.get("/v1/olympiads")).json()["items"][0]
    response = await client.get(
        "/v1/search/by-olympiad",
        params={"q": first["short_name"], "olympiad_id": first["id"], "limit": 2000},
    )
    assert response.status_code == 200
    data = response.json()
    ids = {r["university"]["id"] for r in data["results"]}
    assert ids and not ids & directory
    assert data["total_universities"] == len(data["results"]) <= 46
