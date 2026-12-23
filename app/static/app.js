// ---------- Утилиты ----------
const $ = (s, root = document) => root.querySelector(s);
const view = $("#view");
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

// Деньги приходят целыми копейками; копейки показываем, только если они есть.
const rub = (k) => (k / 100).toLocaleString("ru-RU", {
  minimumFractionDigits: k % 100 ? 2 : 0, maximumFractionDigits: 2 }).replace("-", "−") + " ₽";
const signed = (k) => (k > 0 ? "+" : "") + rub(k);
const pct = (x) => x === null ? "не считается"
  : (x * 100).toLocaleString("ru-RU", { maximumFractionDigits: 1 }).replace("-", "−") + " %";
const share = (part, whole) => whole > 0 ? part / whole : null;
const day = (iso) => iso.split("-").reverse().join(".");
const iso = (d) => new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
// Красным только убыток: возвращённая себестоимость тоже с минусом, но это не потеря.
const neg = (metric, v) => (v < 0 && ["profit", "margin"].includes(metric) ? " neg" : "");
const stamp = (utc) => new Date(utc).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
const FIRST_DAY = "2020-01-01";

const METRICS = {
  profit: { name: "Прибыль", formula: "Выручка − себестоимость − комиссия − логистика − реклама" },
  margin: { name: "Маржинальность", formula: "Прибыль ÷ выручка" },
  revenue: { name: "Выручка", formula: "Количество × цена за единицу, минус деньги, возвращённые покупателям" },
  cogs: { name: "Себестоимость", formula: "Цена закупки списанных партий, сначала самые ранние (FIFO), минус вернувшийся годный товар" },
  expenses: { name: "Расходы", formula: "Комиссия + логистика + реклама" },
  commission: { name: "Комиссия", formula: "Комиссии по продажам минус возвращённые комиссии" },
  logistics: { name: "Логистика", formula: "Доставка покупателям и обратная логистика" },
  ads: { name: "Реклама", formula: "Сумма рекламы по продажам" },
};
const EXPENSES = ["commission", "logistics", "ads"];

async function api(path, options) {
  let r;
  try { r = await fetch("/api" + path, options); }
  catch { throw new Error("Нет связи с сервером. Проверьте, что программа запущена."); }
  if (!r.ok) {
    const body = await r.json().catch(() => ({}));
    throw new Error(body.detail || `Сервер вернул ошибку ${r.status}`);
  }
  return r.status === 204 ? null : r.json();
}

const post = (path, body) => api(path, {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

let toastTimer;
function toast(text) {
  $("#toast").textContent = text;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("#toast").textContent = ""; }, 7000);
}

// ---------- Период ----------
const period = $("#period");

function query(extra = {}) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries({
    date_from: period.date_from.value, date_to: period.date_to.value, ...extra })) if (v) q.set(k, v);
  return "?" + q;
}

function presetDates(name) {
  const now = new Date();
  const back = (n) => iso(new Date(now.getFullYear(), now.getMonth(), now.getDate() - n));
  return {
    all: ["", ""], yesterday: [back(1), back(1)], week: [back(6), back(0)],
    month: [iso(new Date(now.getFullYear(), now.getMonth(), 1)), back(0)],
  }[name];
}

function periodText(a = period.date_from.value, b = period.date_to.value) {
  if (!a && !b) return "за всё время";
  if (a === b) return "за " + day(a);
  return [a && "с " + day(a), b && "по " + day(b)].filter(Boolean).join(" ");
}

function stockDate() {
  return period.date_to.value ? "на конец дня " + day(period.date_to.value) : "после всех операций";
}

function markPreset() {
  for (const b of period.querySelectorAll("[data-preset]")) {
    const [a, z] = presetDates(b.dataset.preset);
    b.setAttribute("aria-pressed", a === period.date_from.value && z === period.date_to.value);
  }
}

// ---------- Кликабельное число ----------
// scope: {product_id, marketplace_id}; title — что именно раскрываем
function num(metric, value, title, scope = {}, cls = "") {
  const text = metric === "margin" ? pct(value) : rub(value);
  const label = `${METRICS[metric].name}${title ? ", " + title : ""}: ${text}. Показать операции`;
  return `<button class="num${neg(metric, value)} ${cls}" data-metric="${metric}" data-title="${esc(title)}"
    data-scope="${esc(JSON.stringify(scope))}" aria-label="${esc(label)}">${text}</button>`;
}

