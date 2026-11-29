"""Пересчёт сохранённых прогонов помощника без вызова модели."""

import json
from pathlib import Path

import pytest
from olymp_api.llm import TextDelta, Usage
from olymp_api.llm.fake import FakeProvider
from olymp_api.modules.assistant import evaluate, rescore
from olymp_api.modules.assistant.factcheck import Entity, Vocabulary
from olymp_api.modules.quality import service as quality

FACT = {
    "data": "present",
    "facts": [
        {
            "universities": ["НИУ ВШЭ (Москва)"],
            "olympiads": ["«Высшая проба»"],
            "benefit": "БВИ",
            "who": "winners",
        }
    ],
}


@pytest.fixture
def vocab() -> Vocabulary:
    result = Vocabulary()
    result.add_university(1, "НИУ ВШЭ (Москва)", "НИУ ВШЭ (Москва)")
    result.add(Entity("olympiad", 10, "«Высшая проба»"), "«Высшая проба»", "высшая проба")
    return result


async def test_rescore_recounts_expectations_and_model_errors(
    tmp_path: Path, vocab: Vocabulary, monkeypatch: pytest.MonkeyPatch
) -> None:
    cases_file = tmp_path / "cases.jsonl"
    rows = [
        {"id": "a", "question": "Что даёт Высшую пробу в ВШЭ?", "expect": FACT},
        {"id": "b", "question": "Что даёт Высшую пробу в ВШЭ?", "expect": FACT},
    ]
    cases_file.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8"
    )
    cases = evaluate.load_cases(cases_file)
    markup = '<｜｜DSML｜｜ calls>\n<｜｜DSML｜｜ invoke name="benefit_conditions">'
    outcomes = [
        await evaluate.run_case(
            cases[0], FakeProvider([[TextDelta("Есть БВИ."), Usage(100, 10, 0.5)]]), None, vocab
        ),
        await evaluate.run_case(
            cases[1],
            FakeProvider([[TextDelta(markup)], [TextDelta(markup), Usage(100, 10, 0.5)]]),
            None,
            vocab,
        ),
    ]
    saved = evaluate.report(outcomes, "fake", cases_file=str(cases_file))
    saved["cases"][0]["turns"][0]["answer"] = (
        "- «Высшая проба» в НИУ ВШЭ (Москва):\n  БВИ\n  Кому: победители"
    )
    saved["cases"][1]["turns"][0].pop("model_error")
    path = tmp_path / "report.json"
    path.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")

    out = tmp_path / "report-rescored.json"
    fresh = rescore.rescore_file(path, out)

    first = fresh["cases"][0]["turns"][0]
    second = fresh["cases"][1]["turns"][0]
    assert first["expected"]["found"] == [True]
    assert fresh["cases"][0]["passed"]
    assert second["model_error"]
    assert second["answer"] == "Не получилось ответить, попробуй переформулировать"
    assert "ошибка модели" in fresh["cases"][1]["reasons"][0]
    assert fresh["summary"]["model_errors"] == 1
    assert (fresh["summary"]["passed"], fresh["summary"]["cases"]) == (1, 2)

    summary_path = tmp_path / "eval" / "assistant" / "summary.json"
    summary_path.parent.mkdir(parents=True)
    data = rescore.quality_summary([out])
    summary_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("OLYMP_DATA_DIR", str(tmp_path))
    shown = quality.assistant()
    assert shown is not None and shown["model"] == data["selected"]
    assert shown["cases"] == 2 and shown["passed_share"] == fresh["summary"]["passed_share"]


async def test_rescore_applies_markup_filter_and_advice_rule(
    tmp_path: Path, vocab: Vocabulary
) -> None:
    cases_file = tmp_path / "cases.jsonl"
    cases_file.write_text(
        json.dumps({"id": "a", "question": "Что даёт Высшую пробу в ВШЭ?", "expect": FACT}) + "\n",
        encoding="utf-8",
    )
    cases = evaluate.load_cases(cases_file)
    answer = "«Высшая проба» в НИУ ВШЭ (Москва): БВИ, кому: победители."
    outcome = await evaluate.run_case(cases[0], FakeProvider([[TextDelta(answer)]]), None, vocab)
    saved = evaluate.report([outcome], "fake", cases_file=str(cases_file))
    turn = saved["cases"][0]["turns"][0]
    # в итог попала разметка, а в нарушениях — совет «посмотри на сайте вуза, указан ли …»
    advice = "Дальше: посмотри на сайте НИУ ВШЭ (Москва), указан ли НТО."
    turn["answer"] = f'{answer}\n\n<｜｜DSML｜｜ calls>\n<｜｜DSML｜｜ invoke name="x">'
    turn["violations"] = [
        {"kind": "not_listed", "fragment": "НИУ ВШЭ", "sentence": advice, "detail": ""},
        {"kind": "role", "fragment": "призёр", "sentence": "Призёрам тоже дают.", "detail": ""},
    ]
    path = tmp_path / "report.json"
    path.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")

    fresh = rescore.rescore_file(path, tmp_path / "out.json")

    result = fresh["cases"][0]["turns"][0]
    assert result["answer"] == answer  # разметка вырезана, ответ остался
    assert result["model_error"]
    assert [v["kind"] for v in result["violations"]] == ["role"]
    assert fresh["cases"][0]["passed"] is False  # настоящее нарушение осталось


