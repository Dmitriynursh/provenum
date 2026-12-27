// Выдуманные данные трёх проектов для поддельного ядра. Только для разработки и тестов, в обычную сборку не входят.
export interface Demo {
  id: string; name: string; kind: "database" | "files"; src: string; dec: number;
  unit: string; scale: string; metric: string; doc: string; question: string;
  dim: string; all: string; cat: string; A: string[]; B: string[];
  D: { o: number[]; n: number[]; co: number[]; cn: number[] }[];
  ask: string; dates: string[]; dateNames: string[]; dateCols: string[]; own: string;
  filt: string; tabs: string[]; tables: { name: string; rows: number; comment: string; cols: [string, string][] }[];
  unknown: string;
  no: { title: string; head: string; text: string };
  debt: { title: string; col: string; unit: string; dec: number; rows: [string, number][]; hi: number; sql: string; table: string; filt: string };
  sql: { a: string; b: string; g: string; f: string; ja: string; jb: string; w: string[]; one: string };
  know: [string, string][];
  uq: [string, string, string, string, string, string];
  hidden: string[]; by: string; catBy: string; oth: string; heads: [string, string, string];
  files: { name: string; sheet: string; rows: number }[];
}

export const DEMOS: Demo[] = [
  {
    id: "sales", by: "по филиалам", catBy: "по категориям", oth: "Остальные филиалы", heads: ["Выручка в ноябре снизилась", "Выручка в ноябре выросла", "Выручка в ноябре почти не изменилась"], name: "Оптовые продажи", kind: "database", src: "Склад продаж", dec: 1, unit: "млн ₸", scale: "млн",
    metric: "Выручка", doc: "Выручка в ноябре к октябрю", question: "Почему изменилась выручка в ноябре по сравнению с октябрём?",
    dim: "Филиал", all: "Все филиалы", cat: "Категория",
    A: ["Алматы", "Астана", "Шымкент", "Караганда", "Актобе", "Атырау"], B: ["Шины", "Масла", "Аккумуляторы", "Запчасти"],
    D: [
      { o: [412.6, 298.4, 176.2, 121.8, 88.5, 64.3], n: [438.9, 251.7, 181.5, 117.3, 92.4, 66.1], co: [96.4, 71, 64.8, 66.2], cn: [58.2, 69.1, 60.9, 63.5] },
      { o: [405.2, 301.1, 174.8, 120.9, 87.6, 63.9], n: [431.7, 262.4, 183, 118.2, 91.8, 65.6], co: [97.5, 71.6, 65.3, 66.7], cn: [66.9, 69.8, 61.8, 63.9] },
    ],
    ask: "По какой дате относить заказ к месяцу?", dates: ["дате заказа", "дате отгрузки"], dateNames: ["дата заказа", "дата отгрузки"], dateCols: ["o.ordered_at", "o.shipped_at"], own: "заказов",
    filt: "Продажи в тенге, без отменённых", tabs: ["sales.orders, sales.order_items, ref.branches", "sales.orders, sales.order_items, ref.products"],
    tables: [
      { name: "sales.orders", rows: 1_204_113, comment: "Заказы", cols: [["order_id", "integer"], ["branch_id", "integer"], ["ordered_at", "date"], ["shipped_at", "date"], ["currency", "text"], ["status", "text"], ["phone", "text"]] },
      { name: "sales.order_items", rows: 5_880_402, comment: "Строки заказов", cols: [["order_id", "integer"], ["product_id", "integer"], ["amount", "decimal"], ["qty", "integer"]] },
      { name: "ref.branches", rows: 6, comment: "Справочник филиалов", cols: [["branch_id", "integer"], ["name", "text"]] },
      { name: "ref.products", rows: 412, comment: "Справочник товаров", cols: [["product_id", "integer"], ["category", "text"], ["name", "text"]] },
      { name: "finance.receivables_by_age", rows: 4, comment: "Долги клиентов по срокам", cols: [["срок", "text"], ["остаток", "decimal"], ["дата", "date"], ["валюта", "text"]] },
    ],
    unknown: "Почему в Астане упали шины. В базе нет ни причин отказов, ни остатков на складе за прошлые дни, поэтому причину я не называю.",
    no: { title: "Остатки на 1 ноября", head: "Остатки на 1 ноября посчитать нельзя", text: "В таблице остатков хранится только сегодняшнее число. История по дням в базе не ведётся, поэтому любой ответ на 1 ноября был бы догадкой." },
    debt: { title: "Долги клиентов по срокам", col: "Срок", unit: "млн ₸", dec: 1, rows: [["До 30 дней", 214.3], ["31–60 дней", 86.9], ["61–90 дней", 41.2], ["Больше 90 дней", 28.7]], hi: 3, sql: "SELECT срок, sum(остаток) / 1e6 AS долг_млн\nFROM finance.receivables_by_age\nWHERE дата = {{on_date}} AND валюта = 'KZT'\nGROUP BY 1", table: "finance.receivables_by_age", filt: "Долги в тенге" },
    sql: { a: "b.name AS филиал", b: "p.category AS категория", g: "sum(i.amount) / 1e6 AS выручка_млн", f: "sales.orders o\nJOIN sales.order_items i USING (order_id)", ja: "JOIN ref.branches b USING (branch_id)", jb: "JOIN ref.products p USING (product_id)", w: ["o.currency = 'KZT'", "o.status <> 'cancelled'"], one: "o.branch_id = {{dim}}" },
    know: [["Заказ и его строки связаны по order_id", "Есть ключ в базе, потерянных строк нет"], ["Филиал заказа берётся по branch_id", "Есть ключ в базе"], ["Суммы в sales.orders бывают в ₸ и $", "Два значения в колонке currency"], ["Статус cancelled означает отменённый заказ", "Вы подтвердили 20.12.2026"]],
    uq: ["Количество в заказе указано в штуках?", "В справочнике товаров есть и упаковки. На выручку не влияет, нужно для расчётов в штуках.", "Да, в штуках", "Нет, бывает в упаковках", "Количество в строке заказа указано в штуках", "Все значения целые, но в справочнике есть и упаковки"],
    hidden: ["sales.orders.phone"], files: [{ name: "План продаж 2026.xlsx", sheet: "План", rows: 72 }],
  },
  {
    id: "clinic", by: "по отделениям", catBy: "по специальностям", oth: "Остальные отделения", heads: ["Приёмов в ноябре стало меньше", "Приёмов в ноябре стало больше", "Число приёмов в ноябре почти не изменилось"], name: "Клиника: приёмы", kind: "database", src: "База клиники", dec: 0, unit: "приёмов", scale: "",
    metric: "Приёмы", doc: "Приёмы в ноябре к октябрю", question: "Почему в ноябре изменилось число приёмов?",
    dim: "Отделение", all: "Все отделения", cat: "Специальность",
    A: ["Терапия", "Стоматология", "Педиатрия", "Диагностика", "Хирургия"], B: ["Терапевт", "Ортодонт", "Хирург", "Гигиенист"],
    D: [
      { o: [3120, 1840, 2210, 1560, 640], n: [3185, 1385, 2302, 1604, 651], co: [860, 420, 310, 250], cn: [498, 401, 262, 224] },
      { o: [3090, 1802, 2188, 1549, 633], n: [3176, 1490, 2296, 1613, 650], co: [842, 411, 305, 244], cn: [588, 404, 271, 227] },
    ],
    ask: "По какой дате относить приём к месяцу?", dates: ["дате записи", "дате приёма"], dateNames: ["дата записи", "дата приёма"], dateCols: ["v.booked_at", "v.visited_at"], own: "записей",
    filt: "Состоявшиеся приёмы", tabs: ["med.visits, med.departments", "med.visits, med.doctors, med.specialties"],
    tables: [
      { name: "med.visits", rows: 412_880, comment: "Приёмы", cols: [["visit_id", "integer"], ["department_id", "integer"], ["doctor_id", "integer"], ["booked_at", "date"], ["visited_at", "date"], ["status", "text"]] },
      { name: "med.departments", rows: 5, comment: "Отделения", cols: [["department_id", "integer"], ["name", "text"]] },
      { name: "med.doctors", rows: 61, comment: "Врачи", cols: [["doctor_id", "integer"], ["specialty_id", "integer"], ["full_name", "text"]] },
      { name: "med.specialties", rows: 4, comment: "Специальности", cols: [["specialty_id", "integer"], ["name", "text"]] },
    ],
    unknown: "Почему в стоматологии стало меньше приёмов у терапевтов. Отпуска и график врачей в базе не ведутся, поэтому причину я не называю.",
    no: { title: "Время ожидания в октябре", head: "Время ожидания посчитать нельзя", text: "В базе есть время записи и время начала приёма, но нет времени, когда пациент пришёл. Любой ответ про ожидание в очереди был бы догадкой." },
    debt: { title: "Пациенты по возрасту", col: "Возраст", unit: "человек", dec: 0, rows: [["До 18 лет", 2140], ["18–39 лет", 2370], ["40–59 лет", 1915], ["60 лет и старше", 1286]], hi: 3, sql: "SELECT {{age_group}} AS возраст, count(DISTINCT patient_id) AS пациентов\nFROM med.visits JOIN med.patients USING (patient_id)\nWHERE status = 'done'\nGROUP BY 1", table: "med.visits, med.patients", filt: "Каждый пациент один раз" },
    sql: { a: "d.name AS отделение", b: "s.name AS специальность", g: "count(*) AS приёмов", f: "med.visits v", ja: "JOIN med.departments d USING (department_id)", jb: "JOIN med.doctors t USING (doctor_id)\nJOIN med.specialties s USING (specialty_id)", w: ["v.status = 'done'"], one: "v.department_id = {{dim}}" },
    know: [["Приём и врач связаны по doctor_id", "Есть ключ в базе"], ["Отделение берётся из приёма, а не из карточки врача", "Вы подтвердили 18.12.2026"], ["Статус done означает, что приём состоялся", "Вы подтвердили 18.12.2026"], ["ФИО, ИИН и телефон пациента скрыты", "Вы закрыли эти колонки"]],
    uq: ["Длительность приёма указана в минутах?", "Значения от 10 до 90. На число приёмов не влияет, нужно для расчёта загрузки.", "Да, в минутах", "Нет, иначе", "Длительность приёма указана в минутах", "Значения от 10 до 90"],
    hidden: ["med.doctors.full_name"], files: [{ name: "График врачей.xlsx", sheet: "Ноябрь", rows: 61 }],
  },
  {
    id: "ads", by: "по каналам", catBy: "по кампаниям", oth: "Остальные каналы", heads: ["Заявок в ноябре стало меньше", "Заявок в ноябре стало больше", "Число заявок в ноябре почти не изменилось"], name: "Реклама и заявки", kind: "files", src: "Заявки 2026.xlsx", dec: 0, unit: "заявок", scale: "",
    metric: "Заявки", doc: "Заявки в ноябре к октябрю", question: "Почему в ноябре изменилось число заявок?",
    dim: "Канал", all: "Все каналы", cat: "Кампания",
    A: ["Поиск", "Соцсети", "Карты", "Рассылка", "Партнёры"], B: ["Осенняя акция", "Бренд", "Повторный показ"],
    D: [
      { o: [1240, 980, 415, 260, 188], n: [1296, 742, 431, 274, 193], co: [510, 290, 180], cn: [301, 276, 165] },
      { o: [1225, 962, 410, 257, 186], n: [1294, 841, 430, 277, 195], co: [498, 286, 178], cn: [398, 278, 165] },
    ],
    ask: "По какой дате относить заявку к месяцу?", dates: ["дате заявки", "дате обработки"], dateNames: ["дата заявки", "дата обработки"], dateCols: ['"Дата заявки"', '"Дата обработки"'], own: "заявок",
    filt: "Заявки без дублей", tabs: ["Заявки 2026.xlsx, Лист1", "Заявки 2026.xlsx, Лист1"],
    tables: [
      { name: "Заявки 2026.xlsx, Лист1", rows: 31_480, comment: "Заявки", cols: [["Номер", "integer"], ["Канал", "text"], ["Кампания", "text"], ["Дата заявки", "date"], ["Дата обработки", "date"], ["Дубль", "text"], ["Телефон", "text"]] },
      { name: "Расходы на рекламу.xlsx, Лист1", rows: 44, comment: "Расходы", cols: [["Месяц", "text"], ["Канал", "text"], ["Сумма", "decimal"]] },
    ],
    unknown: "Почему осенняя акция стала приносить меньше заявок. В файлах нет показов и настроек рекламы, поэтому причину я не называю.",
    no: { title: "Прибыль по каналам", head: "Прибыль по каналам посчитать нельзя", text: "В файлах есть расходы на рекламу и число заявок, но нет сумм оплат. Без них прибыль была бы догадкой." },
    debt: { title: "Расходы по каналам", col: "Канал", unit: "млн ₸", dec: 1, rows: [["Поиск", 4.9], ["Соцсети", 3.8], ["Карты", 0.9], ["Рассылка", 0.3]], hi: 1, sql: 'SELECT "Канал", sum("Сумма") / 1e6 AS расходы_млн\nFROM "Расходы на рекламу.xlsx"."Лист1"\nWHERE "Месяц" = {{month}}\nGROUP BY 1', table: "Расходы на рекламу.xlsx, Лист1", filt: "Расходы в тенге" },
    sql: { a: '"Канал" AS канал', b: '"Кампания" AS кампания', g: "count(*) AS заявок", f: '"Заявки 2026.xlsx"."Лист1"', ja: "", jb: "", w: ['"Дубль" IS NULL'], one: '"Канал" = {{dim}}' },
    know: [["Одна строка листа означает одну заявку", "Номер заявки не повторяется"], ["Названия каналов в двух файлах совпадают", "Проверено, лишних названий нет"], ["Пометка «Дубль» исключает строку", "Вы подтвердили 19.12.2026"]],
    uq: ["Расходы в файле указаны с НДС?", "На число заявок не влияет, нужно для цены заявки.", "Да, с НДС", "Нет, без НДС", "Расходы указаны с НДС", "В файле об этом не написано"],
    hidden: [], files: [{ name: "Заявки 2026.xlsx", sheet: "Лист1", rows: 31480 }, { name: "Расходы на рекламу.xlsx", sheet: "Лист1", rows: 44 }],
  },
];

