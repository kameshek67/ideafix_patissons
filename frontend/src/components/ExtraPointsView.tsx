"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { type ExtraClaim, type ExtraRule, friendlyError, getExtraRules, getExtraUniversities, getUniversities, scoreExtra } from "@/lib/api";
import {
  KIND_LABEL,
  type Picked,
  type PointsUniversity,
  SKIP_LABEL,
  VARIANT_LABEL,
  filterUniversities,
  pointsUniversities,
  ruleTitle,
  toClaims,
  yearHint,
} from "@/lib/extraPoints";
import { plural } from "@/lib/format";
import { Combo } from "./Combo";
import { IconSummaryChevron } from "./icons";
import { EmptyState, LoadError, Skeleton } from "./ui";

function useDebounced<T>(value: T, ms = 300): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

/** Сумма баллов вуза за отмеченные достижения: один запрос и в карточке, и в предзагрузке. */
const scoreQuery = (universityId: number, claims: ExtraClaim[]) => ({
  queryKey: ["extra-score", universityId, claims],
  queryFn: () => scoreExtra(universityId, claims),
});

function Total({
  universityId,
  admissionYear,
  rules,
  picked,
}: {
  universityId: number;
  admissionYear: number;
  rules: ExtraRule[];
  picked: Record<string, Picked>;
}) {
  const claims = useDebounced(useMemo(() => toClaims(rules, picked, admissionYear), [rules, picked, admissionYear]));
  const q = useQuery({ ...scoreQuery(universityId, claims), placeholderData: (prev) => prev });
  const slow = useLasting(q.isLoading);
  const titleOf = (id: string, fallback: string) => {
    const r = rules.find((x) => x.id === id);
    return r ? ruleTitle(r) : fallback;
  };
  const s = q.data;
  const share = s && s.max_total ? Math.min(100, Math.round((s.total / s.max_total) * 100)) : 0;
  return (
    <div className="card points-total" aria-live="polite">
      {q.error ? <LoadError message={friendlyError(q.error)} onRetry={() => void q.refetch()} /> : null}
      {s ? (
        <>
          <div className="points-head">
            <div className="min-w-0">
              <p className="card-kicker">Твои баллы за достижения</p>
              <p className="points-big">{`${s.total} ${plural(s.total, "балл", "балла", "баллов")}`}</p>
            </div>
            {s.max_total !== null ? (
              <p className="points-cap">
                <span>Можно добавить</span>
                <b>{`до ${s.max_total} ${plural(s.max_total, "балла", "баллов", "баллов")}`}</b>
              </p>
            ) : null}
          </div>
          {s.max_total ? (
            <div
              className="points-bar"
              role="progressbar"
              aria-label="Сколько из возможных баллов набрано"
              aria-valuemin={0}
              aria-valuemax={s.max_total}
              aria-valuenow={Math.min(s.total, s.max_total)}
            >
              <i style={{ width: `${share}%` }} />
            </div>
          ) : null}
          {s.capped ? (
            <p className="field-note">
              Набрано {s.raw_total}, но вуз засчитывает не больше {s.max_total}.
            </p>
          ) : null}
          {s.max_total === null ? (
            <p className="field-note">Потолок суммы в документе вуза не найден: уточни в приёмной комиссии.</p>
          ) : null}
          {s.awards.length + s.skipped.length ? (
            <details className="points-why">
              <summary>
                Из чего сложилось
                <IconSummaryChevron />
              </summary>
              <ul className="notes-list">
                {s.awards.map((a) => (
                  <li key={a.rule_id} className="text-sm">
                    <b>+{a.points}</b> {titleOf(a.rule_id, a.label)}
                    {a.source.page ? <span className="meta-text"> · стр. {a.source.page}</span> : null}
                  </li>
                ))}
                {s.skipped.map((k) => (
                  <li key={k.rule_id} className="text-sm meta-text">
                    <b>0</b> {titleOf(k.rule_id, k.label)}: {SKIP_LABEL[k.reason] ?? k.reason}
                  </li>
                ))}
              </ul>
            </details>
          ) : null}
          {s.unverified ? (
            <p className="field-note">Правила разобраны автоматически и ещё не сверены человеком: проверь по документу вуза.</p>
          ) : null}
        </>
      ) : slow ? (
        <Skeleton />
      ) : null}
    </div>
  );
}