// ---------- Сводка ----------
function pnlTable(rows, total, key, head) {
  const scope = (r) => ({ [key]: r.id });
  const cells = (r, title, s) => ["revenue", "cogs", "expenses", "profit", "margin"]
    .map((m) => `<td class="${m === "profit" ? "strong" : ""}">${num(m, r[m], title, s)}</td>`).join("");
  return `<div class="scroll"><table>
    <thead><tr><th>${head}</th><th title="За вычетом возвратов">Продано</th><th>Выручка</th><th>Себестоимость</th><th>Расходы</th><th>Прибыль</th><th>Маржа</th></tr></thead>
    <tbody>${rows.map((r) => `<tr><td>${esc(r.name)}</td><td>${r.quantity} шт.</td>${cells(r, r.name, scope(r))}</tr>`).join("")}</tbody>
    <tfoot><tr><td>Итого</td><td>${total.quantity} шт.</td>${cells(total, "", {})}</tr></tfoot>
  </table></div>`;
}

function hero(d) {
  const t = d.total;
  const loss = t.profit < 0;
  const parts = ["cogs", ...EXPENSES, ...(loss ? [] : ["profit"])];
  const best = d.products[0];
  const prev = d.previous;
  const versus = (p) => prev ? `<div class="delta">${signed(t[p] - prev[p])} к прошлому периоду</div>` : "";
  const cells = d.marketplaces.flatMap((m) => EXPENSES.map((e) => ({ m, e, v: m[e] })));
  const top = cells.reduce((a, b) => (b.v > a.v ? b : a));
  return `<section class="panel hero">
    <div class="answer">
      <div><h1>${loss ? "Убыток" : "Заработали"} ${periodText()}</h1>
        <div class="big">${num("profit", t.profit, "")}</div></div>
      <div class="notes">
        <p>${t.margin === null ? `Выручка ${num("revenue", t.revenue, "")}: возвратов на большую сумму, чем продаж.`
          : `Это ${num("margin", t.margin, "")} от выручки ${num("revenue", t.revenue, "")}.`}</p>
        ${prev ? `<p>${signed(t.profit - prev.profit)} к прошлому периоду: ${periodText(prev.date_from, prev.date_to)} было ${rub(prev.profit)}.</p>` : ""}
        ${best.profit > 0 ? `<p>Больше всего принёс «${esc(best.name)}»: ${num("profit", best.profit, best.name, { product_id: best.id })}.</p>`
          : "<p>Ни один товар не принёс прибыли.</p>"}
        ${top.v ? `<p>Самая крупная статья расходов: ${METRICS[top.e].name.toLowerCase()} ${esc(top.m.name)}, ${num(top.e, top.v, top.m.name, { marketplace_id: top.m.id })}.</p>` : ""}
      </div>
    </div>
    <div class="strip" role="group" aria-label="На что ушла выручка">${parts.filter((p) => t[p] > 0).map((p) => {
      const text = `${METRICS[p].name}: ${rub(t[p])}, ${pct(share(t[p], t.revenue))} выручки`;
      return `<button style="flex:${t[p]} 1 0;background:var(--c-${p})" data-metric="${p}" data-title="" data-scope="{}" title="${text}" aria-label="${text}"></button>`;
    }).join("")}</div>
    <div class="parts">${parts.map((p) => `<div style="--c:var(--c-${p})">
      <div class="name">${METRICS[p].name}</div><div class="value">${num(p, t[p], "")}</div>
      ${t.revenue > 0 ? `<div class="sub">${pct(share(t[p], t.revenue))} выручки</div>` : ""}${versus(p)}</div>`).join("")}</div>
    ${loss ? `<p class="warn">Затраты и возвраты больше выручки на ${rub(-t.profit)}. Полоса показывает структуру затрат.</p>` : ""}
  </section>`;
}

