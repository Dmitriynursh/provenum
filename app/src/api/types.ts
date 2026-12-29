// Договор между окном и ядром. Файл ведёт ведущий: нужна правка — напишите ему.
// Точные числа приходят строкой, чтобы не терять знаки.

export type State = "clean" | "not_checked" | "warning" | "blocked" | "accepted";
export type FactStatus = "assumed" | "verified" | "confirmed" | "rejected" | "stale";
export type SendLevel = 1 | 2 | 3;
// Все отметки времени (…At) — UTC в виде 2026-12-26T03:28:00Z, окно переводит в пояс проекта.
export type Author = "user" | "agent" | "agent_edited_by_user";
export type Cell = string | number | boolean | null;
export type ColumnType = "text" | "integer" | "decimal" | "float" | "date" | "datetime" | "boolean" | "other";

export interface RpcError {
  code: string; // постоянный код: по нему окно выбирает перевод и следующее действие
  message: string; // для человека
  hint?: string;
  position?: number; // место в SQL, с нуля
  detail?: string; // needs_answer: id вопроса из FileInspect.issues
}

// --- программа и проекты
export interface Settings { language: "ru" | "en"; theme: "light" | "dark" | "system"; textSize?: "normal" | "large" | "larger"; style?: "signal" | "night" | "polosa"; followDark?: boolean; zoom?: number; notify?: boolean; hintsOff?: boolean } // нет textSize — normal
export interface AppInfo { version: string; settings: Settings; projects: ProjectCard[]; model: ModelStatus }
export interface ProjectCard { path: string; name: string; kind: "database" | "files" | "mixed" | "empty"; openedAt: string | null; missing: boolean; demo: boolean }
export interface Project {
  path: string; name: string; timezone: string; trusted: boolean; demo: boolean;
  sources: Source[]; analyses: AnalysisCard[]; dashboards: DashboardCard[];
  questions: number; // сколько вопросов ждёт человека
  notice?: string | null; // что человеку надо знать о проекте: например, учебные данные не загрузились
  canUndo: boolean; canRedo: boolean;
}

// --- источники
export interface PgConfig { host: string; port: number; database: string; user: string; ssl: "disable" | "prefer" | "require" | "verify-full" }
export interface Source {
  id: string; name: string; kind: "postgres" | "file";
  status: "ready" | "needs_password" | "unreachable" | "learning" | "file_missing";
  statusText: string;
  level: SendLevel; tables: number; hidden: string[]; // "схема.таблица.колонка"
  dataUntil: string | null; limits: { seconds: number; rows: number };
  readOnly: "yes" | "no" | "unknown"; warnings: string[];
  favorites: string[]; // «схема.таблица» или «схема.*» (вся схема): в списках выбора стоят первыми
  access?: { readable: number; total: number } | null; // сколько таблиц роль может читать; null — каталог ещё не читали
  pg?: PgConfig; file?: { path: string; sheet?: string; rows: number };
}
export interface TestReport {
  ok: boolean; error?: RpcError; server?: string; // «PostgreSQL 16.16»
  readOnly: "yes" | "no" | "unknown"; warnings: string[]; safeRoleSql?: string;
  extensions: { name: string; trusted: boolean }[];
  tables: { name: string; rows: number | null; comment: string; access: boolean }[]; // access false — у роли нет права читать
}
// Изучение таблицы идёт только по делу: при первом использовании в анализе или на дашборде либо по кнопке. no — ещё не изучали;
// yes — изучена; partial — часть шагов сорвалась, skipped называет какие (готовые фразы для человека).
export type LearnState = "no" | "yes" | "partial";
/** Строка списка для выбора данных: без колонок, чтобы список из тысяч таблиц открывался сразу. */
export interface TableCard { name: string; source: string; rows: number | null; comment: string; selected: boolean; access: boolean; learned: LearnState; columns: number; match?: string[] } // match — колонки, по которым таблица нашлась
export interface TableRef { source: string; name: string }
export interface TableInfo { access: boolean; name: string; source: string; rows: number | null; selected: boolean; comment: string; learned: LearnState; learnedAt?: string; skipped?: string[]; columns: { name: string; type: ColumnType; typeName?: string; unit: string | null; hidden: boolean; note: string; sample?: string | null }[] } // sample — значение для показа человеку, только у файлов; модели не уходит, в знания и журнал не пишется
// id — ключ ответа в FileImport.answers. required: чтение может изменить число или потерять строку, без ответа file.import отказывает
// (code: needs_answer, detail: id вопроса). headerRow 0 — строки названий в файле нет.
// reinspect: ответ меняет сами колонки или строки. После него окно зовёт file.inspect с answers и показывает новый вид,
// а file.import отказывает (code: conflict), если присланные колонки не соответствуют ответам: молча по-своему не читаем.
export interface FileIssue { id: string; code: string; message: string; column?: string; required: boolean; reinspect?: boolean; choices?: { id: string; label: string; example?: string }[] }
export interface FileInspect {
  path: string; name: string; sheets: string[]; sheet: string | null;
  headerRow: number; encoding?: string; delimiter?: string; decimal?: "," | ".";
  columns: { name: string; type: ColumnType; include: boolean }[];
  preview: Cell[][]; rows: number | null; // preview — строки файла как написаны
  loaded?: (Cell[] | null)[]; // те же строки, как они загрузятся при текущих ответах; null — строка не загрузится. Ячейка, которая ждёт обязательного ответа, — как написана
  previewAt?: number[]; // номер записи в файле для каждой строки preview: после первых строк идут те, о которых задан вопрос
  issues: FileIssue[];
  view?: string; // отпечаток вида (шапка, число и названия колонок); окно возвращает его в FileImport как есть
}
export interface FileImport { path: string; name: string; sheet: string | null; headerRow: number; encoding?: string; delimiter?: string; decimal?: "," | "."; columns: { name: string; type: ColumnType; include: boolean }[]; answers: Record<string, string>; view?: string }