/** Достижение: отметка «у меня есть», условие срока и степень видны сразу, без всплывающих полей. */
function RuleCard({
  rule,
  admissionYear,
  picked,
  onChange,
}: {
  rule: ExtraRule;
  admissionYear: number;
  picked: Picked | undefined;
  onChange: (p: Picked) => void;
}) {
  const on = picked?.on ?? false;
  const hint = yearHint(rule, admissionYear);
  const variant = picked?.variant ?? rule.variants[0];
  return (
    <div className={`card rule-card ${on ? "rule-on" : ""}`}>
      <label className="rule-label">
        <input
          type="checkbox"
          className="rule-check"
          checked={on}
          onChange={(e) => onChange({ ...picked, on: e.target.checked })}
        />
        <span className="min-w-0 flex-1">
          <span className="rule-top">
            <span className="rule-kind">{KIND_LABEL[rule.kind] ?? rule.kind}</span>
            <span className="rule-points">
              <b>{`+${rule.points}`}</b>
              <span>{plural(rule.points, "балл", "балла", "баллов")}</span>
            </span>
          </span>
          <span className="rule-title">{ruleTitle(rule)}</span>
          {hint || rule.exclusive_group ? (
            <span className="rule-conditions">
              {hint ? <span className="badge badge-soft">{hint}</span> : null}
              {rule.exclusive_group ? (
                <span className="badge badge-soft">из этой группы засчитывается одно — лучшее</span>
              ) : null}
            </span>
          ) : null}
          <a
            className="rule-source"
            href={rule.source.url}
            target="_blank"
            rel="noreferrer"
            onClick={(e) => e.stopPropagation()}
          >
            документ вуза{rule.source.page ? `, стр. ${rule.source.page}` : ""}
          </a>
        </span>
      </label>
      {rule.variants.length > 1 ? (
        <div className="chip-group rule-variants" role="group" aria-label={`Что именно: ${ruleTitle(rule)}`}>
          {rule.variants.map((v) => (
            <button
              key={v}
              type="button"
              className={`chip ${on && variant === v ? "chip-on" : ""}`}
              aria-pressed={on && variant === v}
              onClick={() => onChange({ on: true, variant: v })}
            >
              {VARIANT_LABEL[v] ?? v}
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}

/** Список вузов с правилами баллов: тот же запрос и в вкладке, и в предзагрузке при старте сайта. */
export const extraUniversitiesQuery = {
  queryKey: ["extra-universities"],
  queryFn: getExtraUniversities,
  staleTime: Infinity,
} as const;

/** true, только если flag держится дольше delay: короткая загрузка не мигает заглушкой. */
function useLasting(flag: boolean, delay = 300): boolean {
  const [lasting, setLasting] = useState(false);
  useEffect(() => {
    if (!flag) {
      setLasting(false);
      return;
    }
    const timer = setTimeout(() => setLasting(true), delay);
    return () => clearTimeout(timer);
  }, [flag, delay]);
  return flag && lasting;
}

/** Вкладка «Баллы»: выбрать вуз, отметить ГТО, аттестат и другие достижения — увидеть баллы. */
export function ExtraPointsView({ active }: { active: boolean }) {
  const [uid, setUid] = useState<number | null>(null);
  const [picked, setPicked] = useState<Record<string, Picked>>({});
  const [kind, setKind] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  // список заранее кладёт в кэш OlympApp при старте сайта: к первому заходу во вкладку он уже есть
  const unis = useQuery({ ...extraUniversitiesQuery, enabled: active });
  // все вузы базы, тот же кэш, что во вкладке «Вузы»: кнопки только с разобранными правилами
  // читались как полный список
  const allUnis = useQuery({ queryKey: ["universities"], queryFn: getUniversities, enabled: active, staleTime: Infinity });
  const choices = useMemo(
    () => pointsUniversities(allUnis.data?.items ?? [], unis.data?.items ?? []),
    [allUnis.data, unis.data],
  );
  const chosen = choices.find((c) => c.id === uid) ?? null;
  // список вузов показываем, когда пришли и правила: иначе у вуза мелькнуло бы «баллы ещё не разобраны»
  const loadingUnis = unis.isLoading || allUnis.isLoading;
  const slowUnis = useLasting(loadingUnis);
  const ready = choices.filter((c) => c.rules > 0);
  const queryClient = useQueryClient();
  const rulesQ = useQuery({
    queryKey: ["extra-rules", uid],
    // сумма «0 баллов» приходит вместе с правилами: карточка суммы и список появляются разом,
    // без заглушки в карточке на долю секунды (ошибку суммы покажет сама карточка)
    queryFn: async () => {
      const rules = await getExtraRules(uid!);
      await queryClient.prefetchQuery(scoreQuery(uid!, []));
      return rules;
    },
    enabled: uid !== null && (chosen?.rules ?? 0) > 0,
    staleTime: Infinity,
  });
  const slowRules = useLasting(uid !== null && rulesQ.isLoading);
  const rules = rulesQ.data?.rules ?? [];
  const admissionYear = rulesQ.data?.admission_year ?? new Date().getFullYear();
  // фильтр и поиск — только длинным спискам (у МИФИ больше сотни правил); у ВШЭ и ИТМО
  // список короче, а девять кнопок типов над ним только путали
  const long = rules.length > 30;
  const kinds = useMemo(() => [...new Set(rules.map((r) => KIND_LABEL[r.kind] ?? r.kind))], [rules]);
  const needle = query.trim().toLowerCase();
  const shown = rules.filter(
    (r) => (!kind || (KIND_LABEL[r.kind] ?? r.kind) === kind) && (!needle || ruleTitle(r).toLowerCase().includes(needle)),
  );

  const pickUniversity = (id: number) => {
    setUid(id);
    setPicked({});
    setKind(null);
    setQuery("");
  };

  return (
    <div className="space-y-3">
      <p className="field-note">
        ГТО, аттестат с отличием, спорт, волонтёрство: вуз прибавляет эти баллы к сумме ЕГЭ, обычно не больше 10. Выбери вуз
        и отметь, что у тебя есть.
      </p>
      {slowUnis ? <Skeleton /> : null}
      {/* ошибка предзагрузки при старте сайта видна, только когда вкладку открыли */}
      {active && unis.error ? <LoadError message={friendlyError(unis.error)} onRetry={() => void unis.refetch()} /> : null}
      {active && unis.data && unis.data.items.length === 0 ? (
        <EmptyState icon="🏅" title="Пока нет данных" text="Баллы за достижения ещё не загружены." />
      ) : null}
      {!loadingUnis && choices.length > 0 ? (
        <Combo<PointsUniversity>
          id="combo-points-university"
          ariaLabel="Вуз для подсчёта баллов"
          placeholder="Выбери вуз"
          searchPlaceholder="Поиск вуза…"
          value={chosen?.name ?? null}
          onSearch={(q) =>
            filterUniversities(choices, q).map((u) => ({
              key: u.id,
              value: u,
              label: u.name,
              content: (
                <>
                  <span>{u.name}</span>
                  <span className="meta">
                    {u.rules > 0
                      ? `${u.rules} ${plural(u.rules, "правило", "правила", "правил")} начисления баллов`
                      : "баллы ещё не разобраны"}
                  </span>
                </>
              ),
            }))
          }
          onPick={(item) => pickUniversity(item.value.id)}
        />
      ) : null}
      {chosen && chosen.rules === 0 ? (
        <EmptyState
          icon="🏅"
          title="Баллы этого вуза ещё не разобраны"
          text={`Это не значит, что вуз их не начисляет: правила есть в документах приёмной комиссии. Посчитать уже можно для: ${ready
            .map((u) => u.name)
            .join(", ")}.`}
        />
      ) : null}
      {slowRules ? <Skeleton /> : null}
      {rulesQ.error ? <LoadError message={friendlyError(rulesQ.error)} onRetry={() => void rulesQ.refetch()} /> : null}
      {uid !== null && rulesQ.data ? (
        <>
          <Total universityId={uid} admissionYear={admissionYear} rules={rules} picked={picked} />
          <p className="field-note">Отметь, что у тебя есть, — сумма выше пересчитается сама.</p>
          {long && kinds.length > 1 ? (
            <div className="chip-group" role="group" aria-label="Тип достижения">
              {[null, ...kinds].map((k) => (
                <button
                  key={k ?? "all"}
                  type="button"
                  className={`chip ${kind === k ? "chip-on" : ""}`}
                  aria-pressed={kind === k}
                  onClick={() => setKind(k)}
                >
                  {k ?? "Все"}
                </button>
              ))}
            </div>
          ) : null}
          {long ? (
            <input
              className="table-filter w-full"
              placeholder="Найти достижение, например «ГТО» или «олимпиада»"
              aria-label="Поиск достижения"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          ) : null}
          {shown.length === 0 ? <p className="field-note">Ничего не найдено.</p> : null}
          {shown.map((r) => (
            <RuleCard
              key={r.id}
              rule={r}
              admissionYear={admissionYear}
              picked={picked[r.id]}
              onChange={(p) => setPicked({ ...picked, [r.id]: p })}
            />
          ))}
        </>
      ) : null}
    </div>
  );
}
