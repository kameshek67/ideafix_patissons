"""Страница «Качество данных»: оценка извлечения, покрытие базы, жалобы, помощник, справочный поиск.

Файлы оценки лежат в data/eval/** (их кладут сравнения и прогоны), их может не быть:
тогда соответствующая часть пустая, остальное считается как обычно.
"""

import json
from pathlib import Path
from typing import Any

from olymp_domain.admission_rules import data_dir
from sqlalchemy.ext.asyncio import AsyncSession

from olymp_api.db import fetch_all, fetch_one

RSOSH_FILE = "rsosh_2026_27.json"
DOCUMENTS_FILE = "university_documents.json"


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def number(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def interval(node: Any) -> tuple[float | None, float | None]:
    """Границы доверительного интервала из metrics.json: {"value", "low", "high"}."""
    if not isinstance(node, dict):
        return None, None
    return number(node.get("low")), number(node.get("high"))


def extraction_score(path: Path, measured: Any = None) -> dict[str, Any] | None:
    """Оценка из baseline-*.json; интервалы берём из metrics.json (`measured` — его узел «total»)."""
    data = read_json(path)
    if not isinstance(data, dict) or not isinstance(data.get("total"), dict):
        return None
    total = data["total"]
    precision, recall = number(total.get("precision")), number(total.get("recall"))
    records = total.get("gold")
    if precision is None or recall is None or not isinstance(records, int):
        return None
    fields = total.get("fields")
    documents = data.get("documents")
    role_high = None
    if isinstance(measured, dict) and measured.get("gold") == records:
        role = measured.get("role_wrong")
        role_high = number(role.get("high")) if isinstance(role, dict) else None
    else:
        measured = {}
    precision_low, precision_high = interval(measured.get("precision"))
    recall_low, recall_high = interval(measured.get("recall"))
    wrong, matched = total.get("role_wrong"), total.get("matched")
    return {
        "documents": len(documents) if isinstance(documents, list) else 0,
        "records": records,
        "precision": precision,
        "recall": recall,
        "who": number(fields.get("winner_role")) if isinstance(fields, dict) else None,
        "precision_low": precision_low,
        "precision_high": precision_high,
        "recall_low": recall_low,
        "recall_high": recall_high,
        "role_wrong": wrong if isinstance(wrong, int) else None,
        "role_checked": matched if isinstance(matched, int) else None,
        "role_wrong_high": role_high,
    }


def measured_total(metrics: Any, name: str, kind: str) -> Any:
    """Узел «total» из metrics.json: extraction -> <набор> -> <extract|old_table> -> total."""
    try:
        return metrics["extraction"][name][kind]["total"]
    except (KeyError, TypeError):
        return None


def extraction() -> dict[str, Any]:
    eval_dir = data_dir() / "eval"
    metrics = read_json(eval_dir / "metrics.json")
    return {
        name: {
            "old_table": extraction_score(
                eval_dir / folder / "baseline-xlsx.json", measured_total(metrics, name, "old_table")
            ),
            "extraction": extraction_score(
                eval_dir / folder / "baseline-extract.json",
                measured_total(metrics, name, "extract"),
            ),
        }
        for name, folder in (("development", "extraction"), ("holdout", "holdout"))
    }


def date_part(value: Any) -> str | None:
    return value[:10] if isinstance(value, str) and value else None


def file_dates() -> dict[str, str | None]:
    rsosh = read_json(data_dir() / RSOSH_FILE)
    documents = read_json(data_dir() / DOCUMENTS_FILE)
    checked = sorted(
        d
        for v in (documents.values() if isinstance(documents, dict) else ())
        if isinstance(v, dict) and (d := date_part(v.get("checked_at")))
    )
    return {
        "rsosh_list": date_part(rsosh.get("fetched_at")) if isinstance(rsosh, dict) else None,
        "documents_checked_from": checked[0] if checked else None,
        "documents_checked_to": checked[-1] if checked else None,
    }


async def coverage(session: AsyncSession) -> dict[str, Any]:
    universities = await fetch_all(
        session,
        """SELECT u.id, u.name, u.source,
                  -- таблица льгот — любой слой, кроме текстовых правил и исходного перечисления
                  EXISTS (SELECT 1 FROM programs p JOIN benefits b ON b.program_id = p.id
                          WHERE p.university_id = u.id AND b.layer NOT IN ('summary', 'raw')) AS has_table
           FROM universities u ORDER BY u.name""",
    )
    layers = await fetch_all(
        session, "SELECT layer, COUNT(*) AS rows FROM benefits WHERE layer <> 'raw' GROUP BY layer"
    )
    # вузы из панели мониторинга в «без таблицы» не входят: по ним данных не собирали, они считаются
    # отдельно — иначе «46 из 635» читалось бы как почти пустая база
    collected = [u for u in universities if u["source"] == "benefits"]
    return {
        "universities": len(collected),
        "with_table": sum(u["has_table"] for u in collected),
        "without_table": [
            {"id": u["id"], "name": u["name"]} for u in collected if not u["has_table"]
        ],
        "directory": len(universities),
        "directory_only": len(universities) - len(collected),
        "layers": {r["layer"]: r["rows"] for r in sorted(layers, key=lambda r: r["layer"])},
    }


async def reports(session: AsyncSession) -> dict[str, Any]:
    """Жалобы без текстов. Дубликаты не считаем: это та же жалоба, поданная ещё раз."""
    row = await fetch_one(
        session,
        """SELECT
             count(*) AS total_received,
             count(*) FILTER (WHERE status = 'fixed') AS total_fixed,
             count(*) FILTER (WHERE status = 'correct') AS total_correct,
             percentile_cont(0.5) WITHIN GROUP (
               ORDER BY extract(epoch FROM resolved_at - created_at) / 3600
             ) FILTER (WHERE status IN ('fixed', 'correct')) AS total_median,
             count(*) FILTER (WHERE recent) AS days_received,
             count(*) FILTER (WHERE recent AND status = 'fixed') AS days_fixed,
             count(*) FILTER (WHERE recent AND status = 'correct') AS days_correct,
             percentile_cont(0.5) WITHIN GROUP (
               ORDER BY extract(epoch FROM resolved_at - created_at) / 3600
             ) FILTER (WHERE recent AND status IN ('fixed', 'correct')) AS days_median
           FROM (SELECT status, created_at, resolved_at,
                        created_at >= now() - interval '30 days' AS recent
                 FROM data_reports WHERE status <> 'duplicate') r""",
    )
    assert row is not None

    def period(prefix: str) -> dict[str, Any]:
        median = row[f"{prefix}_median"]
        return {
            "received": row[f"{prefix}_received"],
            "fixed": row[f"{prefix}_fixed"],
            "correct": row[f"{prefix}_correct"],
            "median_hours": round(float(median), 1) if median is not None else None,
        }

    return {"total": period("total"), "days_30": period("days")}


def compared_models(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Строки сравнения моделей из summary.json; кривые записи пропускаем."""
    rows = []
    for item in data.get("models") or []:
        if not isinstance(item, dict) or not isinstance(item.get("model"), str):
            continue
        cases, gate = item.get("cases"), item.get("gate_passed")
        rows.append(
            {
                "model": item["model"],
                "cases": cases if isinstance(cases, int) else None,
                "passed_share": number(item.get("passed_share")),
                "error_share_raw": number(item.get("error_share_raw")),
                "error_share_final": number(item.get("error_share_final")),
                "answer_p95": number(item.get("answer_p95")),
                "cost_per_answer": number(item.get("cost_per_answer")),
                "gate_passed": gate if isinstance(gate, bool) else None,
            }
        )
    return rows


def assistant() -> dict[str, Any] | None:
    """Выбранная модель и её метрики из data/eval/assistant/summary.json; нет файла — None."""
    data = read_json(data_dir() / "eval" / "assistant" / "summary.json")
    if not isinstance(data, dict):
        return None
    chosen = data.get("selected") or data.get("model")
    if isinstance(chosen, dict):
        data, chosen = {**data, **chosen}, chosen.get("model")
    if not isinstance(chosen, str) or not chosen:
        return None
    stats = data.get("summary") or data.get("metrics")
    if not isinstance(stats, dict):
        return None
    cases = stats.get("cases")
    return {
        "model": chosen,
        "date": date_part(data.get("date")),
        "cases": cases if isinstance(cases, int) else None,
        "passed_share": number(stats.get("passed_share")),
        "error_share": number(stats.get("error_share_final")),
        "error_share_raw": number(stats.get("error_share_raw")),
        "fabrication": number(stats.get("fabrication_final")),
        "answer_p50": number(stats.get("answer_p50")),
        "cost_per_answer": number(stats.get("cost_per_answer")),
        "models": compared_models(data),
    }


RAG_MODES = (("fts", "текст"), ("vector", "вектор"), ("hybrid", "гибрид"))


def count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def rag_coverage(data: Any) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    result = {
        "passages": count(data.get("passages")),
        "documents": count(data.get("documents")),
        "universities": count(data.get("universities_in_base")),
        "universities_with_documents": count(data.get("universities_with_documents")),
        "university_documents_listed": count(data.get("university_documents_listed")),
        "university_documents_indexed": count(data.get("university_documents_indexed")),
    }
    return result if any(v is not None for v in result.values()) else None


def rag() -> dict[str, Any] | None:
    """Справочный поиск: hit@5 по режимам из data/eval/rag/summary.json и прежний результат."""
    folder = data_dir() / "eval" / "rag"
    data = read_json(folder / "summary.json")
    if not isinstance(data, dict):
        return None
    modes: list[dict[str, Any]] = []
    for key, label in RAG_MODES:
        by_mode = data.get("modes")
        node = by_mode.get(key) if isinstance(by_mode, dict) else None
        scores = node.get("all") if isinstance(node, dict) else None
        hit = number(scores.get("hit@5")) if isinstance(scores, dict) else None
        if hit is not None:
            modes.append({"mode": key, "label": label, "hit5": hit})
    answered = data.get("with_answer")
    selected: float | None = number(answered.get("hit@5")) if isinstance(answered, dict) else None
    if selected is None and not modes:
        return None
    mode = data.get("mode")
    if selected is None:
        selected = next((m["hit5"] for m in modes if m["mode"] == mode), None)
    old = read_json(folder / "baseline.json")
    old_hit = number(old.get("hit@5")) if isinstance(old, dict) else None
    old_label = old.get("label") if isinstance(old, dict) else None
    return {
        "questions": count(answered.get("questions")) if isinstance(answered, dict) else None,
        "mode": mode if isinstance(mode, str) else None,
        "hit5": selected,
        "modes": modes,
        "before_hit5": old_hit,
        "before_label": old_label if isinstance(old_label, str) and old_hit is not None else None,
        "coverage": rag_coverage(data.get("coverage")),
    }


def reach() -> dict[str, Any] | None:
    """Сколько вузов и строк льгот в базе: из data/eval/metrics.json."""
    metrics = read_json(data_dir() / "eval" / "metrics.json")
    database = metrics.get("database") if isinstance(metrics, dict) else None
    if not isinstance(database, dict):
        return None
    rows = database.get("benefit_rows")
    universities = count(database.get("universities"))
    visible = count(rows.get("visible")) if isinstance(rows, dict) else None
    if universities is None or visible is None:
        return None
    return {"universities": universities, "benefit_rows": visible}


def monitoring() -> dict[str, Any] | None:
    """Доля олимпиадников, идущих в вузы нашей базы: панель мониторинга, data/analysis/results.json."""
    data = read_json(data_dir() / "analysis" / "results.json")
    section = data.get("monitoring") if isinstance(data, dict) else None
    base = section.get("our_base") if isinstance(section, dict) else None
    by_year = base.get("by_year") if isinstance(base, dict) else None
    if not isinstance(section, dict) or not isinstance(by_year, list) or not by_year:
        return None
    last = by_year[-1]
    share = number(last.get("share")) if isinstance(last, dict) else None
    year = count(last.get("year")) if isinstance(last, dict) else None
    if share is None or year is None:
        return None
    source = section.get("source_note") or section.get("source")
    return {"share": share, "year": year, "source": source if isinstance(source, str) else None}


async def quality(session: AsyncSession) -> dict[str, Any]:
    built = await fetch_one(session, "SELECT value FROM meta WHERE key = 'built_at'")
    return {
        "extraction": extraction(),
        "coverage": await coverage(session),
        "freshness": {"built_at": built["value"] if built else None, **file_dates()},
        "reports": await reports(session),
        "assistant": assistant(),
        "rag": rag(),
        "reach": reach(),
        "monitoring": monitoring(),
    }