export const sum = (a: number[]) => a.reduce((x, y) => x + y, 0);
export const fx = (v: number, d: number) => v.toFixed(d);
export const diff = (n: number, o: number, d: number) => {
  const k = 10 ** d;
  return ((Math.round(n * k) - Math.round(o * k)) / k).toFixed(d);
};
export const pct = (n: number, o: number) => (((n - o) / o) * 100).toFixed(1);

// --- каталог для выбора данных (0.3.0): таблицы с правом чтения и без него, большой источник на 3000 таблиц
export interface CatTable { name: string; rows: number | null; comment: string; cols: [string, string][]; access: boolean }

/** Лишние таблицы учебных баз: одни закрыты для роли, другие нужны для проверки сборки дашборда. */
const EXTRA: Record<string, CatTable[]> = {
  sales: [
    { name: "finance.payments", rows: 2_140_330, comment: "Платежи клиентов", access: true, cols: [["payment_id", "integer"], ["client_id", "integer"], ["paid_at", "date"], ["amount", "decimal"], ["currency", "text"], ["branch", "text"], ["method", "text"], ["share_pct", "decimal"]] },
    { name: "ref.warehouses", rows: 14, comment: "Склады", access: true, cols: [["warehouse_id", "integer"], ["name", "text"], ["city", "text"]] },
    { name: "hr.salaries", rows: 1_840, comment: "Зарплаты сотрудников", access: false, cols: [["employee_id", "integer"], ["month", "date"], ["salary", "decimal"]] },
    { name: "hr.staff", rows: 212, comment: "Сотрудники", access: false, cols: [["employee_id", "integer"], ["full_name", "text"], ["position", "text"]] },
  ],
  clinic: [
    { name: "med.payroll", rows: 61, comment: "Оплата работы врачей", access: false, cols: [["doctor_id", "integer"], ["month", "date"], ["paid", "decimal"]] },
  ],
};

export const catalogOf = (d: Demo): CatTable[] => [...d.tables.map((t) => ({ ...t, access: true })), ...(EXTRA[d.id] ?? [])];

const WORDS = ["Заказы", "Платежи", "Склад", "Клиенты", "Доставка", "Возвраты", "Поставщики", "Цены", "Скидки", "Журнал событий", "Остатки", "Договоры"];
let bigCache: CatTable[] | null = null;
/** 3000 таблиц в 30 схемах: для проверки скорости списка выбора. Колонки у всех одинаковые, часть таблиц закрыта. */
export function bigCatalog(): CatTable[] {
  if (bigCache) return bigCache;
  const cols: [string, string][] = [["id", "integer"], ["created_at", "date"], ["amount_kzt", "decimal"], ["status", "text"], ["region", "text"], ["note", "text"]];
  bigCache = Array.from({ length: 3000 }, (_, i) => ({
    name: `sch${String(i % 30).padStart(2, "0")}.tbl_${String(i).padStart(4, "0")}`,
    rows: (i * 7919) % 5_000_000 + 10, comment: i % 3 === 0 ? `${WORDS[i % WORDS.length]!}, отчёт ${i}` : "",
    cols, access: i % 10 !== 7,
  }));
  return bigCache;
}