function trendChart(t) {
  // Дни без операций тоже показываем: пустой день — это информация.
  const by = new Map(t.points.map((p) => [p.bucket, p.profit]));
  const keys = [];
  const d = new Date(t.date_from + "T00:00:00Z"), end = new Date(t.date_to + "T00:00:00Z");
  if (t.by === "month") d.setUTCDate(1);
  while (d <= end) {
    keys.push(d.toISOString().slice(0, t.by === "day" ? 10 : 7));
    if (t.by === "day") d.setUTCDate(d.getUTCDate() + 1); else d.setUTCMonth(d.getUTCMonth() + 1);
  }
  const values = keys.map((k) => by.get(k) ?? 0);
  const max = Math.max(0, ...values), min = Math.min(0, ...values), span = max - min || 1;
  const top = max ? 14 : 0, bottom = min ? 14 : 0, room = 100 - top - bottom;  // место под подписи
  const zero = top + room * max / span;
  const few = keys.length <= 8;
  const short = (k) => t.by === "day" ? day(k).slice(0, 5) : day(k);
  const label = (v) => keys.length <= 5 || v === max || v === min;
  const columns = keys.map((k, i) => {
    const v = values[i], h = room * Math.abs(v) / span;
    const from = t.by === "day" ? k : k + "-01";
    const to = t.by === "day" ? k : iso(new Date(+k.slice(0, 4), +k.slice(5), 0));
    const clip = { date_from: from < t.date_from ? t.date_from : from, date_to: to > t.date_to ? t.date_to : to };
    const text = `${day(k)}: ${by.has(k) ? "прибыль " + rub(v) : "операций нет"}`;
    return `<button ${by.has(k) ? `data-metric="profit" data-title="${day(k)}" data-scope="${esc(JSON.stringify(clip))}"` : "disabled"}
      title="${text}" aria-label="${text}">
      ${v ? `<i class="${v < 0 ? "down" : ""}" style="top:${v > 0 ? zero - h : zero}%;height:${h}%"></i>
        ${label(v) ? `<b style="${v > 0 ? `bottom:${100 - zero + h}%` : `top:${zero + h}%`}">${rub(v)}</b>` : ""}` : ""}</button>`;
  }).join("");
  const dates = few ? keys : [keys[0], keys.at(-1)];
  return `<div class="trend">${columns}<div class="zero" style="top:${zero}%"></div></div>
    <div class="trend-dates sub ${few ? "each" : ""}">${dates.map((k) => `<span>${short(k)}</span>`).join("")}</div>`;
}

function matrixTable(d) {
  const cell = (p, m) => d.cells.find((c) => c.product_id === p.id && c.marketplace_id === m.id);
  return `<div class="scroll"><table>
    <thead><tr><th>Товар</th>${d.marketplaces.map((m) => `<th>${esc(m.name)}</th>`).join("")}</tr></thead>
    <tbody>${d.products.map((p) => `<tr><td>${esc(p.name)}</td>${d.marketplaces.map((m) => {
      const c = cell(p, m);
      return c ? `<td>${num("profit", c.profit, `${p.name}, ${m.name}`, { product_id: p.id, marketplace_id: m.id })}<br>
        <span class="sub">${c.margin === null ? "без маржи" : "маржа " + pct(c.margin)}</span></td>` : '<td class="sub">не продавался</td>';
    }).join("")}</tr>`).join("")}</tbody></table></div>`;
}

function uncoveredNotice(t) {
  return t.uncovered > 0 ? `<p class="notice"><b>Прибыль завышена:</b> у ${t.uncovered} шт. нет себестоимости. Площадка продала товар,
    поступления которого нет в учёте. Добавьте поступление с датой не позже продажи.</p>` : "";
}

function expensesTable(d) {
  const mps = d.marketplaces;
  const max = Math.max(...mps.flatMap((m) => EXPENSES.map((e) => m[e])));
  return `<div class="scroll"><table>
    <thead><tr><th>Статья</th>${mps.map((m) => `<th>${esc(m.name)}</th>`).join("")}<th>Всего</th></tr></thead>
    <tbody>${EXPENSES.map((e) => `<tr><td>${METRICS[e].name}</td>${mps.map((m) =>
      `<td class="${max && m[e] === max ? "max" : ""}">${num(e, m[e], m.name, { marketplace_id: m.id })}</td>`).join("")}
      <td>${num(e, d.total[e], "")}</td></tr>`).join("")}</tbody>
    <tfoot><tr><td>Итого</td>${mps.map((m) => `<td>${num("expenses", m.expenses, m.name, { marketplace_id: m.id })}</td>`).join("")}
      <td>${num("expenses", d.total.expenses, "")}</td></tr>
      <tr><td class="sub">Доля выручки</td>${[...mps, d.total].map((m) => `<td class="sub">${pct(share(m.expenses, m.revenue))}</td>`).join("")}</tr></tfoot>
  </table></div>`;
}

