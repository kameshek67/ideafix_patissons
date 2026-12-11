"use client";

import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import {
  friendlyError,
  getByProgram,
  getGoalOlympiads,
  getPrograms,
  type GoalOlympiad,
  type GoalOlympiads,
  type ProgramItem,
  type UniversityItem,
} from "@/lib/api";
import { fmt, place, plural } from "@/lib/format";
import {
  coverageLabels,
  egeLabel,
  goalTitle,
  MAX_GOAL_PROGRAMS,
  PRIZE_2027,
  whoLabel,
} from "@/lib/goals";
import { NOT_IN_LIST_BADGE, NOT_IN_LIST_HINT } from "@/lib/rsosh";
import { Combo, type ComboItem } from "./Combo";
import { IconChevronRight, IconCloseModal } from "./icons";
import { IlluState, LoadError, Note, Skeleton } from "./ui";

const START =
  "Добавь до трёх направлений, куда хочешь поступить, можно из разных вузов. Покажем олимпиады, которые дают на них БВИ или 100 баллов.";
const EMPTY_RESULT = "Выбери вуз и направление — получи список олимпиад с льготами";

interface Props {
  universities: UniversityItem[];
  /** тап по олимпиаде: экран олимпиады с выбранным профилем */
  goToOlympiad: (
    id: number,
    name: string,
    profileId: number | null,
    label: string,
  ) => void;
  /** направление, с которого начать (из ответа помощника); подставляется один раз при открытии */
  presetProgramId?: number | null;
  /** фильтр «Все / БВИ / 100 баллов» над вкладками */
  benefitType?: string;
}

/** Олимпиады под фильтр типа льготы: «БВИ» — только те, что дают БВИ хотя бы на одно направление. */
export function filterGoal(items: GoalOlympiad[], benefitType: string): GoalOlympiad[] {
  if (benefitType === "БВИ") return items.filter((i) => i.bvi_programs.length > 0);
  if (benefitType === "100 баллов") return items.filter((i) => i.hundred_programs.length > 0);
  return items;
}

