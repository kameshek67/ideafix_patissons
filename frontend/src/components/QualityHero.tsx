"use client";

import { createContext, useContext, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { Quality } from "@/lib/api";
import { fmt, plural } from "@/lib/format";
import { pct, range, upperBound } from "@/lib/quality";

/** Появление при прокрутке: пока блок не виден, полосы и столбики «сложены», потом вырастают. */
const RevealCtx = createContext(true);

export function Reveal({ className = "", children }: { className?: string; children: React.ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const [on, setOn] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof IntersectionObserver === "undefined") {
      setOn(true);
      return;
    }
    const seen = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setOn(true);
          seen.disconnect();
        }
      },
      { threshold: 0.15 },
    );
    seen.observe(el);
    return () => seen.disconnect();
  }, []);
  return (
    <div ref={ref} className={`q-reveal${on ? " is-in" : ""} ${className}`}>
      <RevealCtx.Provider value={on}>{children}</RevealCtx.Provider>
    </div>
  );
}

const calm = () =>
  typeof window === "undefined" || typeof window.matchMedia !== "function" || window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/** Целое число: когда блок появился на экране, набегает от нуля. Итог всегда равен `format(to)`. */
function CountUp({ to, format }: { to: number; format: (n: number) => string }) {
  const on = useContext(RevealCtx);
  const [shown, setShown] = useState<number | null>(null);
  useLayoutEffect(() => {
    if (!on || to < 2 || calm() || typeof requestAnimationFrame === "undefined") return;
    let frame = 0;
    const start = performance.now();
    const tick = (now: number) => {
      const t = Math.min(1, (now - start) / 900);
      setShown(t < 1 ? Math.round(to * (1 - (1 - t) ** 3)) : null);
      if (t < 1) frame = requestAnimationFrame(tick);
    };
    setShown(0);
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [on, to]);
  return <span>{shown === null || shown >= to ? format(to) : format(shown)}</span>;
}

/** Пара «было → стало»: две полосы одного масштаба, вторая — цветом бренда. */
export function Pair({ rows, label }: { rows: { name: string; share: number; value: string }[]; label: string }) {
  return (
    <div className="q-pair" role="group" aria-label={label}>
      {rows.map((r, i) => (
        <div key={r.name}>
          <div className="q-pair-head">
            <span>{r.name}</span>
            <span className="tabular-nums">{r.value}</span>
          </div>
          <div
            className="q-track"
            role="meter"
            aria-label={`${label}: ${r.name}`}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.round(r.share * 100)}
          >
            <i
              className={`q-grow-x ${i === rows.length - 1 ? "q-fill-new" : "q-fill-old"}`}
              style={{ width: `${Math.max(r.share * 100, r.share > 0 ? 2 : 0)}%`, "--d": `${0.15 * i}s` } as React.CSSProperties}
            />
          </div>
        </div>
      ))}
    </div>
  );
}

type Stat = {
  id: string;
  accent?: boolean;
  value: React.ReactNode;
  unit?: string;
  label: string;
  extra?: React.ReactNode;
  how: string;
};

function StatCard({ stat }: { stat: Stat }) {
  return (
    <Reveal className={`q-stat${stat.accent ? " is-accent" : ""}`}>
      <div id={stat.id} className="q-stat-in">
        <div className="q-num">
          <span>{stat.value}</span>
          {stat.unit ? <small>{stat.unit}</small> : null}
        </div>
        <p className="q-label">{stat.label}</p>
        {stat.extra}
        <p className="q-how">{stat.how}</p>
      </div>
    </Reveal>
  );
}

const percent = (share: number) => {
  const to = Math.round(share * 100);
  return <CountUp to={to} format={(n) => (n === to ? pct(share) : `${n}%`)} />;
};
const voprosov = (n: number) => plural(n, "вопрос", "вопроса", "вопросов");