def test_quality_summary_without_gate_winner(tmp_path: Path) -> None:
    saved = {
        "date": "2026-11-26T14:00:00+00:00",
        "model": "model-a",
        "provider": "https://proxy.example",
        "summary": {
            "cases": 5,
            "passed_share": 0.2,
            "error_share_raw": 0.4,
            "error_share_final": 0.0,
            "answer_p95": 30.0,
            "cost_per_answer": 0.001,
        },
        "gate": {"passed": False},
    }
    path = tmp_path / "report-rescored.json"
    path.write_text(json.dumps(saved), encoding="utf-8")
    data = rescore.quality_summary([path])
    assert data["selected"] is None and data["summary"] is None
    assert data["models"][0]["model"] == "model-a"
    assert "proxy" not in json.dumps(data, ensure_ascii=False)


def test_quality_summary_marks_past_runs_of_same_model(tmp_path: Path) -> None:
    def report(date: str, cases: int, passed: float, cost: float = 0.001) -> dict[str, object]:
        return {
            "date": date,
            "model": "model-a",
            "summary": {
                "cases": cases,
                "passed_share": passed,
                "error_share_raw": 0.1,
                "error_share_final": 0.0,
                "answer_p95": 10.0,
                "cost_per_answer": cost,
            },
            "gate": {"passed": True},
        }

    paths = []
    for name, saved in (
        ("a", report("2026-11-29T08:00:00+00:00", 70, 0.68, cost=0.0005)),
        ("b", report("2026-11-29T10:00:00+00:00", 70, 0.69)),
    ):
        path = tmp_path / f"{name}-rescored.json"
        path.write_text(json.dumps(saved), encoding="utf-8")
        paths.append(path)
    data = rescore.quality_summary(paths)
    assert [m["model"] for m in data["models"]] == ["model-a (2026-11-29)", "model-a"]
    # прошлый прогон той же модели дешевле, но выбирается последний
    assert data["selected"] == "model-a" and data["summary"]["passed_share"] == 0.69


def test_quality_summary_tells_apart_two_past_runs_of_one_day(tmp_path: Path) -> None:
    paths = []
    for name, date in (
        ("a", "2026-11-28T21:51:00+00:00"),
        ("b", "2026-11-28T22:24:00+00:00"),
        ("c", "2026-11-29T10:17:00+00:00"),
    ):
        saved = {
            "date": date,
            "model": "model-a",
            "summary": {"cases": 70, "passed_share": 0.7, "cost_per_answer": 0.001},
            "gate": {"passed": True},
        }
        path = tmp_path / f"{name}-rescored.json"
        path.write_text(json.dumps(saved), encoding="utf-8")
        paths.append(path)
    names = [m["model"] for m in rescore.quality_summary(paths)["models"]]
    assert len(set(names)) == 3 and names[-1] == "model-a"


def test_split_cases_is_stable_and_stratified() -> None:
    cases = evaluate.load_cases(*evaluate.DEFAULT_SETS)
    dev = evaluate.split_cases(cases, "dev")
    test = evaluate.split_cases(cases, "test")
    assert {c.id for c in dev}.isdisjoint(c.id for c in test)
    assert len(dev) + len(test) == len(cases)
    assert [c.id for c in dev] == [c.id for c in evaluate.split_cases(cases, "dev")]
    for kind in {c.kind for c in cases}:
        in_dev = sum(c.kind == kind for c in dev)
        in_test = sum(c.kind == kind for c in test)
        assert abs(in_dev - in_test) <= 1
    assert [c.id for c in evaluate.select_cases(cases, split="test")] == [c.id for c in test]
    with pytest.raises(ValueError):
        evaluate.split_cases(cases, "all")