const panel = (cls, title, sub, body) => `<section class="panel ${cls}">
  <header><h2>${title}</h2><span class="sub">${sub}</span></header>${body}</section>`;

async function renderSummary() {
  const d = await api("/summary" + query());
  const stock = panel(d.total.operations ? "w4" : "", "Деньги в остатках", stockDate(), `
    <div class="stock-sum"><button class="num" data-stock="" aria-label="Деньги в остатках: ${rub(d.stock.value)}. Показать партии">${rub(d.stock.value)}</button></div>
    <div class="stock-list">${d.stock.products.map((p) => `<div class="stock-row">
      <span>${esc(p.name)}<br><span class="sub">${p.quantity} шт.</span></span>
      <b><button class="num" data-stock="${p.id}" aria-label="${esc(p.name)}: ${rub(p.value)}. Показать партии">${rub(p.value)}</button></b></div>`).join("")}</div>`);
  if (!d.total.operations) {
    return `<section class="panel"><h2>Продаж ${periodText()} нет</h2>
      <p class="empty">${d.last_date ? `Последняя операция была ${day(d.last_date)}.` : "Добавьте первую продажу."}</p>
      ${d.last_date ? '<button class="btn" data-preset="all">Показать всё время</button>' : ""}</section>${stock}`;
  }
  return uncoveredNotice(d.total) + hero(d)
    + panel("w8", d.trend.by === "day" ? "Прибыль по дням" : "Прибыль по месяцам", "нажмите на столбец, чтобы увидеть операции", trendChart(d.trend))
    + stock
    + panel("w7", "Товары", "сначала самые прибыльные", pnlTable(d.products, d.total, "product_id", "Товар"))
    + panel("w5", "Где товар приносит прибыль", "товар × площадка", matrixTable(d))
    + panel("w7", "Площадки", "", pnlTable(d.marketplaces, d.total, "marketplace_id", "Площадка"))
    + panel("w5", "Расходы", "самая крупная сумма выделена", expensesTable(d));
}

// ---------- Операции ----------
async function renderOperations() {
  const [s, r] = await Promise.all([api("/operations" + query()), api("/receipts" + query())]);
  const none = `<p class="empty">Операций ${periodText()} нет.</p>`;
  const del = (kind, id, text) => `<td><button class="del" data-delete="/${kind}/${id}" data-what="${esc(text)}"
    aria-label="Удалить: ${esc(text)}">Удалить</button></td>`;
  return panel("", "Продажи и возвраты", periodText(), !s.operations.length ? none : `<div class="scroll"><table>
    <thead><tr><th>Дата</th><th class="l">Операция</th><th class="l">Площадка</th><th class="l">Товар</th><th>Кол-во</th><th>Цена</th><th>Выручка</th><th>Себестоимость</th><th>Расходы</th><th>Прибыль</th><th></th><th></th></tr></thead>
    <tbody>${s.operations.map((x) => {
      const what = `${x.kind === "sale" ? "продажа" : "возврат"} ${day(x.op_date)}, ${x.marketplace}, ${x.product}, ${Math.abs(x.quantity)} шт.`;
      return `<tr><td>${day(x.op_date)}</td><td class="l">${x.kind === "sale" ? "Продажа" : x.resellable ? "Возврат" : "Возврат, брак"}</td><td class="l">${esc(x.marketplace)}</td><td class="l">${esc(x.product)}</td>
      <td>${Math.abs(x.quantity)}</td><td>${rub(x.unit_price)}</td>
      ${["revenue", "cogs", "expenses", "profit"].map((m) => `<td class="${m === "profit" ? "strong" : ""}">${num(m, x[m], what, { op: x.kind + x.id })}</td>`).join("")}
      <td>${x.returnable ? `<button class="del" data-return="${esc(JSON.stringify({ id: x.id, what, max: x.returnable, sold: x.quantity, date: x.op_date, commission: x.commission }))}"
        aria-label="Оформить возврат: ${esc(what)}">Возврат</button>` : ""}</td>
      ${del(x.kind === "sale" ? "sales" : "returns", x.id, what)}</tr>`; }).join("")}</tbody></table></div>`)
    + panel("", "Поступления", periodText(), !r.length ? none : `<div class="scroll"><table>
    <thead><tr><th>Дата</th><th class="l">Товар</th><th>Кол-во</th><th>Цена закупки</th><th>Сумма</th><th></th></tr></thead>
    <tbody>${r.map((x) => `<tr><td>${day(x.receipt_date)}</td><td class="l">${esc(x.product)}</td><td>${x.quantity}</td>
      <td>${rub(x.unit_cost)}</td><td>${rub(x.amount)}</td>
      ${del("receipts", x.id, `поступление ${day(x.receipt_date)}, ${x.product}, ${x.quantity} шт.`)}</tr>`).join("")}</tbody></table></div>`);
}