/** Шесть главных цифр. Чего нет в файлах оценки — той карточки нет. */
function heroStats(q: Quality): Stat[] {
  const stats: Stat[] = [];
  const { holdout, development } = q.extraction;
  const onHoldout = Boolean(holdout.extraction);
  const ex = onHoldout ? holdout.extraction : development.extraction;
  if (ex) {
    const how = [
      ex.precision_low != null && ex.precision_high != null ? `интервал ${range(ex.precision_low, ex.precision_high)}` : null,
      `${fmt(ex.documents)} ${plural(ex.documents, "документ", "документа", "документов")}, ${fmt(ex.records)} ${plural(ex.records, "запись", "записи", "записей")} в эталоне`,
    ].filter(Boolean);
    stats.push({
      id: "quality-stat-extraction",
      accent: true,
      value: percent(ex.precision),
      label: onHoldout ? "точность извлечения на отложенных страницах" : "точность извлечения на документах, под которые мы его настраивали",
      extra: (
        <p className="q-extra">
          полнота — <b>{pct(ex.recall)}</b>
          {ex.recall_low != null && ex.recall_high != null ? <span className="whitespace-nowrap"> ({range(ex.recall_low, ex.recall_high)})</span> : null}
        </p>
      ),
      how: how.join(", "),
    });
    if (ex.role_wrong != null && ex.role_checked) {
      stats.push({
        id: "quality-stat-who",
        value: <CountUp to={ex.role_wrong} format={(n) => fmt(n)} />,
        unit: `из ${fmt(ex.role_checked)}`,
        label: "ошибок в поле «кому»: победителям льгота или и призёрам",
        how:
          ex.role_wrong_high != null
            ? `среди найденных строк; с вероятностью 95% не больше ${upperBound(ex.role_wrong_high)}`
            : "среди найденных строк, сверено с эталоном",
      });
    }
  }
  const a = q.assistant;
  if (a && a.error_share != null) {
    const raw = a.error_share_raw;
    stats.push({
      id: "quality-stat-assistant",
      value: percent(a.error_share),
      label: "ошибок в фактах помощника после проверки кодом",
      extra:
        raw != null ? (
          <Pair
            label="Ошибки в фактах помощника"
            rows={[
              { name: "до проверки", share: raw, value: pct(raw) },
              { name: "после", share: a.error_share, value: pct(a.error_share) },
            ]}
          />
        ) : null,
      how: a.cases ? `на ${fmt(a.cases)} ${voprosov(a.cases)}; ошибка — неверный названный факт` : "ошибка — неверный названный факт",
    });
  }
  const r = q.rag;
  if (r && r.hit5 != null) {
    stats.push({
      id: "quality-stat-rag",
      value: percent(r.hit5),
      label: "вопросов, где нужный документ в первой пятёрке справочного поиска",
      extra:
        r.before_hit5 != null ? (
          <Pair
            label="Справочный поиск"
            rows={[
              { name: "было", share: r.before_hit5, value: pct(r.before_hit5) },
              { name: "теперь", share: r.hit5, value: pct(r.hit5) },
            ]}
          />
        ) : null,
      how: r.questions ? `${fmt(r.questions)} ${voprosov(r.questions)}, на которые в документах есть ответ` : "вопросы, на которые в документах есть ответ",
    });
  }
  const c = q.reach;
  if (c) {
    const rows = c.benefit_rows >= 1000 ? `${fmt(Math.round(c.benefit_rows / 1000))} тыс.` : fmt(c.benefit_rows);
    stats.push({
      id: "quality-stat-reach",
      value: <CountUp to={c.universities} format={(n) => fmt(n)} />,
      unit: plural(c.universities, "вуз", "вуза", "вузов"),
      label: `и ${rows} строк льгот, которые видны на сайте`,
      how: "всё в одной базе, вузы можно сравнивать между собой",
    });
  }
  const m = q.monitoring;
  if (m) {
    stats.push({
      id: "quality-stat-monitoring",
      value: percent(m.share),
      label: "всех олимпиадников, поступающих по льготам, идут в вузы из нашей базы",
      how: `${m.source ?? "мониторинг вузов"}, ${m.year} год`,
    });
  }
  return stats;
}

/** Главные цифры страницы: крупно, с подписью и строкой «как считали». */
export function Hero({ data }: { data: Quality }) {
  const stats = heroStats(data);
  if (!stats.length) return null;
  return (
    <div id="quality-hero" className="q-hero" role="list" aria-label="Главные цифры">
      {stats.map((s) => (
        <div key={s.id} role="listitem" className="contents">
          <StatCard stat={s} />
        </div>
      ))}
    </div>
  );
}