// --- знания
export interface Fact { id: string; source: string; table: string; kind: "table" | "grain" | "key" | "relation" | "date" | "unit" | "measure" | "code" | "rule"; text: string; status: FactStatus; basis: string; affectsNumbers: boolean; uses?: number; note?: true; column?: string } // uses — сколько шагов анализов опирается на факт. note — написал человек (knowledge.note): читает модель, проверки не меняет; source и table пустые — весь проект
export interface HumanQuestion { id: string; text: string; basis: string; affects: string; options: { id: string; label: string; note?: string; freeText?: boolean }[]; answer?: QuestionAnswer | null; previous?: string | null }
// freeText — вариант «другое»: нужен note, его читает агент, на проверки он не влияет. previous — прежний ответ, если таблица изменилась и вопрос задан снова
export interface QuestionAnswer { option: string; label: string; note?: string; at: string; changed: string[] } // changed — что изменилось в знаниях, готовые фразы

/** Что изменит ответ: одна и та же величина при каждом варианте. Считается по данным, а не угадывается; нельзя посчитать честно — effect null. */
export interface AnswerEffect {
  measure: string; // что посчитано, для человека: «сумма amount по месяцам»
  options: { id: string; points: { label: string; value: string }[]; total: string }[]; // points пуст, если важен только итог; одинаковые подписи и порядок у всех вариантов
}

