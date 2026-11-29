import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QualityView } from "./QualityView";

const score = (over: object) => ({ documents: 6, records: 543, precision: 0.9, recall: 0.74, who: 1, ...over });
const intervals = {
  precision_low: 0.8677,
  precision_high: 0.9237,
  recall_low: 0.6999,
  recall_high: 0.7737,
  role_wrong: 0,
  role_checked: 401,
  role_wrong_high: 0.0095,
};
const rag = {
  questions: 51,
  mode: "hybrid",
  hit5: 0.686,
  modes: [
    { mode: "fts", label: "текст", hit5: 0.451 },
    { mode: "vector", label: "вектор", hit5: 0.569 },
    { mode: "hybrid", label: "гибрид", hit5: 0.686 },
  ],
  before_hit5: 0.18,
  before_label: "прежний текстовый поиск",
  coverage: { passages: 5865, documents: 219, universities: 44, universities_with_documents: 17, university_documents_listed: 95, university_documents_indexed: 62 },
};
const assistantFull = {
  model: "vendor/model-x",
  date: "2026-11-27",
  cases: 69,
  passed_share: 0.68,
  error_share: 0,
  error_share_raw: 0.151,
  fabrication: 0,
  answer_p50: 6.5,
  cost_per_answer: null,
  models: [],
};
const period = { received: 0, fixed: 0, correct: 0, median_hours: null };

const full = {
  extraction: {
    development: {
      old_table: score({ documents: 10, records: 1000, precision: 0.15, recall: 0.13, who: 0.92 }),
      extraction: score({ documents: 10, records: 1000, precision: 0.9979, recall: 0.953 }),
    },
    holdout: {
      old_table: score({ precision: 0.004, recall: 0.018 }),
      extraction: score({}),
    },
  },
  coverage: {
    universities: 39,
    with_table: 36,
    directory: 628,
    directory_only: 589,
    without_table: [
      { id: 1, name: "Вуз без таблицы А" },
      { id: 2, name: "Вуз без таблицы Б" },
      { id: 3, name: "Вуз без таблицы В" },
    ],
    layers: { detailed: 5000, derived: 2000 },
  },
  freshness: {
    built_at: "2026-11-26T10:00:00",
    rsosh_list: "2026-11-26",
    documents_checked_from: "2026-09-24",
    documents_checked_to: "2026-10-30",
  },
  reports: {
    total: { received: 10, fixed: 4, correct: 3, median_hours: 5.2 },
    days_30: period,
  },
  assistant: null as unknown,
};

let body: unknown = full;
let status = 200;

beforeEach(() => {
  body = structuredClone(full);
  status = 200;
  vi.stubGlobal(
    "fetch",
    vi.fn(
      async () =>
        new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } }),
    ),
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function renderView() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <QualityView />
    </QueryClientProvider>,
  );
}

async function findById(id: string): Promise<HTMLElement> {
  return waitFor(() => {
    const el = document.getElementById(id);
    if (!el) throw new Error(`нет #${id}`);
    return el;
  });
}

describe("QualityView: главные цифры", () => {
  const withEverything = () => {
    (body as typeof full).extraction.holdout.extraction = score(intervals) as never;
    Object.assign(body as object, {
      assistant: assistantFull,
      rag,
      reach: { universities: 44, benefit_rows: 63275 },
      monitoring: { share: 0.8302, year: 2024, source: "панель мониторинга НИУ ВШЭ" },
    });
  };

  it("шесть крупных цифр с подписями и строкой «как считали»", async () => {
    withEverything();
    renderView();
    const hero = await findById("quality-hero");
    expect(hero.querySelectorAll(".q-stat").length).toBe(6);
    const text = (id: string) => document.getElementById(id)!.textContent!;
    expect(text("quality-stat-extraction")).toContain("90%");
    expect(text("quality-stat-extraction")).toContain("полнота — 74% (70–77%)");
    expect(text("quality-stat-extraction")).toContain("интервал 87–92%");
    expect(text("quality-stat-who")).toContain("0из 401");
    expect(text("quality-stat-who")).toContain("не больше 1%");
    expect(text("quality-stat-assistant")).toContain("0%");
    expect(text("quality-stat-assistant")).toContain("до проверки15%");
    expect(text("quality-stat-rag")).toContain("69%");
    expect(text("quality-stat-rag")).toContain("было18%");
    expect(text("quality-stat-reach")).toContain("44вуза");
    expect(text("quality-stat-reach")).toContain("63 тыс. строк льгот");
    expect(text("quality-stat-monitoring")).toContain("83%");
    expect(text("quality-stat-monitoring")).toContain("НИУ ВШЭ, 2024 год");
  });

  it("карточки без данных не показываются", async () => {
    renderView();
    await findById("quality-hero");
    expect(document.querySelectorAll("#quality-hero .q-stat").length).toBe(1);
    expect(document.getElementById("quality-stat-extraction")).toBeTruthy();
    expect(document.getElementById("quality-stat-who")).toBeNull();
    expect(document.getElementById("quality-stat-rag")).toBeNull();
    expect(document.getElementById("quality-rag")).toBeNull();
  });

  it("блок поиска: столбики по режимам и «было», покрытие", async () => {
    withEverything();
    renderView();
    const block = await findById("quality-rag");
    const meters = [...block.querySelectorAll("[role=meter]")].map((m) => [m.getAttribute("aria-label"), m.getAttribute("aria-valuenow")]);
    expect(meters).toEqual([
      ["прежний текстовый поиск", "18"],
      ["текст", "45"],
      ["вектор", "57"],
      ["гибрид", "69"],
    ]);
    const flat = block.textContent!.replace(/\s/g, " ");
    expect(flat).toContain("Фрагментов в поиске5 865");
    expect(flat).toContain("Вузов с документами в поиске17 из 44");
    expect(flat).toContain("Документов вузов в поиске62 из 95");
    expect(flat).toContain("на 51 вопрос");
  });

  it("без прежнего результата поиск показывает только режимы", async () => {
    withEverything();
    Object.assign((body as { rag: object }).rag, { before_hit5: null, before_label: null });
    renderView();
    const block = await findById("quality-rag");
    expect(block.querySelectorAll("[role=meter]").length).toBe(3);
    expect(document.getElementById("quality-rag-note")).toBeNull();
    expect(document.querySelectorAll("#quality-stat-rag .q-pair").length).toBe(0);
  });
});