// ---------- Остатки ----------
async function renderStock() {
  const { stock } = await api("/summary" + query());
  return `<section class="panel"><header><h2>Деньги в остатках</h2><span class="sub">${stockDate()}</span></header>
    <div class="stock-sum">${rub(stock.value)}</div>
    <p class="sub">${stock.quantity} шт. по цене закупки. Первыми списываются верхние партии, вернувшийся товар — в последнюю очередь.</p></section>`
    + stock.products.map((p) => panel("", esc(p.name), `${p.quantity} шт. на ${rub(p.value)}`,
      lotRows(p))).join("");
}

function lotRows(p) {
  return p.lots.map((l) => `<div class="lot">
        <span>${day(l.date)}<span class="sub">по ${rub(l.unit_cost)}</span></span>
        <div class="lot-bar" role="img" aria-label="Осталось ${l.remaining} из ${l.quantity} шт."><i style="width:${100 * l.remaining / l.quantity}%"></i></div>
        <span>${l.remaining ? `осталось ${l.remaining} из ${l.quantity}` : `продано всё, ${l.quantity} шт.`}</span><b>${rub(l.value)}</b></div>`).join("");
}

async function openStock(productId) {
  const { stock } = await api("/summary" + query());
  const items = stock.products.filter((p) => !productId || String(p.id) === productId);
  const value = items.reduce((sum, p) => sum + p.value, 0);
  showDrawer("Деньги в остатках", stockDate(), rub(value), "", "Остаток каждой партии × её цена закупки",
    items.map((p) => `<article class="op"><h3>${esc(p.name)}, ${p.quantity} шт.</h3>${p.lots.map((l) =>
      `<div class="line"><span>Партия ${day(l.date)}: ${l.remaining} из ${l.quantity} шт. × ${rub(l.unit_cost)}</span><span>${rub(l.value)}</span></div>`).join("")}</article>`).join(""));
}

// ---------- Детализация ----------
function operationCard(s, metric) {
  const sale = s.kind === "sale";
  const pieces = Math.abs(s.quantity);
  const line = (key, name, value) => {
    const on = key === metric || (metric === "expenses" && EXPENSES.includes(key)) || (metric === "margin" && ["profit", "revenue"].includes(key));
    return `<div class="line${on ? " on" : ""}"><span>${name}</span><span class="${neg(key, value)}">${rub(value)}</span></div>`;
  };
  const cogsName = sale ? "Себестоимость" : s.resellable ? "Себестоимость вернулась в остаток" : "Брак: себестоимость осталась в потерях";
  return `<article class="op"><h3>${sale ? "" : "Возврат "}${day(s.op_date)}, ${esc(s.marketplace)}, ${esc(s.product)}</h3>
    ${line("revenue", sale ? `Выручка: ${pieces} шт. × ${rub(s.unit_price)}` : `Возвращено покупателю за ${pieces} шт.`, s.revenue)}
    ${line("cogs", cogsName, s.cogs)}
    ${s.lots.map((l) => `<div class="line lot-line"><span>партия ${day(l.date)}: ${l.quantity} шт. × ${rub(l.unit_cost)}</span><span>${rub((sale ? 1 : -1) * l.quantity * l.unit_cost)}</span></div>`).join("")}
    ${s.uncovered ? `<p class="warn">${s.uncovered} шт. без себестоимости: нет поступления не позже ${day(s.op_date)}.</p>` : ""}
    ${line("commission", sale ? "Комиссия" : "Комиссия, возвращённая площадкой", s.commission)}
    ${line("logistics", sale ? "Логистика" : "Обратная логистика", s.logistics)}
    ${sale ? line("ads", "Реклама", s.ads) : ""}
    ${line("profit", "Прибыль", s.profit)}</article>`;
}