// --- анализ
/** Главное число для списка: то, что человек увидит первым, открыв анализ. spark — ряд по времени той же величины, не больше 24 точек, без неполных отрезков в конце. */
export interface Headline { display: string; label: string; state: State; spark?: number[] }
export interface AnalysisCard { id: string; title: string; state: State; stale: boolean; updatedAt: string; headline?: Headline | null; dashboards?: string[]; forDashboard?: string } // forDashboard — служебный анализ плиток дашборда, в списках не виден; dashboards — названия дашбордов, чьи плитки ссылаются на анализ
export interface Param { name: string; label?: string; type: "date_range" | "list" | "number" | "text" | "boolean"; value: ParamValue; options?: string[] } // name — имя в SQL, {{name}}: латиница, цифры и _, первой буква; label — подпись для человека на любом языке
export type ParamValue = { start: string; end: string; preset?: Preset } | string[] | string | number | boolean; // конец периода не входит
export interface Analysis { id: string; title: string; params: Param[]; steps: Step[]; state: State; stale: boolean; conversation: Turn[] }
export type ChartType = "number" | "line" | "bar" | "stacked" | "area" | "scatter" | "pie" | "table" | "heat" | "pivot" | "combo" | "funnel" | "waterfall" | "histogram" | "map"; // heat — таблица с заливкой: x — столбцы, series — строки, y[0] — значение
export interface Chart {
  type: ChartType; x?: string; key?: string; y: string[]; series?: string; limit?: number; other?: boolean;
  sort?: string; // query | value_desc | value_asc | label; другое значение из старых файлов читается как query
  lines?: string[]; // combo: какие колонки линией, y — столбцами
  total?: string; // waterfall: подпись строки с готовым итогом
  bins?: number; // histogram: желаемое число отрезков 5…50, нет — выбирает служба
  place?: string; lat?: string; lon?: string; // map: колонка страны либо широта и долгота
  rows?: string[]; cols?: string[]; // pivot: колонки строк и столбцов; значение — y[0]
  look?: Look;
}
// --- 0.4.0: оформление. Вид никогда не меняет число и не скрывает отметки
export type ColorKey = "c1" | "c2" | "c3" | "c4" | "c5" | "c6" | "c7" | "c8";
export interface NumberFormat { decimals?: number; scale?: "auto" | "none" | "thousand" | "million" | "billion"; percent?: boolean; unit?: string } // decimals 0…6; percent — показ доли; unit — только когда единица неизвестна
export type RuleOp = "gt" | "gte" | "lt" | "lte" | "between";
export interface ColorRule { column: string; op: RuleOp; value: string; to?: string; tone: "good" | "warn" | "bad" | "accent" } // числа десятичной строкой; to — верхняя граница between
export interface Look {
  names?: Record<string, string>; // имя колонки → подпись словами
  colors?: Record<string, ColorKey>; // ключ — значение ряда как в данных или имя колонки
  labels?: "none" | "last" | "all"; legend?: "auto" | "bottom" | "right" | "none";
  xTitle?: string; yTitle?: string; yMin?: string; yMax?: string; // десятичные строки
  format?: NumberFormat;
  horizontal?: boolean; // нет поля — как раньше: один ряд списком, несколько рядов стоя
  goal?: { value: string; label?: string };
  rules?: ColorRule[]; shade?: boolean; // shade — заливка шкалой
}
/** Почему устарело: изменилось знание (ответ на вопрос, описание колонки) или сам запрос, данные, период. */
export type StaleReason = "knowledge" | "changed";
export interface Step {
  id: string; name: string; title: string; kind: "text" | "sql";
  text?: string; // для text; у ответа агента числа — метки {{n1}} из refs
  refs?: Record<string, ValueRef>;
  sql?: string; source?: string; // id источника или "local"
  chart?: Chart; author: Author; reviewed: boolean;
  stale: boolean; staleReason?: StaleReason; state: State; findings: Finding[]; result: ResultInfo | null; error?: RpcError; // ещё не запускался: stale false, state not_checked, result null; ошибка выполнения: state blocked и error
  accepted: { check: string; reason: string; at: string }[];
}
export interface StepDraft { id?: string; after?: string | null; title?: string; kind: "text" | "sql"; text?: string; sql?: string; source?: string; chart?: Chart | null }
export interface Finding { id: string; result: State; title: string; message: string; fix: string; question?: string } // question — открытый вопрос о данных, ответ на который снимает сомнение (id из knowledge.list); нет вопроса или уже отвечен — поля нет
// dateStep — начало периода, доказанное запросом (date_trunc и подобное). По значениям не угадывается: нет поля — показываем полную дату.
// datetime с поясом приходит в поясе расчёта со смещением (2025-01-01T00:00:00+05:00): показываем как написано, по поясу компьютера не переводим.
export interface ResultColumn { name: string; type: ColumnType; unit: string | null; hidden: boolean; unitKey?: boolean; additive?: boolean; dateStep?: "year" | "quarter" | "month" | "week" | "day" } // hidden — значения не уходят модели; unitKey — колонка валюты или единицы: суммы разных значений на одной оси не сравнивают
export interface ResultInfo { ref: string; columns: ResultColumn[]; rows: number; truncated: boolean; executedAt: string; durationMs: number }
export interface ResultPage { ref: string; offset: number; rows: Cell[][]; index: number[]; total: number } // index — номера строк в исходном результате, не меняются от сортировки и отбора

// --- паспорт
export interface ValueRef { result: string; column: string; key: Record<string, Cell>; value?: Cell; display?: string; unit?: string | null; state?: State }
export interface Passport {
  value: Cell; display: string; title: string; state: State; verdict: string; // одно предложение: можно ли верить
  unit: string | null; source: string; executedAt: string; dataUntil: string | null;
  period: { column: string | null; start: string; end: string } | null;
  reading: string | null; // простыми словами, что посчитано: «количество строк движений», «сумма amount по каждому складу»; не выводится из запроса — null
  filters: string[]; tables: string[]; assumptions: string[];
  knowledge: { id: string; text: string; status: FactStatus }[];
  findings: Finding[]; accepted: { check: string; reason: string; at: string }[];
  sql: string; stepId: string | null; truncated: boolean;
  stale: boolean; staleReason?: StaleReason;
}

