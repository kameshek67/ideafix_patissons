import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { OlympApp } from "./OlympApp";

const uni = (id: number, name: string, benefits: number, tableRows = benefits) => ({
  id,
  name,
  short_name: name,
  region: "Москва",
  city: "Москва",
  note: "",
  region_group: "Москва",
  source: "benefits",
  head_name: null,
  nicknames: [],
  programs: 3,
  bvi: benefits,
  sto: 0,
  benefits,
  table_rows: tableRows,
});

// вуз только из справочника: направлений и льгот в базе нет
const catalogOnly = (id: number, name: string, headName: string | null = null) => ({
  ...uni(id, name, 0),
  city: "Томск",
  region: "Томская область",
  region_group: "Регионы",
  source: "monitoring",
  head_name: headName,
  programs: 0,
});

const routes: Record<string, unknown> = {
  "/api/v1/universities": {
    count: 4,
    items: [
      uni(1, "МФТИ", 2, 0),
      uni(2, "МГУ", 120),
      catalogOnly(3, "Томский государственный университет систем управления"),
      catalogOnly(4, "ТУСУР — Северский филиал", "Томский государственный университет систем управления"),
    ],
    regions: ["Москва", "Регионы"],
  },
  "/api/v1/olympiads": { count: 0, items: [] },
};

beforeEach(() => {
  localStorage.setItem("olymp.onboarding.v1", "done");
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: Request | string) => {
      const url = new URL(typeof input === "string" ? input : input.url, "http://localhost");
      const body = routes[url.pathname];
      return new Response(JSON.stringify(body ?? {}), { status: body ? 200 : 404, headers: { "content-type": "application/json" } });
    }),
  );
});

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
});

function renderApp() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <OlympApp />
    </QueryClientProvider>,
  );
}

describe("нет данных вместо нулей", () => {
  it("у вуза без таблицы льгот в списке написано «нет таблицы льгот», а не «0 БВИ»", async () => {
    renderApp();
    await waitFor(() => expect(screen.getByText("Популярные:")).toBeTruthy());
    await new Promise((r) => setTimeout(r, 100));
    fireEvent.click(screen.getByLabelText("Вуз"));
    await waitFor(() => expect(document.querySelector("#combo-university .combo-list")?.textContent).toContain("МФТИ"));
    const items = [...document.querySelectorAll("#combo-university .combo-item")].map((e) => e.textContent ?? "");
    const mipt = items.find((t) => t.includes("МФТИ"))!;
    const msu = items.find((t) => t.includes("МГУ"))!;
    expect(mipt).toContain("нет таблицы льгот");
    expect(mipt).not.toContain("БВИ");
    expect(msu).toContain("БВИ: 120"); // подпись перед числом: «120 БВИ» читалось как 120 вузов
    expect(msu).not.toContain("по 100");
  });

  it("под заголовком сказано, к какой кампании относятся данные", () => {
    renderApp();
    const note = document.querySelector("#campaign-note")!.textContent!;
    expect(note).toContain("приёмной кампании 2026");
    expect(note).toContain("Правила 2027");
  });

  async function openList() {
    renderApp();
    await waitFor(() => expect(screen.getByText("Популярные:")).toBeTruthy());
    await new Promise((r) => setTimeout(r, 100));
    fireEvent.click(screen.getByLabelText("Вуз"));
    await waitFor(() => expect(document.querySelector("#combo-university .combo-list")?.textContent).toContain("МФТИ"));
    return () => [...document.querySelectorAll("#combo-university .combo-item")].map((e) => e.textContent ?? "");
  }

  it("вуз из справочника стоит в списке ниже вузов с данными и подписан «нет данных о льготах»", async () => {
    const items = (await openList())();
    expect(items.map((t) => t.slice(0, 10))).toEqual(["МФТИ", "МГУ", "Томский го", "ТУСУР — Се"].map((t) => expect.stringContaining(t)));
    const tomsk = items.find((t) => t.startsWith("Томский"))!;
    expect(tomsk).toContain("нет данных о льготах");
    expect(tomsk).not.toContain("БВИ");
    expect(tomsk).not.toContain("0 направлений");
  });

  it("у вуза без данных — понятный экран и кнопка с подставленным вузом", async () => {
    await openList();
    fireEvent.click([...document.querySelectorAll("#combo-university .combo-item")].find((e) => e.textContent?.startsWith("Томский"))!);

    const screenText = document.querySelector("#university-no-data")!.textContent!;
    expect(screenText).toContain("Пока нет информации о льготах этого вуза");
    expect(screenText).toContain("оставь ссылку на документ о льготах олимпиадникам");
    expect(screenText).toContain("Это не значит, что льготы нет");
    expect((screen.getByLabelText("Направление") as HTMLButtonElement).disabled).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: "Оставить ссылку на документ" }));
    const dialog = await screen.findByRole("dialog", { name: "Предложить вуз или документ" });
    expect(dialog.textContent).toContain("Предложить вуз или документ");
    expect(dialog.querySelector("#suggest-university")?.textContent).toContain("Томский государственный университет систем управления");
  });

  it("филиал находится по названию головного вуза", async () => {
    await openList();
    fireEvent.change(document.querySelector("#combo-university .combo-search")!, { target: { value: "Томский государственный" } });
    await waitFor(() => {
      const names = [...document.querySelectorAll("#combo-university .combo-item")].map((e) => e.textContent ?? "");
      expect(names.some((t) => t.startsWith("ТУСУР — Северский филиал"))).toBe(true);
    });
  });
});