function showDrawer(title, subtitle, value, cls, formula, body) {
  const dialog = $("#details");
  dialog.innerHTML = `<div class="drawer-head"><h2 id="details-title">${title}</h2>
      <button class="btn" data-close>Закрыть</button></div>
    <p class="sub">${esc(subtitle)}</p><div class="total${cls}">${value}</div>
    <p class="formula">${formula}</p>${body}`;
  dialog.showModal();
  dialog.scrollTop = 0;
}

async function openDetails({ metric, title, scope }) {
  const { op, ...filter } = JSON.parse(scope);
  let { total, operations } = await api("/operations" + query(filter));
  if (op) {
    operations = operations.filter((s) => s.kind + s.id === op);
    total = operations[0];
  }
  const m = METRICS[metric];
  showDrawer(m.name, (title || "все товары и площадки") + (op || filter.date_from ? "" : ", " + periodText()),
    metric === "margin" ? pct(total.margin) : rub(total[metric]), neg(metric, total[metric]),
    m.formula + (metric === "margin" ? `: ${rub(total.profit)} ÷ ${rub(total.revenue)}` : ""),
    operations.map((s) => operationCard(s, metric)).join(""));
}

// ---------- Загрузка с площадок ----------
async function renderSync() {
  const [s, dirs] = await Promise.all([api("/sync"), api("/directories")]);
  const source = (code, name, first, corrected) => `<div><h3>${name}</h3>
    <div class="buttons"><button class="btn primary" data-sync="${code}" data-snapshot="first">Загрузить период</button>
    <button class="btn" data-sync="${code}" data-snapshot="corrected">Загрузить через сутки, с правками</button></div>
    <p class="sub">${first}<br>${corrected}</p></div>`;
  return panel("", "Загрузка с площадок", "имитация: сохранённые ответы вместо настоящего API", `<div class="sources">
      ${source("ozon", "Ozon", "Три новые операции, одна продажа ждёт сопоставления товара.", "В правках: комиссия за 05.12 выросла с 300 до 360 ₽.")}
      ${source("wb", "Wildberries", "Две новые продажи, на вторую не хватает остатка.", "В правках: логистика за 06.12, отмена продажи и возврат брака.")}</div>
      <p class="sub" style="margin-top:14px">Нажмите одну кнопку дважды: вторая загрузка ничего не изменит.</p>`)
    + (s.unmatched.length ? panel("", "Ждут сопоставления", "в прибыль пока не входят", s.unmatched.map((l) => `<form class="match" data-listing="${l.id}">
      <span><b>${esc(l.title)}</b><br><span class="sub">${esc(l.marketplace)}, артикул ${esc(l.external_sku)}, операций: ${l.waiting}</span></span>
      <select name="product_id" aria-label="Товар для артикула ${esc(l.external_sku)}"><option value="">Новый товар: ${esc(l.title)}</option>
        ${dirs.products.map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join("")}</select>
      <input type="hidden" name="product_name" value="${esc(l.title)}">
      <button class="btn">Сопоставить</button></form>`).join("")) : "")
    + panel("", "Протокол загрузок", "", !s.runs.length ? '<p class="empty">Загрузок ещё не было.</p>' : `<div class="scroll"><table>
      <thead><tr><th>Время</th><th class="l">Площадка</th><th>Получено</th><th>Новых</th><th>Изменено</th><th>Без изменений</th><th>Ждут</th><th>Продажи у площадки</th><th>Загружено</th><th class="l">Сверка</th></tr></thead>
      <tbody>${s.runs.map((r) => `<tr><td>${stamp(r.started_at)}</td><td class="l">${esc(r.marketplace)}</td><td>${r.received}</td><td>${r.created}</td><td>${r.updated}</td>
        <td>${r.unchanged}</td><td>${r.waiting}</td><td>${rub(r.control_total)}</td><td>${rub(r.loaded_total)}</td>
        <td class="l">${r.control_total === r.loaded_total ? "Сошлось" : `<span class="neg">Разница ${rub(r.loaded_total - r.control_total)}</span>`}</td></tr>`).join("")}</tbody></table></div>`);
}