export function GoalList({
  data,
  onPick,
  benefitType = "Все",
}: {
  data: GoalOlympiads;
  onPick: (item: GoalOlympiad) => void;
  benefitType?: string;
}) {
  const total = data.programs.length;
  const items = filterGoal(data.items, benefitType);
  if (!data.items.length) {
    return (
      <IlluState
        kind="uni"
        text="По этим направлениям в базе нет льгот по олимпиадам. Попробуй другие."
      />
    );
  }
  if (!items.length) {
    return <IlluState kind="uni" text={`Олимпиад с льготой «${benefitType}» здесь нет. Сними фильтр сверху.`} />;
  }
  return (
    <div className="card uni-list overflow-hidden" id="goal-list">
      <div className="list-caption">
        {`${fmt(items.length)} ${plural(items.length, "олимпиада", "олимпиады", "олимпиад")}`}
        {total > 1 ? ". Выше те, что подходят к нескольким направлениям сразу" : ""}
      </div>
      <ul className="goal-olympiads">
        {items.map((item) => {
          const ege = egeLabel(item);
          return (
            <li key={`${item.olympiad_id}-${item.profile_id ?? ""}`}>
              <button className="uni-row" type="button" onClick={() => onPick(item)}>
                <span className="uni-row-main">
                  <span className="uni-row-name block">{goalTitle(item)}</span>
                  <span className="uni-row-meta block">
                    {[whoLabel(item), item.level ? `уровень ${item.level}` : null, ege].filter(Boolean).join(" · ")}
                  </span>
                  <span className="uni-row-badges">
                    {coverageLabels(item, total).map((l) => (
                      <span key={l.type} className={l.type === "БВИ" ? "badge badge-bvi" : "badge badge-sto"}>
                        {l.text}
                      </span>
                    ))}
                    {item.prize_hundred_2027 ? (
                      <span className="badge badge-soft" title={PRIZE_2027}>
                        {PRIZE_2027}
                      </span>
                    ) : null}
                    {item.in_list_2026_27 ? null : (
                      <span className="badge badge-alt" title={NOT_IN_LIST_HINT}>
                        {NOT_IN_LIST_BADGE}
                      </span>
                    )}
                  </span>
                </span>
                <span className="uni-row-arrow">
                  <IconChevronRight />
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/** «Подобрать олимпиады под цель»: до трёх направлений (можно из разных вузов) и рейтинг олимпиад. */
export function GoalView({ universities, goToOlympiad, presetProgramId = null, benefitType = "Все" }: Props) {
  const queryClient = useQueryClient();
  const [university, setUniversity] = useState<UniversityItem | null>(null);
  const [programs, setPrograms] = useState<ProgramItem[]>([]);
  const ids = programs.map((p) => p.id);
  const full = programs.length >= MAX_GOAL_PROGRAMS;

  useEffect(() => {
    if (presetProgramId === null) return;
    let alive = true;
    void queryClient
      .fetchQuery({ queryKey: ["by-program", presetProgramId], queryFn: () => getByProgram(presetProgramId), staleTime: 60_000 })
      .then(({ program: p, university: u, total_benefits }) => {
        if (!alive) return;
        const item: ProgramItem = {
          id: p.id,
          code: p.code,
          faculty_or_direction: p.faculty_or_direction,
          profile_name: p.profile_name,
          note: p.note,
          source_sheet: p.source_sheet,
          source_url: p.source_url,
          university: u.name,
          university_id: u.id,
          university_short: u.short_name,
          region: u.region,
          region_group: u.region_group,
          benefits: total_benefits,
          bvi: 0,
          sto: 0,
          table_rows: 0,
        };
        setUniversity(universities.find((x) => x.id === u.id) ?? null);
        setPrograms([item]);
      })
      .catch(() => undefined); // не нашлось — экран остаётся пустым, выбрать можно вручную
    return () => {
      alive = false;
    };
    // только при открытии: экран пересоздаётся для каждого направления
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const goal = useQuery({
    queryKey: ["goal-olympiads", ids],
    queryFn: () => getGoalOlympiads(ids),
    enabled: ids.length > 0,
    staleTime: 60_000,
    // добавил или убрал направление: прежний рейтинг остаётся, пока считается новый
    placeholderData: keepPreviousData,
  });

  function universityItems(q: string): ComboItem<UniversityItem>[] {
    const needle = q.toLowerCase();
    return universities
      // вузы без направлений (только из справочника) для подбора не годятся
      .filter((u) => u.programs > 0 && (!needle || u.name.toLowerCase().includes(needle)))
      .map((u) => ({
        key: u.id,
        value: u,
        label: u.name,
        content: (
          <>
            <span>{u.name}</span>
            <span className="meta">{`${place(u)} · ${fmt(u.programs)} ${plural(u.programs, "направление", "направления", "направлений")}`}</span>
          </>
        ),
      }));
  }

  async function programItems(q: string): Promise<ComboItem<ProgramItem>[]> {
    if (!university) return [];
    const data = await queryClient.fetchQuery({
      queryKey: ["programs", university.id, q],
      queryFn: () => getPrograms(university.id, q),
      staleTime: 60_000,
    });
    return data.items
      .filter((p) => !ids.includes(p.id))
      .map((p) => ({
        key: p.id,
        value: p,
        label: p.faculty_or_direction,
        content: (
          <>
            <span>{p.faculty_or_direction}</span>
            <span className="meta">
              {p.code ? `${p.code} · ` : ""}
              {p.table_rows === 0 ? (
                "нет таблицы льгот"
              ) : (
                <>
                  <span className="text-bvi">{`БВИ: ${fmt(p.bvi)}`}</span>
                  {" · "}
                  <span className="text-sto">{`100 баллов: ${fmt(p.sto)}`}</span>
                </>
              )}
            </span>
          </>
        ),
      }));
  }

  return (
    <div className="space-y-3" id="goal-view">
      <div className="card p-4" id="goal-target">
        <div className="flex items-baseline justify-between gap-3">
          <h2 className="block-title">Куда хочешь поступить</h2>
          {/* key перезапускает анимацию счётчика при каждом добавлении или удалении */}
          <span className="card-kicker shrink-0" id="goal-count" key={programs.length}>
            {`${programs.length} из ${MAX_GOAL_PROGRAMS}`}
          </span>
        </div>
        {programs.length ? null : <p className="field-note mt-1">{START}</p>}

        {programs.length ? (
          <ol className="goal-picked" id="goal-programs" aria-label="Выбранные направления">
            {programs.map((p, i) => (
              <li key={p.id} className="goal-pick">
                <span className="goal-pick-num" aria-hidden="true">{i + 1}</span>
                <span className="goal-pick-text">
                  <span className="goal-pick-name">{p.faculty_or_direction}</span>
                  <span className="goal-pick-meta">{[p.university_short || p.university, p.code].filter(Boolean).join(" · ")}</span>
                </span>
                <button
                  type="button"
                  className="icon-btn goal-pick-remove"
                  title="Убрать из цели"
                  aria-label={`Убрать: ${p.university_short}, ${p.faculty_or_direction}`}
                  onClick={() => setPrograms((list) => list.filter((x) => x.id !== p.id))}
                >
                  <IconCloseModal />
                </button>
              </li>
            ))}
          </ol>
        ) : null}

        {full ? (
          <Note className="mt-3">Выбрано три направления. Чтобы добавить другое, убери одно из них.</Note>
        ) : (
          // направление выбирают после вуза: пока вуза нет, неактивное поле только путает
          <div className={university ? "grid sm:grid-cols-2 gap-2 mt-3" : "grid gap-2 mt-3"}>
            <Combo<UniversityItem>
              id="goal-combo-university"
              ariaLabel="Вуз цели"
              placeholder="Выбери вуз"
              searchPlaceholder="Поиск вуза…"
              value={university?.name ?? null}
              onSearch={universityItems}
              onPick={(item) => setUniversity(item.value)}
            />
            {university ? (
              <Combo<ProgramItem>
                id="goal-combo-program"
                ariaLabel="Направление цели"
                placeholder={programs.length ? "Добавь ещё направление" : "Добавь направление"}
                searchPlaceholder="Поиск направления или кода…"
                value={null}
                onSearch={programItems}
                onPick={(item) => setPrograms((list) => [...list, item.value])}
              />
            ) : null}
          </div>
        )}
      </div>

      <div id="goal-result" className="busy-line space-y-3" data-busy={goal.isPlaceholderData || undefined} aria-busy={goal.isPlaceholderData || undefined}>
        {!ids.length ? (
          <IlluState kind="uni" text={EMPTY_RESULT} />
        ) : goal.isPending ? (
          <Skeleton />
        ) : goal.error ? (
          <LoadError
            message={friendlyError(goal.error)}
            onRetry={() => void goal.refetch()}
          />
        ) : (
          <GoalList
            data={goal.data}
            benefitType={benefitType}
            onPick={(i) =>
              goToOlympiad(
                i.olympiad_id,
                i.short_name,
                i.profile_id ?? null,
                goalTitle(i),
              )
            }
          />
        )}
      </div>
    </div>
  );
}
