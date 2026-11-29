from olymp_api.schemas import ResponseModel


class ExtractionScore(ResponseModel):
    """Один способ получить таблицу льгот, сверенный с эталоном по документам вузов."""

    documents: int
    records: int  # строк в эталоне
    precision: float  # доля найденных строк, которые есть в эталоне
    recall: float  # доля строк эталона, которые найдены
    who: float | None  # верно ли указано, кому льгота (победителям или и призёрам)
    precision_low: float | None = None  # границы 95% интервала (Уилсон), если есть metrics.json
    precision_high: float | None = None
    recall_low: float | None = None
    recall_high: float | None = None
    role_wrong: int | None = None  # ошибок в поле «кому» среди найденных строк
    role_checked: int | None = None  # сколько строк проверено на «кому»
    role_wrong_high: float | None = None  # верхняя граница доли ошибок «кому»


class ExtractionSet(ResponseModel):
    old_table: ExtractionScore | None  # прежняя таблица из XLSX
    extraction: ExtractionScore | None  # извлечение из самих документов вузов


class ExtractionQuality(ResponseModel):
    development: ExtractionSet  # эталон, на котором настраивали извлечение
    holdout: ExtractionSet  # отложенные страницы, на них извлечение не настраивали


class WithoutTable(ResponseModel):
    id: int
    name: str


class Coverage(ResponseModel):
    universities: int  # вузы, по которым мы собирали льготы (с таблицей или без неё)
    with_table: int  # из них с таблицей льгот
    without_table: list[WithoutTable]  # собирали, но таблицы нет
    # всего вузов в справочнике: вузы с льготами в базе и вузы из панели мониторинга без данных
    directory: int
    directory_only: int  # из справочника без данных о льготах (нужен документ вуза)
    layers: dict[str, int]  # слой -> число строк льгот (без исходного перечисления)


class Freshness(ResponseModel):
    built_at: str | None
    rsosh_list: str | None  # когда загружен перечень РСОШ 2026/27
    documents_checked_from: str | None  # самая давняя проверка ссылок на документы вузов
    documents_checked_to: str | None  # самая свежая


class ReportsPeriod(ResponseModel):
    received: int
    fixed: int  # ошибка подтвердилась и исправлена
    correct: int  # данные оказались верными
    median_hours: float | None  # медиана от жалобы до решения


class ReportsQuality(ResponseModel):
    total: ReportsPeriod
    days_30: ReportsPeriod


class AssistantModel(ResponseModel):
    model: str
    cases: int | None
    passed_share: float | None
    error_share_raw: float | None  # ошибок факта до проверки кодом
    error_share_final: float | None  # и после неё
    answer_p95: float | None  # секунд до полного ответа, 95-й перцентиль
    cost_per_answer: float | None  # долларов
    gate_passed: bool | None  # прошла порог включения


class AssistantQuality(ResponseModel):
    model: str
    date: str | None
    cases: int | None
    passed_share: float | None
    error_share: float | None  # ответов с ошибкой факта после проверки
    error_share_raw: float | None = None  # то же до проверки кодом
    fabrication: float | None  # выдумок там, где данных нет
    answer_p50: float | None  # секунд до полного ответа, медиана
    cost_per_answer: float | None
    models: list[AssistantModel]  # все прогоны сравнения моделей


class RagMode(ResponseModel):
    mode: str  # fts | vector | hybrid
    label: str
    hit5: float  # доля вопросов, где нужный документ в первой пятёрке


class RagCoverage(ResponseModel):
    passages: int | None
    documents: int | None
    universities: int | None
    universities_with_documents: int | None
    university_documents_listed: int | None
    university_documents_indexed: int | None


class RagQuality(ResponseModel):
    questions: int | None  # вопросов, на которые в базе есть ответ
    mode: str | None  # режим, который работает у пользователей
    hit5: float | None
    modes: list[RagMode]
    before_hit5: float | None  # прежний текстовый поиск
    before_label: str | None
    coverage: RagCoverage | None


class Reach(ResponseModel):
    universities: int
    benefit_rows: int  # строк льгот, видимых на сайте


class Monitoring(ResponseModel):
    share: float  # доля олимпиадников, поступающих по льготам, в вузы из нашей базы
    year: int
    source: str | None


class Quality(ResponseModel):
    extraction: ExtractionQuality
    coverage: Coverage
    freshness: Freshness
    reports: ReportsQuality
    assistant: AssistantQuality | None
    rag: RagQuality | None = None
    reach: Reach | None = None
    monitoring: Monitoring | None = None