// --- агент
export type AgentMode = "ask" | "work";
export type Attach = { kind: "step" | "source" | "tile"; id: string } | { kind: "table"; id: string; source: string }; // table: id — имя таблицы как в TableCard.name
export interface PlanItem { id: string; text: string; status: "todo" | "doing" | "done" | "removed" }
export interface Activity { note?: string; id: string; kind: "query" | "read" | "check" | "fix" | "write" | "wait" | "think"; title: string; detail: string; status: "running" | "done" | "failed"; seconds: number | null; stepId?: string }
export interface Edit { id: string; stepId: string; stepTitle: string; before: StepDraft; after: StepDraft; status: "proposed" | "accepted" | "rejected"; reason: string }
export interface Turn { model?: string; replaces?: string;
  id: string; text: string; mode: AgentMode; startedAt: string;
  status: "running" | "waiting" | "answered" | "declined" | "limit" | "error" | "stopped";
  plan: PlanItem[]; activity: Activity[]; question: HumanQuestion | null; edits: Edit[];
  answer: { text: string; refs: Record<string, ValueRef>; assumptions: string[]; notDone: string[]; catalogOnly?: true; talkOnly?: true } | null; // catalogOnly — ответ о составе данных по названиям и описаниям, сами данные не читались
  tables?: TableRef[]; // таблицы, которыми человек ограничил этот вопрос; нет или пусто — весь источник
  dashboard?: string; // разговор на дашборде: его номер
  boards?: Board[]; // изменения дашборда, предложенные или сделанные этим ходом
  reason: string; reasonCode?: "turn_limit" | "month_limit" | "model_auth" | "model_connection" | "model_protocol"; usage: Usage;
}
/** Одно изменение дашборда словами службы; was — только то, что было другим. */
export interface BoardItem {
  id: string; op: "add_tile" | "change_tile" | "move_tile" | "remove_tile" | "add_page" | "rename_page" | "add_text" | "set_period"; title: string;
  tile?: string; type?: string; page?: string | null; size?: { w: number; h: number }; detail?: string; period?: { start: string; end: string };
  was?: { title?: string; type?: string; page?: string | null; size?: { w: number; h: number }; detail?: string; period?: { start: string; end: string } };
}
/** discarded — ход остановлен до решения; kept — что оставлено при отмене, потому что человек это потом менял. */
export interface Board { id: string; state: "proposed" | "applied" | "declined" | "discarded" | "undone"; items: BoardItem[]; kept?: string[] }
export interface Usage { steps: number; inputTokens: number; cachedTokens: number; outputTokens: number; money: string; currency: "USD"; seconds: number }

// --- модель
export interface ModelStatus { configured: boolean; provider: "anthropic" | "openai_compat" | null; model: string | null; baseUrl: string | null; hasKey: boolean; tested: boolean; missing: string[]; turnLimit: string; monthLimit: string; monthSpent: string; price: { input: string; cached: string; output: string } | null;
  connections?: ModelConnection[]; active?: { connection: string; model: string } | null } // верхние поля — действующая модель
export type ModelKind = "anthropic" | "openai" | "deepseek" | "local" | "custom";
export interface ModelPrice { input: string; cached: string; output: string } // доллары за миллион токенов
export interface ModelItem { id: string; price: ModelPrice | null; ownPrice: boolean; tested: boolean; missing: string[] } // ownPrice — цену вписал человек
export interface ModelConnection { id: string; kind: ModelKind; name: string; baseUrl: string | null; hasKey: boolean; models: ModelItem[] }
export interface ModelDraft { id?: string; kind: ModelKind; name?: string; baseUrl?: string; key?: string; models: { id: string; price?: ModelPrice }[] }
export interface ListedModel { id: string; name: string; price: ModelPrice | null }
// --- внешние инструменты (MCP): настройки программы, не проекта; ключей и значений переменных окно не видит
export interface McpTool { name: string; title: string; description: string; on: boolean; changed: boolean } // changed — сервер поменял описание, инструмент выключен до решения человека
export interface McpServer { id: string; name: string; kind: "command" | "http"; on: boolean; command: string; args: string[]; url: string; envNames: string[]; hasKey: boolean; tools: McpTool[] }
export interface McpDraft { id?: string; name: string; kind: "command" | "http"; on?: boolean; command?: string; args?: string[]; env?: Record<string, string>; url?: string; key?: string; forgetKey?: boolean }
export interface ModelConfig { provider: "anthropic" | "openai_compat"; model: string; baseUrl?: string; key?: string; turnLimit: string; monthLimit: string; price?: { input: string; cached: string; output: string } }

// --- дашборд по таблице без модели
export type Agg = "sum" | "avg" | "min" | "max" | "count";
export type Grain = "day" | "week" | "month" | "quarter" | "year";
export interface BuildOptions {
  table: string; source: string; title: string; // title — предложенное название дашборда
  dates: { column: string; label: string; from: string | null; until: string | null }[]; // первая — предлагаемая; пусто — дат нет, дашборд без времени
  grain: Grain | null;
  measures: { column: string; label: string; unit: string | null; agg: Agg; aggs: Agg[]; note?: string; suggested: boolean }[]; // note — почему предложено среднее, а не сумма
  dims: { column: string; label: string; distinct: number | null; suggested: boolean }[];
  moreDims?: { column: string; label: string }[]; counts?: string[]; // ещё колонки для разбивки; колонки, по которым можно считать разные значения
  warnings: string[]; // например «строки повторяются: сумма может быть завышена»
}
export interface BuildPlan { date: string | null; grain: Grain | null; period: { start: string; end: string } | null; measures: { column: string | null; agg: Agg }[]; dims: string[] } // column null — число строк; конец периода не входит

// --- технический журнал: ни значений, ни запросов, ни названий таблиц, колонок, файлов, серверов
export interface DiagReport { text: string; suggestedName: string }