// ---------- Журнал изменений ----------
const REASONS = {
  added: "новая операция", removed: "операция удалена или отменена", edited: "изменились данные операции",
  fifo: "сама операция не менялась, FIFO списал другие партии",
};

function changeItem(i) {
  const fields = i.fields.map((f) => f.field === "quantity" ? `количество: ${Math.abs(f.before)} → ${Math.abs(f.after)} шт.`
    : `${METRICS[f.field].name.toLowerCase()}: ${rub(f.before)} → ${rub(f.after)}`).join(", ");
  return `<li class="${i.reason}"><b>${i.kind === "sale" ? "Продажа" : "Возврат"} ${day(i.date)}, ${esc(i.marketplace)}, ${esc(i.product)}, ${i.quantity} шт.</b>
    <br>${REASONS[i.reason]}${fields ? "; " + fields : ""}. Прибыль: ${signed(i.profit_after - i.profit_before)}</li>`;
}

async function renderChanges() {
  const list = await api("/changes");
  return panel("", "Что изменилось и почему", "последние 50 изменений, показатели за всё время", !list.length
    ? '<p class="empty">Пока ничего не менялось. Добавьте операцию или загрузите данные площадки.</p>'
    : list.map((c, n) => `<details class="change" ${n ? "" : "open"}><summary><span><b>${esc(c.title)}</b><br><span class="sub">${stamp(c.created_at)}</span></span>
      <span>Прибыль: <b>${signed(c.profit_after - c.profit_before)}</b><br>Остатки: ${signed(c.stock_after - c.stock_before)}</span></summary>
      ${c.items.length ? `<ul>${c.items.map(changeItem).join("")}</ul>` : '<p class="empty">Прибыль не изменилась, поменялся только остаток.</p>'}</details>`).join(""));
}

// ---------- Формы ----------
async function openForm(kind) {
  const dirs = await api("/directories");
  const form = $(`#${kind} form`);
  const options = (list) => list.map((x) => `<option value="${x.id}">${esc(x.name)}</option>`).join("");
  form.reset();
  $(".error", form).textContent = "";
  form.date.value = form.date.max = iso(new Date());
  form.date.min = FIRST_DAY;
  form.product_id.innerHTML = options(dirs.products) + (kind === "receipt" ? '<option value="new">Новый товар…</option>' : "");
  if (kind === "sale") form.marketplace_id.innerHTML = options(dirs.marketplaces);
  else toggleNewProduct(form);
  $("#" + kind).showModal();
}

function openReturn(sale) {
  const form = $("#return form");
  form.reset();
  $(".error", form).textContent = "";
  $("[data-sale]", form).textContent = `По операции: ${sale.what} Можно вернуть: ${sale.max} шт.`;
  form.sale_id.value = sale.id;
  form.date.min = sale.date;
  form.date.value = form.date.max = iso(new Date());
  form.quantity.max = sale.max;
  form.quantity.value = 1;
  // Обычно площадка возвращает комиссию за штуку; значение можно исправить.
  form.commission_refund.value = Math.round(sale.commission / sale.sold) / 100;
  $("#return").showModal();
}

function toggleNewProduct(form) {
  const isNew = form.product_id.value === "new";
  $("[data-new-product]", form).hidden = !isNew;
  form.product_name.required = isNew;
}