describe("QualityView", () => {
  it("показывает старую таблицу и извлечение на отложенных страницах, с оговоркой про выборку", async () => {
    renderView();
    const section = await findById("quality-extraction");
    expect(within(section).getByLabelText("Старая таблица").getAttribute("aria-valuenow")).toBe("2");
    expect(within(section).getByLabelText("Извлечение из документов").getAttribute("aria-valuenow")).toBe("74");
    const note = document.getElementById("quality-extraction-note")!;
    expect(note.textContent).toContain("Проверено на 6 документах, 543 записях");
    expect(note.textContent).toContain("Это выборка");
    expect(note.textContent).toContain("95%");
  });

  it("вузы без таблицы свёрнуты, слои названы по-русски", async () => {
    renderView();
    await screen.findByText("Вузы с таблицей льгот");
    expect(screen.getByText("36 из 39")).toBeTruthy();
    // вузов в справочнике больше, чем вузов с собранными льготами: считаем их отдельно
    const directory = document.getElementById("quality-directory")!;
    expect(directory.textContent).toContain("Всего вузов в справочнике: 628");
    expect(directory.textContent).toContain("По ещё 589 льготы пока не собраны");
    const details = document.getElementById("quality-without-table") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(details.textContent).toContain("Без таблицы: 3 вуза");
    expect(screen.getByText("таблицы вузов (олимпиада × профиль)")).toBeTruthy();
  });

  it("жалобы: числа и время; нет жалоб — так и пишем", async () => {
    renderView();
    const reports = await findById("quality-reports");
    expect(reports.textContent).toContain("Решаем обычно за5 ч");
    // «Жалоб — не было» в одной строке: подпись слева, значение справа
    const row = [...reports.querySelectorAll("dt")].find((dt) => dt.textContent === "Жалоб")!.parentElement!;
    expect(row.querySelector("dd")!.textContent).toBe("не было");
  });

  it("блок помощника есть только при наличии оценки", async () => {
    renderView();
    await screen.findByText("Когда обновляли");
    expect(document.getElementById("quality-assistant")).toBeNull();
    cleanup();
    (body as { assistant: unknown }).assistant = {
      model: "vendor/model-x",
      date: "2026-11-27",
      cases: 120,
      passed_share: 0.93,
      error_share: 0.02,
      fabrication: 0,
      answer_p50: 6.5,
      cost_per_answer: null,
      models: [
        { model: "vendor/small", cases: 5, passed_share: 0.4, error_share_raw: 0.5, error_share_final: 0, answer_p95: 34.2, cost_per_answer: 0.0234, gate_passed: false },
        { model: "vendor/model-x", cases: 69, passed_share: 0.68, error_share_raw: 0.15, error_share_final: 0, answer_p95: 14.1, cost_per_answer: 0.0044, gate_passed: true },
      ],
    };
    renderView();
    const block = await findById("quality-assistant");
    expect(block.textContent).toContain("vendor/model-x");
    expect(block.textContent).toContain("93%");
    expect(block.textContent).toContain("Проверено на 120 вопросах, 27 ноября 2026");
    // сравнение моделей: полный прогон выше пробного, выбранная выделена
    const rows = [...document.querySelectorAll("#quality-models tbody tr")];
    expect(rows.map((r) => r.querySelector("th")!.textContent)).toEqual([
      "vendor/model-xвыбрана",
      "vendor/smallпредварительно, 5 вопросовпорог включения не прошла",
    ]);
    expect(rows[0]!.className).toContain("is-selected");
    expect(rows[0]!.textContent).toContain("15% → 0%");
    expect(rows[0]!.textContent).toContain("$0,0044");
    expect(rows[0]!.textContent).toContain("14,1 с");
  });

  it("без файлов оценки страница работает и честно говорит об этом", async () => {
    const empty = { old_table: null, extraction: null };
    (body as typeof full).extraction = { development: empty, holdout: empty } as never;
    (body as { freshness: unknown }).freshness = { built_at: null, rsosh_list: null, documents_checked_from: null, documents_checked_to: null };
    renderView();
    await screen.findByText(/Оценки точности пока нет/);
    expect(screen.getAllByText("нет данных").length).toBe(3);
  });

  it("ошибка загрузки — понятный текст и повтор", async () => {
    status = 500;
    renderView();
    await screen.findByText(/Сервер сейчас не отвечает/);
    expect(screen.getByRole("button", { name: "Повторить" })).toBeTruthy();
  });
});