// --- дашборд и выгрузка
export interface DashboardCard { id: string; title: string; state: State; stale: boolean; refreshedAt: string | null; headline?: Headline | null }
export interface Tile {
  kind?: "step" | "title" | "text"; text?: string; // нет поля — step; у title и text stepId и analysisId пустые, расчёта и состояния нет
  view?: Chart | null; // свой вид плитки; null или нет — как в анализе. chart — уже итоговый
  compare?: Compare | null; comparison?: Comparison | null; filters?: TileFilter[]; drill?: DrillRef;
  page?: string; main?: boolean; pick?: TilePick | null; kinds?: Partial<Record<ChartType, KindReason | null>> | null; ownSql?: boolean; // 0.5.0
  question?: string; id: string; stepId: string; analysisId: string; title: string; at: { x: number; y: number; w: number; h: number }; params: Record<string, string>; ignores: string[]; chart: Chart; result: ResultInfo | null; state: State; stale: boolean; staleReason?: StaleReason; error?: RpcError; preview: Cell[][] }
export interface Dashboard { pages?: DashPage[]; layout?: 1 | 2; filters?: DashFilter[]; id: string; title: string; params: Param[]; tiles: Tile[]; state: State; dataUntil: string | null; refreshedAt: string | null }
export interface DashPage { id: string; title: string }
/** Выбор кнопками: из чего собрана плитка. */
export interface TilePick { source: string; table: string; date: string | null; grain: Grain | null; measures: { column: string | null; agg: TileAgg }[]; dims: string[] }
export type TileAgg = Agg | "distinct";
/** Почему вид сейчас не подходит; null — подходит. */
export type KindReason = "units" | "hasSplit" | "needsSplit" | "needsDate" | "needsTwo" | "oneMeasure" | "oneSplit" | "needsSecond" | "tooMany" | "byDate" | "notAdditive";
export interface TileMade { tile: string; type: ChartType; calc: boolean; note?: { from: ChartType; to: ChartType; why: KindReason }; dashboard: Dashboard }
export interface ExportPreview { files: string[]; tables: { title: string; rows: number; columns: string[] }[]; warnings: string[]; hiddenColumns: string[] }

// --- 0.4.0: дашборд
export type Preset = "today" | "yesterday" | "last_7" | "last_30" | "this_month" | "prev_month" | "this_quarter" | "prev_quarter" | "this_year" | "prev_year" | "last_12_months"; // this_* — с начала отрезка по сегодня включительно
export interface FilterTarget { source: string; table: string; column: string }
export interface DashFilter { id: string; label: string; targets: FilterTarget[]; values: Cell[] } // values пуст — не действует; null в values — «пусто»
export interface TileFilter { id: string; applied: boolean; reason?: string } // id фильтра или "pick"; reason — почему не действует
/** Временное состояние экрана: в файл дашборда не пишется. */
export interface PickRef { tile: string; column: string; value: Cell } // щелчок: плитка, колонка графика, значение
export interface DrillRef { grain: "quarter" | "month" | "week" | "day"; start: string; end: string } // конец не входит
export interface Live { picks?: PickRef[]; drill?: Record<string, DrillRef> }
export type CompareWith = "previous" | "year" | "plan";
export interface Compare { with: CompareWith; plan?: { value: string } | { analysisId: string; stepId: string; column: string } }
export interface Comparison {
  with: CompareWith; label: string; // «к октябрю 2026», «к плану»
  base: Cell; display: string; // с чем сравниваем
  delta: string | null; deltaDisplay: string | null; percent: string | null; // десятичные строки; percent null — делить нельзя, reason говорит почему
  period?: { start: string; end: string }; partialDays?: number; // сравнение за столько же дней от начала периода
  ref?: string; reason?: string; state: State; // ref — результат, из которого взято число сравнения
  points?: { x: Cell; y: Cell }[]; // для линии: значения прошлого периода по местам нынешнего
}
export interface FilterValues { values: { value: Cell; count: number }[]; more: boolean }
export interface FilterColumn { label: string; targets: FilterTarget[]; distinct: number | null; tiles: string[] } // tiles — на какие плитки подействует
export interface Pivot {
  rows: Cell[][]; cols: Cell[][]; // ключи строк и столбцов по порядку
  cells: (Cell | null)[][]; at: (number | null)[][]; // at — номер строки результата для паспорта
  totals: { rows: Cell[]; cols: Cell[]; grand: Cell } | null; totalsReason?: string; more: boolean; // more — строк или столбцов больше, чем показано
}
export interface Bins { edges: string[]; counts: number[]; nulls: number; total: number; truncated: boolean } // counts[i] — от edges[i] до edges[i+1], правая граница входит только у последнего
/** Водопад: слагаемые по подписи и итог. Строка с подписью Chart.total — итог из данных (check сверяет слагаемые с ним); нет строки — итог считает служба. */
export interface Waterfall {
  steps: { label: Cell; value: Cell; at: number }[]; total: Cell; totalFrom: "data" | "computed"; totalAt?: number; // at — номер строки результата для паспорта
  check: { expected: Cell; sum: Cell; diff: Cell; ok: boolean } | null; note?: string; truncated: boolean; more: boolean;
}
export interface RowsBehind {
  columns: ResultColumn[]; rows: Cell[][]; more: boolean; total: number;
  check: { kind: "sum" | "count"; number: string; rows: string; ok: boolean } | null; checkNote?: string; // null — сверить нельзя, checkNote почему
}