async function submitForm(kind, form) {
  const body = Object.fromEntries(new FormData(form));
  if (body.product_id === "new") delete body.product_id;
  else delete body.product_name;
  const button = $(".primary", form);
  button.disabled = true;
  try {
    const before = (await api("/summary" + query())).total.profit;
    await post(`/${kind}s`, body);
    $("#" + kind).close();
    await render();
    const after = (await api("/summary" + query())).total.profit;
    const [a, b] = [period.date_from.value, period.date_to.value];
    const hidden = (a && body.date < a) || (b && body.date > b);
    toast({ sale: "Продажа добавлена. ", receipt: "Поступление добавлено. ", return: "Возврат добавлен. " }[kind]
      + (before === after ? "Прибыль за период не изменилась." : `Прибыль: было ${rub(before)}, стало ${rub(after)}.`)
      + (hidden ? " Операция не попадает в выбранный период." : ""));
  } catch (e) {
    $(".error", form).textContent = e.message;
  } finally {
    button.disabled = false;
  }
}

// ---------- Навигация и события ----------
const PAGES = { "#summary": renderSummary, "#operations": renderOperations, "#stock": renderStock, "#sync": renderSync, "#changes": renderChanges };
let renderId = 0;

async function render() {
  const id = ++renderId;
  const page = PAGES[location.hash] ? location.hash : "#summary";
  for (const a of document.querySelectorAll(".top nav a")) {
    if (a.getAttribute("href") === page) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  period.hidden = ["#sync", "#changes"].includes(page);
  markPreset();
  let html;
  const [a, b] = [period.date_from.value, period.date_to.value];
  if (a && b && a > b) {
    html = `<section class="panel"><h2>Начало периода позже конца</h2><p class="empty">Поменяйте даты местами.</p></section>`;
  } else {
    try { html = await PAGES[page](); }
    catch (e) { html = `<section class="panel"><h2>Не удалось загрузить данные</h2><p class="empty">${esc(e.message)}</p></section>`; }
  }
  if (id === renderId) view.innerHTML = html; // ответ на устаревший запрос не показываем
}

document.addEventListener("click", async (e) => {
  const el = e.target.closest("button");
  if (e.target.matches("dialog.drawer")) return e.target.close(); // клик по фону
  if (!el) return;
  const d = el.dataset;
  try {
    if (d.metric) await openDetails(d);
    else if ("stock" in d) await openStock(d.stock);
    else if (d.open) await openForm(d.open);
    else if (d.return) openReturn(JSON.parse(d.return));
    else if (d.sync) {
      el.disabled = true;
      const r = await post("/sync", { marketplace: d.sync, snapshot: d.snapshot });
      await render();
      toast(r.created || r.updated ? `Загружено: новых ${r.created}, изменено ${r.updated}. Что сдвинулось, видно в «Изменениях».`
        : "Новых данных нет, показатели не изменились.");
    }
    else if (el.id === "demo-reset") {
      if (!confirm("Вернуть исходные данные задания? Ваши изменения в демо удалятся.")) return;
      await api("/demo/reset", { method: "POST" });
      await render();
      toast("Исходные данные возвращены.");
    }
    else if ("close" in d) el.closest("dialog").close();
    else if (d.preset) {
      [period.date_from.value, period.date_to.value] = presetDates(d.preset);
      await render();
    } else if (d.delete && confirm(`Удалить операцию?\n\n${d.what}\n\nПоказатели пересчитаются, вернуть запись нельзя.`)) {
      await api(d.delete, { method: "DELETE" });
      await render();
      toast("Операция удалена, показатели пересчитаны.");
    }
  } catch (err) { toast(err.message); }
});

period.addEventListener("change", render);
period.addEventListener("submit", (e) => e.preventDefault());
for (const kind of ["receipt", "sale", "return"]) {
  $(`#${kind} form`).addEventListener("submit", (e) => { e.preventDefault(); submitForm(kind, e.target); });
}
$("#receipt select").addEventListener("change", (e) => toggleNewProduct(e.target.form));
view.addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  try {
    const r = await post(`/listings/${form.dataset.listing}/match`,
      form.product_id.value ? { product_id: form.product_id.value } : { product_name: form.product_name.value });
    await render();
    toast(`Артикул сопоставлен, проведено операций: ${r.created}.`);
  } catch (err) { toast(err.message); }
});
window.addEventListener("hashchange", render);
render();