// --- журнал
export interface JournalTurn { id: string; analysisId: string; dashboardId?: string; text: string; status: Turn["status"]; startedAt: string; usage: Usage; queries: number; sentSummary: string }
export interface SentItem { at: string; model: string; level: SendLevel; tokens: number; content: string }

type Op = { opId: string }; // повтор с тем же номером не выполняется второй раз
type P = { project: string }; // путь проекта

export interface Methods {
  "app.info": [{}, AppInfo];
  "app.settings": [Partial<Settings> & Op, Settings];
  "project.create": [{ name: string; parent?: string; timezone: string } & Op, Project]; // timezone — имя IANA из окна (Intl)
  "project.open": [{ path: string }, Project];
  "project.demo": [{ timezone?: string } & Op, Project & { job: string | null }]; // job — данные ещё грузятся: этап в job.progress.text, после job.done перечитать project.get; повтор догружает недостающее
  "project.get": [P, Project];
  "project.rename": [P & { name: string } & Op, Project];
  "project.timezone": [P & { timezone: string } & Op, Project]; // меняет границы суток: шаги становятся устаревшими
  "project.trust": [P & Op, Project];
  "project.forget": [{ path: string } & Op, AppInfo]; // убрать из списка, файлы остаются
  "source.test": [{ pg: PgConfig; password: string }, TestReport];
  "source.connect": [P & { name: string; pg: PgConfig; password: string; tables: string[]; trustExtensions: string[]; acceptWarnings: boolean } & Op, Source];
  // user — сменить учётную запись той же базы: анализы, знания и дашборды остаются, права читаются заново. Роль умеет писать — отказ
  // warnings_not_accepted, пока человек не согласится (acceptWarnings), как при подключении
  "source.password": [P & { source: string; password: string; user?: string; acceptWarnings?: boolean } & Op, Source];
  "source.update": [P & { source: string; name?: string; level?: SendLevel; hidden?: string[]; tables?: string[]; favorites?: string[]; limits?: Source["limits"] } & Op, Source];
  "source.remove": [P & { source: string } & Op, Project];
  "source.tables": [P & { source?: string; search?: string }, TableInfo[]];
  // Лёгкий список для выбора. search ищет в названии, описании, названиях и описаниях колонок. refresh — перечитать каталог из базы (иначе
  // берётся прочитанный раньше, если он есть). Недоступный источник список не роняет: он в problems
  "table.list": [P & { source?: string; search?: string; refresh?: boolean }, { tables: TableCard[]; problems: { source: string; error: RpcError }[] }];
  // Первые строки как есть, для человека: таблицу не изучает, модели ничего не отправляет, в анализ не попадает
  "table.rows": [P & { source: string; table: string; limit: number }, { columns: ResultColumn[]; rows: Cell[][]; more: boolean }];
  "source.grant": [P & { source: string; schemas?: string[] }, { sql: string; schemas: string[] }]; // готовый текст для администратора: право только на чтение
  // Настоящий текст, который ушёл бы модели на этом уровне: собирает тот же код, что и отправка. Ничего не отправляет.
  // result — пример ответа на запрос по данным источника; уровень 1 или показать нечего — null.
  "source.preview": [P & { source: string; level: SendLevel; hidden?: string[] }, { schema: string; result: string | null }];
  "file.inspect": [{ path: string; sheet?: string; headerRow?: number; encoding?: string; delimiter?: string; decimal?: "," | "."; answers?: Record<string, string> }, FileInspect];
  "file.import": [P & FileImport & Op, Source];
  "file.replace": [P & { source: string; path: string; acceptChanges?: boolean } & Op, { source: Source; differences: string[] }]; // форма изменилась: без acceptChanges только список отличий, данные прежние
  // Изучить по просьбе человека: tables — именно эти таблицы, без tables — заново все, что уже изучены (не изучено ни одной — задание сразу
  // завершается). Сама программа этой командой не пользуется. Изучение уже идёт — возвращается его номер
  "knowledge.scan": [P & { source: string; tables?: string[] } & Op, { job: string }];
  // изучить таблицы запроса до его запуска, если они ещё не изучены: окну нужна дата «данные по», чтобы предложить период. Сбой изучения
  // задание не роняет: дата останется неизвестной, период укажет человек
  "knowledge.prepare": [P & { source: string; sql: string } & Op, { job: string }];
  "knowledge.list": [P & { search?: string }, { facts: Fact[]; questions: HumanQuestion[] }]; // questions — и открытые, и отвеченные (answer не null)
  "knowledge.effect": [P & { question: string }, { effect: AnswerEffect | null }]; // только чтение, через ту же защиту и пределы, что у проверок
  "knowledge.answer": [P & { question: string; option: string; note?: string } & Op, Project & { affected: number }]; // повторный ответ заменяет прежний; affected — сколько шагов и плиток стали устаревшими, сами они не пересчитываются
  "knowledge.unanswer": [P & { question: string } & Op, Project & { affected: number }]; // отмена ответа, вопрос снова открыт
  "knowledge.resolve": [P & { fact: string; action: "confirm" | "reject" | "edit"; text?: string } & Op, Fact];
  "knowledge.note": [P & { id?: string; text: string; source?: string; table?: string; column?: string } & Op, Fact]; // своё знание: без id — новое, с id — правка текста; без table — для всего проекта
  "knowledge.noteDelete": [P & { id: string } & Op, {}];
  "analysis.create": [P & { title: string } & Op, Analysis];
  "analysis.get": [P & { analysis: string }, Analysis];
  "analysis.update": [P & { analysis: string; title?: string; params?: Param[] } & Op, Analysis];
  "analysis.copy": [P & { analysis: string; title?: string } & Op, Analysis]; // шаги, запросы, параметры, графики; без разговора, согласий и посчитанного
  "analysis.delete": [P & { analysis: string } & Op, Project];
  "step.save": [P & { analysis: string; step: StepDraft } & Op, Analysis];
  "step.move": [P & { analysis: string; step: string; after: string | null } & Op, Analysis];
  "step.delete": [P & { analysis: string; step: string } & Op, Analysis];
  "step.run": [P & { analysis: string; step?: string; selection?: string } & Op, { job: string }]; // без step — все устаревшие
  "edit.undo": [P & Op, Project];
  "edit.redo": [P & Op, Project];
  "query.check": [P & { source: string; sql: string; params: Param[] }, { findings: Finding[]; error?: RpcError }];
  "job.cancel": [{ job: string }, {}];
  "check.accept": [P & { analysis: string; step: string; check: string; reason: string } & Op, Step];
  "result.page": [P & { ref: string; offset: number; limit: number; sort?: { column: string; desc: boolean }; filter?: string }, ResultPage];
  "result.passport": [P & { ref: string; column: string; key?: Record<string, Cell>; row?: number }, Passport]; // ровно одно: row — щелчок в таблице или графике, key — ссылка из текста (переживает перезапуск); key обязан дать одну строку
  "model.status": [{}, ModelStatus];
  "model.configure": [ModelConfig & Op, ModelStatus]; // ключ ядро сразу кладёт в хранилище Windows
  "model.forget": [Op, ModelStatus];
  "model.save": [ModelDraft & Op, ModelStatus]; // без id — новое подключение; без key сохранённый ключ остаётся, но на другой адрес не уходит
  "model.use": [{ connection: string; model: string } & Op, ModelStatus];
  "model.remove": [{ connection: string } & Op, ModelStatus];
  "model.limits": [{ turnLimit: string; monthLimit: string } & Op, ModelStatus];
  "model.list": [{ id?: string; kind: ModelKind; baseUrl?: string; key?: string }, { models: ListedModel[] }]; // бесплатно: уходит только ключ
  "model.local": [{}, { servers: { name: string; baseUrl: string; models: ListedModel[] }[] }]; // спрашиваются только известные порты этого компьютера
  "mcp.list": [{}, { servers: McpServer[] }];
  "mcp.save": [McpDraft & Op, { servers: McpServer[]; id: string }];
  "mcp.remove": [{ id: string } & Op, { servers: McpServer[] }];
  "mcp.tools": [{ id: string; on: string[] } & Op, { servers: McpServer[] }];
  "mcp.check": [{ id: string }, { servers: McpServer[] }]; // запускает программу или обращается по адресу: окно спрашивает заранее
  "model.test": [{ connection?: string; model?: string }, ModelStatus]; // настоящий платный вызов: окно предупреждает заранее
  "agent.start": [P & { analysis?: string; dashboard?: string; text: string; mode: AgentMode; attach: Attach[]; replaces?: string } & Op, Turn];
  "agent.turns": [P & { dashboard: string }, Turn[]]; // разговор на дашборде целиком
  "agent.decide": [P & { turn: string; accept: boolean; skip?: string[]; text?: string } & Op, Turn]; // решение по предложенным изменениям; text — что поправить
  "agent.undo": [P & { dashboard: string; turn: string } & Op, { turn: Turn; dashboard: Dashboard }]; // отменить всё, что сделал этот ответ
  "agent.steer": [P & { turn: string; text: string } & Op, Turn];
  "agent.plan": [P & { turn: string; plan: PlanItem[] } & Op, Turn];
  "agent.stop": [P & { turn: string } & Op, Turn];
  "agent.answer": [P & { turn: string; option: string; text?: string } & Op, Turn];
  "edit.accept": [P & { analysis: string; edit: string } & Op, Analysis];
  "edit.reject": [P & { analysis: string; edit: string } & Op, Analysis];
  "dashboard.create": [P & { title: string } & Op, Dashboard];
  "dashboard.options": [P & { source: string; table: string } & Op, { job: string }]; // изучает таблицу, если надо; итог — событие build.options перед job.done
  "dashboard.build": [P & { source: string; table: string; title: string; plan: BuildPlan } & Op, { dashboard: Dashboard; analysis: string; job: string }]; // создаёт анализ с шагами и дашборд с плитками, job — их расчёт; отменяется одной отменой
  "dashboard.get": [P & { dashboard: string; live?: Live }, Dashboard]; // live — тот же дашборд с временным отбором и провалом; ещё не посчитанное приходит как stale
  // колонки, по которым можно отбирать: из таблиц плиток, без скрытых и без тех, где значений больше 1000
  "filter.columns": [P & { dashboard: string }, { columns: FilterColumn[] }];
  "filter.values": [P & { target: FilterTarget; search?: string }, FilterValues]; // до 200, частые первыми
  "period.presets": [P, { presets: { id: Preset; start: string; end: string }[]; today: string }]; // по поясу проекта, конец не входит
  "result.pivot": [P & { ref: string; rows: string[]; cols: string[]; value: string }, Pivot];
  "result.bins": [P & { ref: string; column: string; bins?: number }, Bins]; // границы круглые: шаг из ряда 1; 2; 2,5; 5 × 10^k, первая кратна шагу и не больше наименьшего, последняя не меньше наибольшего; у целых шаг целый и не меньше 1. bins — желаемое число, получится приблизительно столько
  "result.waterfall": [P & { ref: string; x: string; value: string; total?: string }, Waterfall]; // слагаемые y по x и итог со сверкой; без total итог считает служба
  "result.rows": [P & { ref: string; column: string; row: number; limit?: number }, RowsBehind]; // строки, из которых посчитано число; нельзя — cannot_open_rows
  "dashboard.save": [P & { dashboard: string; title?: string; params?: Param[]; filters?: DashFilter[]; pages?: DashPage[]; layout?: 2; known?: string[]; tiles?: Pick<Tile, "id" | "stepId" | "analysisId" | "title" | "at" | "params" | "ignores" | "kind" | "text" | "view" | "compare" | "page" | "main">[] } & Op, Dashboard];
  // собрать плитку на дашборде, поменять её выбор, вид или запрос: передаётся одно из pick, sql, либо только type. Число считает следующий dashboard.refresh с этой плиткой
  "dashboard.tile": [P & { dashboard: string; tile?: string; pick?: TilePick; sql?: string; source?: string; title?: string; page?: string; type?: ChartType } & Op, TileMade];
  "dashboard.refresh": [P & { dashboard: string; live?: Live; tiles?: string[] } & Op, { job: string }]; // tiles — посчитать только эти плитки (новая плитка), даты быстрых периодов не меняются; без live пересчитывает даты быстрых периодов; с live считает только недостающее для временного вида
  "dashboard.copy": [P & { dashboard: string; title?: string } & Op, Dashboard]; // плитки ссылаются на те же шаги
  "dashboard.delete": [P & { dashboard: string } & Op, Project];
  "export.preview": [P & { what: { analysis?: string; dashboard?: string }; format: "html" | "xlsx" }, ExportPreview];
  // charts: графики рисует окно тем же кодом, что на экране (SVG без скриптов и внешних ссылок); id — плитка или шаг.
  // Служба пропускает только разрешённые элементы и атрибуты; нет графика или он отклонён — в файле таблица.
  "export.create": [P & { what: { analysis?: string; dashboard?: string }; format: "html" | "xlsx"; path: string; includeHidden: boolean; charts?: { id: string; svg: string }[]; style?: "signal" | "night" | "polosa" } & Op, { path: string }];
  "diag.report": [{}, DiagReport]; // то же, что попадёт в файл: человек читает до сохранения
  "diag.save": [{ path: string } & Op, { path: string }];
  "diag.client": [{ kind: "screen" | "promise" | "core"; name: string; where: string }, {}]; // падение окна: класс ошибки и место в коде, без текста ошибки
  "journal.list": [P & { offset: number; limit: number }, { turns: JournalTurn[]; total: number }];
  "journal.sent": [P & { turn: string }, SentItem[]];
}
export type Method = keyof Methods;

export type CoreEvent =
  | { type: "job.progress"; job: string; done: number; total: number | null; text: string }
  | { type: "job.done"; job: string; error?: RpcError }
  | { type: "project.changed"; project: string }
  | { type: "knowledge.changed"; project: string; source: string }
  | { type: "step.changed"; project: string; analysis: string; step: Step }
  | { type: "dashboard.changed"; project: string; dashboard: string }
  | { type: "agent.turn"; project: string; analysis: string; dashboard?: string; turn: Turn } // целиком, не чаще 5 раз в секунду
  | { type: "agent.text"; project: string; turn: string; text: string; draft?: boolean } // draft — модель ещё пишет; на месте непроверенных чисел {{}}
  | { type: "build.options"; job: string; options: BuildOptions }
  | { type: "budget.warning"; scope: "turn" | "month"; spent: string; limit: string }
  | { type: "core.stopped"; reason: string }; // это событие посылает оболочка
