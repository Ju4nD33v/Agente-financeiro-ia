/* ConciliAI — interface web do sistema de conciliação. Sem dependências externas.
 * Todo conteúdo vindo da API é inserido como texto (textContent), nunca como HTML,
 * e nenhum estilo é escrito como atributo (CSP sem 'unsafe-inline'). */
"use strict";

const state = {
  access: null,
  refresh: sessionStorage.getItem("refresh_token"),
  me: null,
  tenantId: localStorage.getItem("tenant_id"),
  companyId: localStorage.getItem("company_id"),
  conversationId: null,
  plan: undefined,
  notifications: null,
};

// ------------------------------------------------------------------ utilidades

function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "class") el.className = value;
    // CSSOM em vez do atributo style: permitido pela CSP sem 'unsafe-inline'.
    else if (key === "style") el.style.cssText = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

const SVG_NS = "http://www.w3.org/2000/svg";
function s(tag, attrs, ...children) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else el.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

// Ícones de traço (24x24), desenhados com elementos SVG.
const ICONS = {
  home: ["M3 10.5 12 3l9 7.5", "M5 9.5V21h14V9.5", "M10 21v-6h4v6"],
  file: ["M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z", "M14 3v6h6", "M8 13h8", "M8 17h5"],
  swap: ["M7 4 3 8l4 4", "M3 8h14", "M17 20l4-4-4-4", "M21 16H7"],
  check: ["M9 12l2 2 4-4", "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z"],
  wallet: ["M3 7a2 2 0 0 1 2-2h13v4", "M3 7v11a2 2 0 0 0 2 2h15V9H5a2 2 0 0 1-2-2z", "M16 14.5h.01"],
  receipt: ["M5 3h14v18l-3-2-2 2-2-2-2 2-2-2-3 2z", "M9 8h6", "M9 12h6", "M9 16h3"],
  landmark: ["M3 21h18", "M4 10h16", "M12 3 3 8h18z", "M6 10v8", "M10 10v8", "M14 10v8", "M18 10v8"],
  sparkles: ["M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z", "M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z"],
  chart: ["M4 20V10", "M10 20V4", "M16 20v-7", "M22 20H2"],
  building: ["M4 21V5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v16", "M16 9h2a2 2 0 0 1 2 2v10", "M8 7h4", "M8 11h4", "M8 15h4", "M2 21h20"],
  gear: ["M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z", "M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"],
  bell: ["M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9", "M13.7 21a2 2 0 0 1-3.4 0"],
  search: ["M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16z", "M21 21l-4.3-4.3"],
  upload: ["M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4", "M17 8l-5-5-5 5", "M12 3v12"],
  download: ["M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4", "M7 10l5 5 5-5", "M12 15V3"],
  play: ["M6 4l14 8-14 8z"],
  plus: ["M12 5v14", "M5 12h14"],
  logout: ["M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4", "M16 17l5-5-5-5", "M21 12H9"],
  alert: ["M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z", "M12 9v4", "M12 17h.01"],
  arrowUp: ["M12 19V5", "M5 12l7-7 7 7"],
  arrowDown: ["M12 5v14", "M19 12l-7 7-7-7"],
  refresh: ["M21 12a9 9 0 1 1-2.6-6.4L21 8", "M21 3v5h-5"],
  send: ["M22 2 11 13", "M22 2l-7 20-4-9-9-4z"],
  plug: ["M9 2v6", "M15 2v6", "M6 8h12v4a6 6 0 0 1-12 0z", "M12 18v4"],
  users: ["M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2", "M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z", "M23 21v-2a4 4 0 0 0-3-3.9", "M16 3.1a4 4 0 0 1 0 7.8"],
  lock: ["M5 11h14v10H5z", "M8 11V7a4 4 0 0 1 8 0v4"],
  card: ["M2 5h20v14H2z", "M2 10h20"],
  clock: ["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M12 7v5l3 2"],
  x: ["M18 6 6 18", "M6 6l12 12"],
  menu: ["M3 6h18", "M3 12h18", "M3 18h18"],
  code: ["M8 6 2 12l6 6", "M16 6l6 6-6 6", "M14 4l-4 16"],
};
function icon(name, size) {
  return s("svg", { class: "svg-icon", viewBox: "0 0 24 24", width: size || 18, height: size || 18, "aria-hidden": "true" },
    (ICONS[name] || []).map((d) => s("path", { d })));
}

const brl = (v) => v === null || v === undefined || v === "" ? "—"
  : Number(v).toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
const compact = (v) => {
  const n = Math.abs(Number(v) || 0), sign = Number(v) < 0 ? "-" : "";
  if (n >= 1e6) return `${sign}R$ ${(n / 1e6).toLocaleString("pt-BR", { maximumFractionDigits: 1 })} mi`;
  if (n >= 1e3) return `${sign}R$ ${(n / 1e3).toLocaleString("pt-BR", { maximumFractionDigits: 1 })} mil`;
  return `${sign}R$ ${n.toLocaleString("pt-BR", { maximumFractionDigits: 0 })}`;
};
const num = (v) => Number(v || 0).toLocaleString("pt-BR");
const dateBR = (v) => v ? new Date(String(v).length === 10 ? v + "T12:00:00" : v).toLocaleDateString("pt-BR") : "—";
const dateTimeBR = (v) => v ? new Date(v).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" }) : "—";
const isoDay = (d) => new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
const MONTHS = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"];
const monthLabel = (ym) => { const [y, m] = String(ym).split("-"); return `${MONTHS[Number(m) - 1]}/${String(y).slice(2)}`; };
const cnpjFmt = (c) => { const d = String(c || "").replace(/\D/g, "");
  return d.length === 14 ? d.replace(/^(\d{2})(\d{3})(\d{3})(\d{4})(\d{2})$/, "$1.$2.$3/$4-$5") : c; };
const initials = (name) => String(name || "?").split(/\s+/).filter(Boolean).slice(0, 2).map((p) => p[0].toUpperCase()).join("");

// Situações em português, com o tom do chip.
const STATUS = {
  exact: ["Conciliada", "green"], approved: ["Aprovada", "green"], manual: ["Manual", "green"], paid: ["Paga", "green"],
  resolved: ["Resolvida", "green"], active: ["Ativa", "green"], succeeded: ["Sucesso", "green"], extracted: ["Processado", "green"],
  completed: ["Concluída", "green"], success: ["Sucesso", "green"], trialing: ["Em teste", "blue"],
  probable: ["Provável", "amber"], suggested: ["Sugerida", "amber"], partial: ["Parcial", "amber"],
  review_required: ["Revisar", "amber"], medium: ["Média", "amber"], processing: ["Processando", "blue"],
  received: ["Recebido", "blue"], open: ["Em aberto", "blue"], pending: ["Pendente", "amber"], running: ["Em execução", "blue"],
  divergent: ["Divergente", "red"], duplicate: ["Duplicado", "red"], error: ["Erro", "red"], high: ["Alta", "red"],
  failed: ["Falhou", "red"], past_due: ["Em atraso", "red"], cancelled: ["Cancelada", "red"], overdue: ["Vencida", "red"],
  rejected: ["Rejeitada", "red"], unmatched: ["Sem par", "amber"], ambiguous: ["Ambígua", "amber"], low: ["Baixa", "blue"],
  inactive: ["Inativa", "red"], dismissed: ["Descartada", "blue"], critical: ["Crítica", "red"],
  reconciled: ["Conciliada", "green"], not_reconciled: ["Não conciliada", "amber"],
};
const chip = (status, text) => {
  const [label, tone] = STATUS[status] || [status || "—", "blue"];
  return h("span", { class: "chip tone-" + tone, "data-status": status }, text || label);
};

function toast(message, error = false) {
  const el = h("div", { role: error ? "alert" : "status", class: "toast" + (error ? " error" : "") }, icon(error ? "alert" : "check"), message);
  (error && document.querySelector("dialog[open]") || document.body).append(el);
  setTimeout(() => el.remove(), 4500);
}

function table(columns, rows, empty = "Nenhum registro.") {
  if (!rows.length) return h("div", { class: "empty" }, empty);
  return h("div", { class: "table-wrap" }, h("table", {},
    h("thead", {}, h("tr", {}, columns.map((c) => h("th", { class: c.num ? "num" : "", scope: "col" }, c.label)))),
    h("tbody", {}, rows.map((row) => h("tr", {}, columns.map((c) =>
      h("td", { class: c.num ? "num" : "", "data-label": c.label }, c.render ? c.render(row) : row[c.key] ?? "—")))))));
}

let fieldSequence = 0;
function field(label, input, hint) {
  if (!input.id) input.id = "field-" + ++fieldSequence;
  if (hint) input.setAttribute("aria-describedby", input.id + "-hint");
  return h("div", { class: "field" }, h("label", { for: input.id }, label), input,
    hint ? h("div", { id: input.id + "-hint", class: "small muted" }, hint) : null);
}

function formValues(form) {
  const data = {};
  for (const el of form.querySelectorAll("input[name], select[name], textarea[name]")) {
    if (el.disabled) continue;
    if (el.type === "checkbox") data[el.name] = el.checked;
    else if (el.type !== "file" && el.value !== "") data[el.name] = el.value;
  }
  return data;
}

function card(title, ...children) {
  return h("div", { class: "card" }, title ? h("div", { class: "card-head" }, ...[].concat(title)) : null, ...children);
}
const heading = (text, extra) => [h("h2", {}, text), extra || null];

function pageHead(title, subtitle, ...actions) {
  return h("div", { class: "page-head" },
    h("div", {}, h("h1", {}, title), subtitle ? h("p", {}, subtitle) : null),
    actions.length ? h("div", { class: "actions" }, actions) : null);
}

function kpi(iconName, tone, label, value, trend) {
  return h("div", { class: "card kpi" },
    h("div", { class: "ico tone-" + tone }, icon(iconName, 20)),
    h("div", {}, h("div", { class: "label" }, label), h("div", { class: "value" }, value), trend || null));
}

function trendLine(current, previous, inverse = false) {
  const c = Number(current) || 0, p = Number(previous) || 0;
  if (!p) return h("div", { class: "trend muted" }, "sem base no mês anterior");
  const pct = ((c - p) / Math.abs(p)) * 100;
  const good = inverse ? pct <= 0 : pct >= 0;
  return h("div", { class: "trend " + (good ? "up" : "down") },
    `${pct >= 0 ? "▲" : "▼"} ${Math.abs(pct).toLocaleString("pt-BR", { maximumFractionDigits: 1 })}% vs mês anterior`);
}

function tabs(items, active, hrefFor) {
  return h("div", { class: "tabs" }, items.map(([key, label, count]) =>
    h("a", { href: hrefFor(key), class: key === active ? "active" : "", "aria-current": key === active ? "page" : null }, label,
      count !== undefined && count !== null ? h("span", { class: "count" }, num(count)) : null)));
}

function modal(title, body, { onSubmit, submitLabel = "Salvar", wide = false, destructive = false } = {}) {
  const close = () => box.close();
  const form = h("form", { onsubmit: onForm(async (data, el) => { if (onSubmit) await onSubmit(data, el); close(); }) },
    body, h("div", { class: "foot" }, h("button", { type: "button", onclick: close }, "Cancelar"),
      onSubmit ? h("button", { class: destructive ? "remove-confirm" : "primary", type: "submit" }, submitLabel) : null));
  const box = h("dialog", { class: "modal", "aria-label": title, onclose: () => box.remove() }, h("div", { class: "card-head" }, h("h2", {}, title),
    h("button", { class: "ghost", type: "button", "aria-label": "Fechar", onclick: close }, icon("x"))), form);
  if (wide) box.style.width = "min(900px, 100%)";
  box.addEventListener("cancel", (event) => {
    if (form.querySelector("button[type=submit]:disabled")) event.preventDefault();
  });
  document.body.append(box);
  box.showModal();
  const first = box.querySelector("input, select, textarea");
  if (first) first.focus();
  return close;
}

// ------------------------------------------------------------------ gráficos (SVG)

function lineChart(labels, series, { height = 240 } = {}) {
  const W = 640, H = height, L = 64, R = 14, T = 14, B = 30;
  const values = series.flatMap((x) => x.values.map(Number));
  const max = niceMax(Math.max(1000, ...values));
  const x = (i) => L + (labels.length < 2 ? (W - L - R) / 2 : (i * (W - L - R)) / (labels.length - 1));
  const y = (v) => T + (H - T - B) * (1 - Number(v) / max);
  const svg = s("svg", { class: "chart", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Gráfico de linhas" });
  for (let k = 0; k <= 4; k++) {
    const v = (max * k) / 4;
    svg.append(s("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), class: "chart-grid" }),
      s("text", { x: L - 8, y: y(v) + 4, "text-anchor": "end" }, compact(v)));
  }
  labels.forEach((label, i) => svg.append(s("text", { x: x(i), y: H - 8, "text-anchor": "middle" }, label)));
  series.forEach((serie, index) => {
    const points = serie.values.map((v, i) => `${x(i)},${y(v)}`);
    if (points.length > 1 && index === 0) {
      svg.append(s("path", { d: `M${x(0)},${y(0)} L${points.join(" L")} L${x(points.length - 1)},${y(0)} Z`,
        fill: serie.color, "fill-opacity": "0.08", stroke: "none" }));
    }
    svg.append(s("polyline", { points: points.join(" "), fill: "none", stroke: serie.color, "stroke-width": 2.5,
      "stroke-linejoin": "round", "stroke-linecap": "round" }));
    serie.values.forEach((v, i) => svg.append(s("circle", { cx: x(i), cy: y(v), r: 4, class: "chart-point", stroke: serie.color, "stroke-width": 2 },
      s("title", {}, `${serie.name} · ${labels[i]}: ${brl(v)}`))));
  });
  return svg;
}

function niceMax(v) {
  const power = Math.pow(10, Math.floor(Math.log10(v)));
  const step = [1, 2, 2.5, 5, 10].find((m) => m * power >= v) * power;
  return step;
}

function donut(segments, centerTop, centerBottom) {
  const total = segments.reduce((a, x) => a + Number(x.value || 0), 0);
  const r = 62, c = 2 * Math.PI * r;
  const svg = s("svg", { class: "chart", viewBox: "0 0 180 180", role: "img", "aria-label": "Gráfico de rosca" },
    s("circle", { cx: 90, cy: 90, r, fill: "none", class: "chart-track", "stroke-width": 20 }));
  let offset = 0;
  for (const seg of segments) {
    const len = total ? (Number(seg.value) / total) * c : 0;
    if (len > 0) {
      svg.append(s("circle", { cx: 90, cy: 90, r, fill: "none", stroke: seg.color, "stroke-width": 20,
        "stroke-dasharray": `${len} ${c - len}`, "stroke-dashoffset": -offset, transform: "rotate(-90 90 90)" },
        s("title", {}, `${seg.label}: ${num(seg.value)}`)));
    }
    offset += len;
  }
  svg.append(s("text", { x: 90, y: 88, "text-anchor": "middle", "font-size": 24, "font-weight": 700, class: "donut-value" }, centerTop),
    s("text", { x: 90, y: 108, "text-anchor": "middle", "font-size": 11, class: "donut-caption" }, centerBottom));
  const legend = h("div", { class: "legend" }, segments.map((seg) => {
    const dot = h("i"); dot.style.background = seg.color;
    return h("div", {}, dot, seg.label, h("b", {}, num(seg.value)));
  }));
  const wrap = h("div", { class: "grid cols-2e donut" }, svg, h("div", { class: "center-v" }, legend));
  wrap.style.alignItems = "center";
  return wrap;
}

function chartLegend(items) {
  return h("div", { class: "chart-legend" }, items.map(([label, color]) => {
    const dot = h("i"); dot.style.background = color; return h("span", {}, dot, label);
  }));
}

const COLORS = { blue: "#80b8ff", green: "#10b981", red: "#ef7777", amber: "#f59e0b", purple: "#a78bfa", gray: "#8191a9" };

// ------------------------------------------------------------------ API

async function api(path, { method = "GET", body, form, company = true, raw = false, retry = true } = {}) {
  const token = state.access;
  const companyId = state.companyId;
  const headers = {};
  if (state.access) headers.Authorization = "Bearer " + state.access;
  if (company && state.companyId) headers["X-Company-Id"] = state.companyId;
  let payload;
  if (form) payload = form;
  else if (body !== undefined) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }

  const response = await fetch(path, { method, headers, body: payload });
  if (response.status === 401 && retry && state.refresh && !["/auth/refresh", "/auth/login"].includes(path)) {
    const renewed = state.access !== token || await refreshSession();
    if (renewed && state.access && (!company || companyId === state.companyId)) {
      return api(path, { method, body, form, company, raw, retry: false });
    }
  }
  if (raw && response.ok) return response;
  if (response.status === 204) return null;
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : data.detail;
    const error = new Error(response.status === 429
      ? "Muitas tentativas. Aguarde alguns minutos antes de tentar novamente."
      : detail?.message || detail || `Erro ${response.status}`);
    error.status = response.status;
    error.code = data.detail?.code;
    throw error;
  }
  return data;
}

function setTokens(tokens) {
  state.access = tokens.access_token;
  if (tokens.refresh_token) {
    state.refresh = tokens.refresh_token;
    sessionStorage.setItem("refresh_token", tokens.refresh_token);
  }
}

// As consultas paralelas compartilham a mesma renovação do token de uso único.
let refreshing;
function refreshSession() {
  if (refreshing) return refreshing;
  const refresh = state.refresh;
  refreshing = api("/auth/refresh", { method: "POST", body: { refresh_token: refresh }, company: false, retry: false })
    .then((tokens) => {
      if (state.refresh !== refresh) return false;
      setTokens(tokens);
      return true;
    })
    .catch((error) => {
      if (state.refresh === refresh && [401, 403].includes(error.status)) logoutLocal();
      return false;
    })
    .finally(() => { refreshing = null; });
  return refreshing;
}

function logoutLocal() {
  state.access = null; state.refresh = null; state.me = null; state.conversationId = null; state.plan = undefined; state.notifications = null;
  sessionStorage.removeItem("refresh_token");
}

async function download(path, filename) {
  const response = await api(path, { raw: true });
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const link = h("a", { href: url, download: filename });
  document.body.append(link); link.click(); link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

const safe = (promise, fallback) => promise.catch(() => fallback);

// ------------------------------------------------------------------ rotas

const PAGES = {
  painel: ["Dashboard", "home", pageDashboard],
  documentos: ["Documentos", "file", pageDocuments],
  movimentacoes: ["Movimentações", "swap", pageTransactions],
  conciliacao: ["Conciliação", "check", pageReconciliation],
  financeiro: ["Contas a pagar/receber", "wallet", pageFinancial],
  fiscal: ["Conciliação fiscal", "receipt", pageFiscal],
  tributos: ["Receita Federal", "landmark", pageTax],
  assistente: ["Assistente IA", "sparkles", pageAgent],
  relatorios: ["Relatórios", "chart", pageReports],
  empresas: ["Empresas", "building", pageCompanies],
  configuracoes: ["Configurações", "gear", pageSettings],
};
// Endereços antigos continuam funcionando.
const ALIASES = { integracoes: "configuracoes?aba=integracoes", equipe: "configuracoes?aba=usuarios",
  assinatura: "configuracoes?aba=plano" };
const NO_COMPANY_OK = ["empresas", "configuracoes"];
const PUBLIC = { login: pageLogin, cadastro: pageRegister, "esqueci-senha": pageForgot,
  "redefinir-senha": pageReset, convite: pageInvitation };

function route() {
  const [name, query] = location.hash.replace(/^#\/?/, "").split("?");
  return { name: name || "painel", params: new URLSearchParams(query || "") };
}

async function render() {
  const root = document.getElementById("root");
  const { name, params } = route();
  document.querySelectorAll("dialog[open]").forEach((dialog) => dialog.close());
  if (ALIASES[name]) { location.replace("#/" + ALIASES[name]); return; }
  if (PUBLIC[name]) {
    document.title = "Concilia IA · Acesso";
    root.replaceChildren(PUBLIC[name](params)); return;
  }
  if (!state.access && state.refresh) await refreshSession();
  if (!state.access) { location.hash = "#/login"; return; }
  if (!state.me) {
    try { state.me = await api("/auth/me", { company: false }); }
    catch { logoutLocal(); location.hash = "#/login"; return; }
    chooseContext();
  }
  const key = PAGES[name] ? name : "painel";
  const page = PAGES[key];
  document.title = `${pageLabel(key)} · Concilia IA`;
  const content = h("main", { class: "content", id: "conteudo-principal", tabindex: "-1", "aria-busy": "true" },
    h("div", { class: "loading", role: "status" },
      h("span", { class: "loading-caption" }, icon("refresh"), "Carregando…"),
      h("div", { class: "grid kpis", "aria-hidden": "true" }, [1,2,3,4].map(() => h("div", { class: "skeleton" }))),
      h("div", { class: "skeleton", "aria-hidden": "true" })));
  root.replaceChildren(h("div", { class: "layout" },
    h("a", { class: "skip", href: "#conteudo-principal", onclick: (e) => { e.preventDefault(); content.focus(); } }, "Ir para o conteúdo"),
    sidebar(key), h("div", { class: "mobile-scrim", "aria-hidden": "true", onclick: closeNavigation }),
    h("div", { class: "main" }, topbar(), content)));
  loadChrome();
  if (!state.companyId && !NO_COMPANY_OK.includes(key)) {
    content.replaceChildren(pageHead(pageLabel(key)), card(null, h("div", { class: "onboarding" },
      h("div", { class: "ico tone-green" }, icon("building", 24)),
      h("h2", {}, "Comece pela sua carteira"),
      h("p", {}, "Nenhuma empresa disponível neste contexto. Cadastre ou selecione uma empresa para acessar os dados financeiros."),
      h("a", { href: "#/empresas", class: "btn primary" }, "Cadastre uma empresa"))));
    content.removeAttribute("aria-busy"); return;
  }
  try { content.replaceChildren(await page[2](params)); }
  catch (error) { content.replaceChildren(pageHead(pageLabel(key)), card(null, h("div", { class: "empty" }, h("p", { role: "alert" }, error.message),
    h("button", { onclick: render }, "Tentar novamente")))); }
  finally { content.removeAttribute("aria-busy"); }
}

function chooseContext() {
  const memberships = state.me.memberships || [];
  const membership = memberships.find((m) => m.tenant_id === state.tenantId) || memberships[0];
  state.tenantId = membership ? membership.tenant_id : null;
  const companies = membership ? membership.companies : [];
  if (!companies.some((c) => c.id === state.companyId)) state.companyId = companies[0] ? companies[0].id : null;
  localStorage.setItem("tenant_id", state.tenantId || "");
  localStorage.setItem("company_id", state.companyId || "");
}

function currentMembership() {
  return (state.me?.memberships || []).find((m) => m.tenant_id === state.tenantId);
}
const canWrite = () => ["owner", "admin", "accountant"].includes(currentMembership()?.role);
const isAdmin = () => ["owner", "admin"].includes((currentMembership() || {}).role);
const isOffice = () => currentMembership()?.tenant_type === "accounting_office";
const selectedCompany = () => currentMembership()?.companies?.find((c) => c.id === state.companyId);
const workspaceLabel = () => isOffice() ? "Escritório contábil" : "Empresa";
const pageLabel = (key) => key === "empresas" && isOffice() ? "Carteira de clientes" : PAGES[key][0];
const ROLE_LABEL = { owner: "Proprietário", admin: "Administrador", accountant: "Contador", user: "Usuário" };

async function reloadMe() {
  state.me = await api("/auth/me", { company: false });
  chooseContext();
}

function brand(compact = false) {
  return h("a", { class: compact ? "brand compact" : "brand", href: "#/painel", "aria-label": "Concilia IA, início" },
    h("img", { src: "/app/concilia.webp", alt: "", width: 48, height: 48 }),
    h("span", {}, "Concilia ", h("strong", {}, "IA")));
}

function sidebar(active) {
  const planName = h("strong", {}, state.plan ? state.plan.name : "Seu plano");
  const planInfo = h("div", { class: "small" }, state.plan ? state.plan.info : "Veja limites e uso");
  const membership = currentMembership();
  const groups = [
    ["Visão geral", ["painel", ...(isOffice() ? ["empresas"] : [])]],
    ["Operações", ["documentos", "movimentacoes", "conciliacao", "financeiro", "fiscal", "tributos"]],
    ["Inteligência", ["assistente", "relatorios"]],
    ["Gestão", [...(isOffice() ? [] : ["empresas"]), "configuracoes"]],
  ];
  const links = groups.map(([caption, keys]) => h("div", { class: "nav-group" },
    h("p", { class: "nav-caption" }, caption), keys.map((key) =>
      h("a", { href: "#/" + key, class: key === active ? "active" : "", "aria-current": key === active ? "page" : null },
        icon(PAGES[key][1]), pageLabel(key)))));
  return h("nav", { class: "sidebar", id: "navigation", "aria-label": "Principal", onkeydown: (e) => {
    if (e.key === "Escape") { e.preventDefault(); closeNavigation(); }
    if (e.key === "Tab" && e.currentTarget.classList.contains("open")) {
      const items = [...e.currentTarget.querySelectorAll("a[href],button:not(:disabled)")];
      if (e.shiftKey && document.activeElement === items[0]) { e.preventDefault(); items.at(-1)?.focus(); }
      else if (!e.shiftKey && document.activeElement === items.at(-1)) { e.preventDefault(); items[0]?.focus(); }
    }
  }, onclick: (e) => { if (e.target.closest("a")) closeNavigation(); } },
    h("button", { class: "menu-toggle", onclick: closeNavigation }, "Fechar menu"),
    brand(), h("div", { class: "workspace-id" }, h("div", { class: "workspace-icon" }, icon(isOffice() ? "users" : "building")),
      h("div", { class: "grow" }, h("small", {}, workspaceLabel()), h("strong", { title: membership?.tenant_name }, membership?.tenant_name || "Organização"))),
    h("div", { class: "nav" }, links, h("div", { class: "nav-group" }, h("p", { class: "nav-caption" }, "Desenvolvedores"),
      h("a", { href: "/app/developers/" }, icon("code"), "API Playground"))),
    h("div", { class: "sidebar-footer" }, h("div", { class: "plan-card", id: "plan-card" }, planName, planInfo,
      h("button", { class: "small", onclick: () => { location.hash = "#/configuracoes?aba=plano"; } }, "Ver planos"))));
}

function closeNavigation() {
  const nav = document.querySelector(".sidebar.open");
  if (!nav) return;
  nav.classList.remove("open");
  document.querySelector(".mobile-scrim")?.classList.remove("open");
  const trigger = document.querySelector(".topbar .menu-toggle");
  trigger.setAttribute("aria-expanded", "false"); trigger.focus();
}

function topbar() {
  const memberships = state.me.memberships || [];
  const membership = currentMembership();
  const search = h("input", { type: "search", placeholder: "Buscar movimentações…", "aria-label": "Buscar" });
  const searchForm = h("form", { class: "search", onsubmit: (e) => {
    e.preventDefault();
    location.hash = "#/movimentacoes?q=" + encodeURIComponent(search.value.trim());
  } }, icon("search"), search);

  const tenantSelect = memberships.length > 1 ? h("select", { "aria-label": "Organização", onchange: (e) => {
    state.tenantId = e.target.value; state.companyId = null; state.conversationId = null; state.plan = undefined; state.notifications = null; chooseContext(); render();
  } }, memberships.map((m) => h("option", { value: m.tenant_id, selected: m.tenant_id === state.tenantId }, m.tenant_name))) : null;
  const companies = membership ? membership.companies : [];
  const companySelect = companies.length ? h("select", { "aria-label": "Empresa", onchange: (e) => {
    state.companyId = e.target.value; state.conversationId = null; state.notifications = null; localStorage.setItem("company_id", state.companyId);
    if (route().name === "conciliacao" && route().params.has("id")) location.hash = "#/conciliacao";
    else render();
  } }, companies.map((c) => h("option", { value: c.id, selected: c.id === state.companyId }, c.trade_name || c.legal_name))) : null;

  const badgeDot = h("span", { class: "dot hidden", id: "notif-count" });
  const bell = h("div", { class: "rel" }, h("button", { class: "icon-btn", "aria-label": "Notificações", onclick: (e) => {
    e.stopPropagation(); toggleNotifications(bell);
  } }, icon("bell"), badgeDot));

  const menuButton = h("button", { class: "icon-btn menu-toggle", "aria-label": "Menu",
    "aria-controls": "navigation", "aria-expanded": "false", onclick: () => {
      const nav = document.getElementById("navigation");
      if (nav.classList.contains("open")) return closeNavigation();
      nav.classList.add("open");
      document.querySelector(".mobile-scrim")?.classList.add("open");
      menuButton.setAttribute("aria-expanded", "true");
      nav.querySelector("button").focus();
    } }, icon("menu"));
  return h("header", { class: "topbar" }, brand(true), menuButton, h("div", { class: "context-title" }, h("small", {}, isOffice() ? "Cliente selecionado" : "Empresa selecionada"), h("strong", { title: selectedCompany()?.legal_name }, selectedCompany()?.trade_name || selectedCompany()?.legal_name || "Sem empresa")), searchForm, h("div", { class: "spacer" }), tenantSelect, companySelect, bell,
    h("div", { class: "user" }, h("div", { class: "avatar" }, initials(state.me.full_name)),
      h("div", { class: "user-info" }, h("div", { class: "name" }, state.me.full_name),
        h("div", { class: "role" }, membership ? ROLE_LABEL[membership.role] || membership.role : ""))),
    h("button", { class: "icon-btn", title: "Sair", "aria-label": "Sair", onclick: async () => {
      try { await api("/auth/logout", { method: "POST", body: { refresh_token: state.refresh }, company: false }); } catch {}
      logoutLocal(); location.hash = "#/login";
    } }, icon("logout")));
}

// Plano na barra lateral e contador de notificações: carregados em segundo plano.
async function loadChrome() {
  const tenant = state.tenantId;
  const company = state.companyId;
  if (state.plan === undefined && state.tenantId) {
    state.plan = null;
    const sub = await safe(api(`/billing/tenants/${state.tenantId}/subscription`, { company: false }), null);
    if (tenant !== state.tenantId) return;
    if (sub && sub.plan) {
      const status = sub.subscription && sub.subscription.status === "trialing" && sub.subscription.trial_ends_at
        ? `Teste até ${dateBR(sub.subscription.trial_ends_at)}` : (STATUS[sub.subscription && sub.subscription.status] || ["Ativo"])[0];
      state.plan = { name: "Plano " + sub.plan.name, info: status };
    }
  }
  const box = document.getElementById("plan-card");
  if (box && state.plan) { box.children[0].textContent = state.plan.name; box.children[1].textContent = state.plan.info; }

  if (state.companyId && state.notifications === null) {
    state.notifications = [];
    const d = await safe(api("/dashboard"), null);
    if (company !== state.companyId) return;
    if (d) state.notifications = notificationsFrom(d);
  }
  const dot = document.getElementById("notif-count");
  if (dot && state.notifications && state.notifications.length) {
    dot.textContent = String(state.notifications.length); dot.classList.remove("hidden");
  }
}

function notificationsFrom(d) {
  const list = d.financial.alerts.map((a) => ({ text: a, href: "#/financeiro?status=overdue", tone: "warn" }));
  if (d.reconciliation.divergent) list.push({ text: `${d.reconciliation.divergent} divergência(s) bancária(s) aguardando revisão (todos os períodos).`, href: "#/conciliacao?aba=divergencias" });
  const otherReview = d.reconciliation.pending_review - d.reconciliation.divergent;
  if (otherReview > 0) list.push({ text: `${otherReview} outro(s) item(ns) de conciliação aguardando revisão (todos os períodos).`, href: "#/conciliacao?aba=pendentes", tone: "warn" });
  if (d.fiscal_findings.open_total) list.push({ text: `${d.fiscal_findings.open_total} pendência(s) fiscal(is) em aberto.`, href: "#/fiscal" });
  if (Number(d.tax.cbs_open_debits)) list.push({ text: `CBS em aberto: ${brl(d.tax.cbs_open_debits)}.`, href: "#/tributos", tone: "warn" });
  return list;
}

function toggleNotifications(anchor) {
  const existing = anchor.querySelector(".menu");
  if (existing) { existing.remove(); return; }
  const items = state.notifications || [];
  const menu = h("div", { class: "menu", onclick: (e) => e.stopPropagation() }, h("h3", {}, "Notificações"),
    items.length ? items.map((n) => h("a", { href: n.href, class: "alert-row" + (n.tone === "warn" ? " warn" : ""),
      onclick: () => menu.remove() }, icon("alert"), n.text)) : h("div", { class: "empty" }, "Nada pendente por aqui."));
  anchor.append(menu);
  setTimeout(() => document.addEventListener("click", () => menu.remove(), { once: true }));
}

window.addEventListener("hashchange", render);
window.addEventListener("DOMContentLoaded", render);

// ------------------------------------------------------------------ autenticação

function authCard(title, subtitle, form, links) {
  return h("div", { class: "auth" },
    h("aside", { class: "auth-brand" },
      brand(),
      h("div", {}, h("h2", {}, "Concilie cada centavo. ", h("em", {}, "Decida com confiança.")),
        h("p", {}, "Controle financeiro e fiscal para empresas e escritórios contábeis. Do extrato à conciliação, em um único ambiente."),
        h("div", { class: "auth-flow", "aria-label": "Extratos e contabilidade passam pela conferência e conciliação" },
          h("div", { class: "flow-node" }, icon("file"), "Documentos"), h("div", { class: "flow-link", "aria-hidden": "true" }),
          h("div", { class: "flow-node" }, icon("swap"), "Conferência"), h("div", { class: "flow-link", "aria-hidden": "true" }),
          h("div", { class: "flow-node" }, icon("check"), "Conciliação")),
        h("ul", {}, ["Conciliação bancária com revisão assistida", "Financeiro, notas fiscais e tributos", "Assistente com os dados da empresa"].map((t) => h("li", {}, icon("check"), t)))),
      h("p", { class: "auth-foot" }, icon("lock"), "Dados isolados por organização. Credenciais cifradas.")),
    h("main", { class: "auth-form" }, h("div", { class: "box" }, h("h1", {}, title),
      h("p", { class: "muted" }, subtitle), form, h("p", { class: "small center" }, links))));
}

function submitter(handler) {
  return async (event) => {
    event.preventDefault();
    const button = event.target.querySelector("button[type=submit]");
    if (button?.disabled) return;
    const dismiss = event.target.closest("dialog")?.querySelectorAll("button[type=button]") || [];
    for (const b of dismiss) b.disabled = true;
    if (button) { button.disabled = true; button.setAttribute("aria-busy", "true"); }
    try { await handler(formValues(event.target), event.target); }
    catch (error) { toast(error.message, true); throw error; }
    finally { if (button) { button.disabled = button.dataset.blocked === "true"; button.removeAttribute("aria-busy"); } for (const b of dismiss) b.disabled = false; }
  };
}
// Variante que não propaga o erro (formulários fora de modal).
const onForm = (handler) => { const run = submitter(handler); return (e) => run(e).catch(() => {}); };

function pageLogin() {
  return authCard("Entrar", "Acesse sua conta para continuar.", h("form", { onsubmit: onForm(async (data) => {
    setTokens(await api("/auth/login", { method: "POST", body: data, company: false }));
    state.me = null; location.hash = "#/painel";
  }) },
    field("E-mail", h("input", { name: "email", type: "email", required: true, autocomplete: "username" })),
    field("Senha", h("input", { name: "password", type: "password", required: true, autocomplete: "current-password" })),
    h("button", { class: "primary", type: "submit" }, "Entrar")),
    [h("a", { href: "#/cadastro" }, "Criar conta"), " · ", h("a", { href: "#/esqueci-senha" }, "Esqueci a senha")]);
}

// O servidor é a fonte da versão dos documentos. Não habilitar cadastro
// até carregar o texto; nenhuma opção de aceite vem marcada.
function legalConsent(submit) {
  const check = h("input", { type: "checkbox", name: "accept_terms", required: true, disabled: true, id: "legal-accept" });
  const version = h("input", { type: "hidden", name: "terms_version" });
  const status = h("p", { class: "small muted", role: "status" }, "Carregando os termos…");
  let documentData = null;
  const read = h("button", { type: "button", class: "legal-link", disabled: true, onclick: () => showLegal(documentData, read) },
    "Ler Termos de Uso e Aviso de Privacidade");
  const retry = h("button", { type: "button", class: "small", hidden: true, onclick: load }, "Tentar novamente");
  const view = h("section", { class: "legal-consent", "aria-label": "Termos de cadastro" },
    read, h("div", { class: "legal-check" }, check,
      h("label", { for: "legal-accept" }, "Li e aceito os Termos de Uso e declaro ciência do Aviso de Privacidade.")),
    version, status, retry);

  async function load() {
    check.checked = false; check.disabled = true; submit.disabled = true; submit.dataset.blocked = "true"; read.disabled = true;
    retry.hidden = true; version.value = ""; status.textContent = "Carregando os termos…";
    try {
      documentData = await api("/legal/terms", { company: false });
      version.value = documentData.version; read.disabled = false;
      if (!documentData.registration_available) {
        status.textContent = "Cadastro comercial indisponível: termos em revisão.";
        return;
      }
      check.disabled = false; submit.disabled = false; submit.dataset.blocked = "false";
      status.textContent = documentData.draft
        ? "Minuta para ambiente de teste; não é uma publicação comercial."
        : "Obrigatório para continuar. Você pode ler e salvar uma cópia.";
    } catch {
      status.textContent = "Não foi possível carregar os termos. Tente novamente.";
      retry.hidden = false;
    }
  }
  void load();
  return { view, reload: load };
}

function showLegal(d, opener) {
  if (!d) return;
  const close = () => dialog.close();
  const provider = d.provider;
  const legalSections = sections => sections.map(section =>
    h("section", { class: "legal-section" }, h("h3", {}, section.title), h("p", {}, section.body)));
  const saveCopy = () => {
    const lines = [d.title, "Versão: " + d.version, "SHA-256: " + d.sha256,
      d.draft ? "MINUTA — ambiente de teste" : "", "",
      "Fornecedor: " + provider.legal_name, "CNPJ: " + provider.cnpj, "Endereço: " + provider.address,
      "Suporte: " + provider.support_email, "Privacidade: " + provider.privacy_email, "",
      "TERMOS DE USO", ...d.terms.flatMap(x => [x.title, x.body, ""]),
      "AVISO DE PRIVACIDADE", ...d.privacy.flatMap(x => [x.title, x.body, ""])];
    const url = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/plain;charset=utf-8" }));
    const link = h("a", { href: url, download: "concilia-ia-termos-" + d.revision + ".txt" });
    document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast("Cópia dos termos preparada.");
  };
  const title = h("h2", { id: "legal-title", tabindex: "-1" }, "Termos de Uso e Aviso de Privacidade");
  const dialog = h("dialog", { class: "modal legal-modal", "aria-labelledby": "legal-title", onclose: () => {
    dialog.remove(); if (opener.isConnected) opener.focus();
  } },
    h("header", { class: "legal-header" }, title, h("button", { type: "button", class: "ghost", "aria-label": "Fechar termos", onclick: close }, icon("x"))),
    h("div", { class: "legal-body", tabindex: "0", "aria-label": "Conteúdo dos termos" },
      d.draft ? h("p", { class: "legal-draft", role: "note" }, "Minuta para demonstração. Publicação comercial depende de identificação e revisão jurídica.") : null,
      h("p", { class: "small muted" }, "Revisão: " + d.revision),
      h("dl", { class: "legal-provider" }, h("dt", {}, "Fornecedor"), h("dd", {}, provider.legal_name),
        h("dt", {}, "CNPJ"), h("dd", {}, provider.cnpj), h("dt", {}, "Endereço"), h("dd", {}, provider.address),
        h("dt", {}, "Suporte"), h("dd", {}, provider.support_email), h("dt", {}, "Privacidade"), h("dd", {}, provider.privacy_email)),
      h("h2", {}, "Termos de Uso"), legalSections(d.terms),
      h("h2", {}, "Aviso de Privacidade"), legalSections(d.privacy),
      h("p", { class: "small muted legal-version" }, "Versão: " + d.version)),
    h("footer", { class: "legal-footer" }, h("button", { type: "button", onclick: saveCopy }, icon("download"), "Salvar uma cópia"),
      h("button", { type: "button", class: "primary", onclick: close }, "Voltar ao cadastro")));
  document.body.append(dialog); dialog.showModal(); title.focus();
}

function pageRegister() {
  const submit = h("button", { class: "primary", type: "submit", disabled: true }, "Criar conta e iniciar teste grátis");
  const consent = legalConsent(submit);
  const profile = h("div", { class: "profile-choice", role: "status" }, h("strong", {}, "Escritório de contabilidade"), "Cadastre clientes e acompanhe cada empresa em um contexto separado.");
  const companyFields = h("div", { hidden: true },
    field("Razão social", h("input", { name: "company_legal_name", disabled: true })),
    field("CNPJ", h("input", { name: "company_cnpj", disabled: true })));
  return authCard("Criar conta", "Comece o período de teste grátis.", h("form", { onsubmit: onForm(async (data) => {
    try { await api("/auth/register", { method: "POST", body: data, company: false }); }
    catch (error) { if (error.code === "terms_version_mismatch") void consent.reload(); throw error; }
    setTokens(await api("/auth/login", { method: "POST", body: { email: data.email, password: data.password }, company: false }));
    state.me = null; location.hash = "#/painel";
  }) },
    field("Nome", h("input", { name: "full_name", required: true })),
    field("E-mail", h("input", { name: "email", type: "email", required: true })),
    field("Senha (mín. 8)", h("input", { name: "password", type: "password", minlength: 8, required: true })),
    field("Organização", h("input", { name: "tenant_name", required: true, placeholder: "Ex. Aurora Tech" }),
      "Nome da empresa ou do escritório que vai usar o sistema. Um escritório pode cadastrar clientes depois."),
    field("Tipo", h("select", { name: "tenant_type", onchange: (e) => { companyFields.hidden = e.target.value !== "direct_company";
      profile.replaceChildren(h("strong", {}, companyFields.hidden ? "Escritório de contabilidade" : "Empresa"), companyFields.hidden ? "Cadastre clientes e acompanhe cada empresa em um contexto separado." : "Acompanhe os documentos, o caixa e as conciliações da sua empresa.");
      for (const input of companyFields.querySelectorAll("input")) {
        input.required = !companyFields.hidden;
        input.disabled = companyFields.hidden;
      } } },
      h("option", { value: "accounting_office" }, "Escritório de contabilidade"),
      h("option", { value: "direct_company" }, "Empresa"))),
    profile, companyFields, consent.view, submit),
    [h("a", { href: "#/login" }, "Já tenho conta")]);
}

function pageForgot() {
  return authCard("Recuperar senha", "Enviaremos as instruções para o seu e-mail.", h("form", { onsubmit: onForm(async (data) => {
    const result = await api("/auth/password-reset/request", { method: "POST", body: data, company: false });
    toast(result.message);
  }) }, field("E-mail", h("input", { name: "email", type: "email", required: true })),
    h("button", { class: "primary", type: "submit" }, "Enviar instruções")), [h("a", { href: "#/login" }, "Voltar")]);
}

function pageReset(params) {
  return authCard("Nova senha", "Escolha uma senha com pelo menos 8 caracteres.", h("form", { onsubmit: onForm(async (data) => {
    await api("/auth/password-reset/confirm", { method: "POST", body: { token: params.get("token"), new_password: data.new_password }, company: false });
    toast("Senha redefinida. Entre novamente."); location.hash = "#/login";
  }) }, field("Nova senha", h("input", { name: "new_password", type: "password", minlength: 8, required: true })),
    h("button", { class: "primary", type: "submit" }, "Salvar")), [h("a", { href: "#/login" }, "Voltar")]);
}

function pageInvitation(params) {
  const submit = h("button", { class: "primary", type: "submit", disabled: true }, "Entrar na organização");
  const consent = legalConsent(submit);
  return authCard("Aceitar convite", "Se você já tem conta com este e-mail, entre primeiro e abra o link novamente.",
    h("form", { onsubmit: onForm(async (data) => {
      try { setTokens(await api("/auth/invitations/accept", { method: "POST", body: { token: params.get("token"), ...data }, company: false })); }
      catch (error) { if (error.code === "terms_version_mismatch") void consent.reload(); throw error; }
      state.me = null; location.hash = "#/painel"; render();
    }) },
      field("Seu nome", h("input", { name: "full_name" })),
      field("Crie uma senha", h("input", { name: "password", type: "password", minlength: 8 })),
      consent.view, submit), [h("a", { href: "#/login" }, "Entrar")]);
}

// ------------------------------------------------------------------ dashboard

async function pageDashboard() {
  const d = await api("/dashboard");
  state.notifications = notificationsFrom(d);
  const r = d.reconciliation;
  const flow = d.cash_flow;
  const cur = flow[flow.length - 1] || { inflow: 0, outflow: 0, net: 0 };
  const prev = flow[flow.length - 2] || { inflow: 0, outflow: 0, net: 0 };
  const rate = r.reconciliation_rate === null ? "—" : r.reconciliation_rate.replace(".", ",") + "%";
  const conciliated = r.reconciled, divergent = r.divergent_transactions;
  const pending = r.pending - divergent;

  const alerts = notificationsFrom(d);
  const quick = [...(isOffice() ? [["building", "Carteira de clientes", "#/empresas"]] : []), ...(canWrite() ? [["upload", "Enviar documento", "#/documentos"], ["play", "Executar conciliação", "#/conciliacao?executar=1"]] : [["file", "Ver documentos", "#/documentos"]]),
    ["sparkles", "Perguntar à IA", "#/assistente"], ["download", "Gerar relatório", "#/relatorios"]];

  return h("div", {},
    pageHead("Dashboard", isOffice() ? "Acompanhe a conciliação, o caixa e as pendências do cliente selecionado." : "Visão geral da conciliação, do caixa e das pendências da empresa.",
      h("button", { onclick: () => { location.hash = "#/relatorios"; } }, icon("download"), "Exportar"),
      canWrite() ? h("button", { class: "primary", onclick: () => { location.hash = "#/conciliacao?executar=1"; } }, icon("play"), "Executar conciliação") : null),
    h("section", { class: "dashboard-intro", "aria-label": "Contexto financeiro atual" },
      h("div", { class: "intro-main" }, h("div", { class: "intro-label" }, icon(isOffice() ? "users" : "building"), isOffice() ? "Ambiente contábil" : "Ambiente empresarial"),
        h("h2", {}, selectedCompany()?.trade_name || selectedCompany()?.legal_name || "Empresa"), h("p", {}, isOffice() ? "Os indicadores abaixo pertencem exclusivamente ao cliente selecionado." : "Seus indicadores, conciliações e pendências em um único lugar.")),
      isOffice() ? h("div", { class: "context-count" }, h("b", {}, num(currentMembership()?.companies?.length)), h("span", { class: "small muted" }, "empresas acessíveis"), h("a", { href: "#/empresas" }, "Ver carteira de clientes")) : h("a", { class: "btn", href: "#/documentos" }, icon("file"), "Ver documentos")),
    h("div", { class: "grid kpis" },
      kpi("arrowUp", "green", "Entradas do mês", brl(cur.inflow), trendLine(cur.inflow, prev.inflow)),
      kpi("arrowDown", "red", "Saídas do mês", brl(cur.outflow), trendLine(cur.outflow, prev.outflow, true)),
      kpi("check", "blue", "Conciliação do mês", rate, h("div", { class: "trend muted" }, `${num(conciliated)} de ${num(r.bank_transactions)} transações do extrato`)),
      kpi("alert", "amber", "Pendências do mês", num(r.pending),
        h("div", { class: "trend muted" }, `${num(divergent)} com divergência no extrato`))),
    h("div", { class: "grid cols-2" },
      card(heading("Fluxo financeiro", chartLegend([["Entradas", COLORS.green], ["Saídas", COLORS.red]])),
        lineChart(flow.map((m) => monthLabel(m.month)), [
          { name: "Entradas", color: COLORS.green, values: flow.map((m) => m.inflow) },
          { name: "Saídas", color: COLORS.red, values: flow.map((m) => m.outflow) }])),
      card(heading("Status da conciliação do mês"),
        donut([{ label: "Conciliadas", value: conciliated, color: COLORS.green },
          { label: "Outras pendências", value: pending, color: COLORS.amber },
          { label: "Com divergência", value: divergent, color: COLORS.red }], rate, "conciliado"),
        h("p", { class: "small muted" }, "Transações do extrato no período. Alertas de revisão e fiscais incluem outros períodos."))),
    h("div", { class: "grid cols-3", style: "margin-top:16px" },
      card(heading("Alertas", h("span", { class: "chip tone-red" }, num(alerts.length))),
        alerts.length ? alerts.slice(0, 6).map((a) => h("a", { href: a.href, class: "alert-row" + (a.tone === "warn" ? " warn" : "") },
          icon("alert"), a.text)) : h("div", { class: "empty" }, "Nenhum alerta. Tudo em dia.")),
      card(heading("Contas a pagar e receber", h("a", { href: "#/financeiro" }, "Ver todas")),
        summaryLine("A pagar em aberto", brl(d.financial.payable.open_amount)),
        summaryLine("A pagar vencido", brl(d.financial.payable.overdue_amount), "down"),
        summaryLine("A receber em aberto", brl(d.financial.receivable.open_amount)),
        summaryLine("A receber vencido", brl(d.financial.receivable.overdue_amount), "down"),
        summaryLine("CBS em aberto", brl(d.tax.cbs_open_debits))),
      card(heading("Ações rápidas"), h("div", { class: "quick" }, quick.map(([ico, label, href]) =>
        h("button", { onclick: () => { location.hash = href; } }, h("span", { class: "kpi" }, h("span", { class: "ico tone-blue" }, icon(ico))), label))))));
}

function summaryLine(label, value, tone) {
  return h("div", { class: "list-item" }, h("div", { class: "grow muted" }, label), h("strong", { class: tone || "" }, value));
}

// ------------------------------------------------------------------ documentos

const FILE_TONES = { pdf: "red", csv: "green", xlsx: "green", xls: "green", ofx: "blue", xml: "purple", jpg: "amber", jpeg: "amber", png: "amber" };
const SOURCE_LABEL = { bank: "Extrato bancário", accounting: "Contabilidade / ERP", fiscal: "Documento fiscal" };

async function pageDocuments(params) {
  const [documents, accounts] = await Promise.all([api("/documents/"), canWrite() ? api("/bank-accounts/") : []]);
  const source = h("select", { name: "source" }, Object.entries(SOURCE_LABEL).map(([v, l]) => h("option", { value: v }, l)));
  const account = h("select", { name: "bank_account_id" }, h("option", { value: "" }, "Sem conta vinculada"),
    accounts.map((a) => h("option", { value: a.id }, `${bankLabel(a)} · ${a.account_number}`)));
  const fileInput = h("input", { type: "file", class: "hidden", multiple: true,
    accept: ".csv,.ofx,.xlsx,.xls,.pdf,.xml,.jpg,.jpeg,.png", onchange: () => addFiles(fileInput.files) });
  const progress = h("p", { class: "small muted", role: "status" });
  const bankControls = h("div", { class: "stack" }, field("Conta bancária", account),
    h("div", { class: "actions" },
      h("button", { class: "small", onclick: () => bankDialog(null, (a) => {
        account.append(h("option", { value: a.id }, bankLabel(a) + " · " + a.account_number));
        account.value = a.id;
      }) }, "Nova conta"),
      h("a", { href: "#/configuracoes?aba=contas" }, "Gerenciar contas")));
  source.onchange = () => { bankControls.hidden = source.value !== "bank"; };
  if (params.get("origem") === "accounting") source.value = "accounting";
  source.onchange();
  let busy = false;

  const pending = [];
  const queue = h("div", { class: "upload-queue", hidden: true });
  function addFiles(files) {
    if (busy) return;
    for (const file of files) {
      if (!pending.some((f) => f.name === file.name && f.size === file.size && f.lastModified === file.lastModified)) pending.push(file);
    }
    fileInput.value = "";
    showQueue();
  }

  function showQueue() {
    queue.hidden = !pending.length;
    queue.replaceChildren(
      h("strong", {}, pending.length + " arquivo(s) selecionado(s)"),
      h("p", { class: "small muted" }, "Confira a origem antes de enviar. Selecione arquivos de uma só origem por vez."),
      ...pending.map((file, i) => h("div", { class: "list-item" },
        h("div", { class: "grow" }, h("div", { class: "title", title: file.name }, file.name),
          h("span", { class: "small muted" }, Math.ceil(file.size / 1024) + " KB")),
        h("button", { class: "small danger", disabled: busy, onclick: () => {
          pending.splice(i, 1);
          showQueue();
        } }, "Retirar"))),
      h("div", { class: "actions" },
        h("button", { class: "primary", disabled: busy, onclick: send }, busy ? "Enviando…" : "Confirmar envio"),
        h("button", { disabled: busy, onclick: () => { pending.length = 0; showQueue(); } }, "Limpar seleção")));
  }

  async function send() {
    if (!pending.length || busy) return;
    busy = true;
    showQueue();
    source.disabled = account.disabled = fileInput.disabled = true;
    zone.setAttribute("aria-busy", "true");
    const origin = source.value;
    const bank = origin === "bank" ? account.value : "";
    const errors = [];
    const company = state.companyId;
    const sent = [];
    for (const file of [...pending]) {
      if (!zone.isConnected) return;
      progress.textContent = "Enviando " + file.name + "…";
      const body = new FormData();
      body.append("file", file);
      body.append("source", origin);
      if (bank) body.append("bank_account_id", bank);
      try {
        sent.push(await api("/documents/upload", { method: "POST", form: body }));
        pending.splice(pending.indexOf(file), 1);
      } catch (e) { errors.push(file.name + " — " + e.message); }
    }
    if (!zone.isConnected) return;
    progress.textContent = "";
    source.disabled = account.disabled = fileInput.disabled = busy = false;
    zone.removeAttribute("aria-busy");
    showQueue();
    if (sent.length) await render();
    if (route().name !== "documentos" || company !== state.companyId) return;
    if (!sent.length) {
      modal("Confira os arquivos", h("ul", {}, errors.map((text) => h("li", {}, text))));
      return;
    }
    modal("Confirmar processamento", h("div", { class: "stack" },
      h("p", {}, "Upload concluído. Confira os documentos antes de extrair os dados. Se cancelar, eles permanecerão na lista como recebidos."),
      h("ul", {}, sent.map((d) => h("li", {}, d.original_name + " · " + SOURCE_LABEL[d.source]))),
      errors.length ? h("div", { role: "alert" }, "Não enviados. Selecione novamente para tentar outra vez.",
        h("ul", {}, errors.map((message) => h("li", {}, message)))) : null), {
      submitLabel: "Confirmar processamento",
      onSubmit: async (_, form) => {
        const failures = [];
        for (const d of sent) {
          if (!form.isConnected) break;
          try { await api("/documents/" + d.id + "/process", { method: "POST" }); }
          catch (e) { failures.push(d.original_name + " — " + e.message); }
        }
        if (!form.isConnected) return;
        state.notifications = null;
        await render();
        if (failures.length) modal("Falhas no processamento", h("ul", {}, failures.map((text) => h("li", {}, text))));
        else toast("Processamento concluído. Confira a situação dos arquivos.");
      }
    });
  }

  function removeDocument(d) {
    modal("Retirar documento", h("div", { class: "stack" },
      h("strong", {}, d.original_name),
      h("p", {}, "Esta ação exclui o arquivo e as movimentações importadas sem vínculo. Não é possível desfazer. O envio continua contando na cota do mês."),
      h("p", { class: "muted" }, "Arquivos vinculados a conciliações, baixas ou documentos fiscais são protegidos.")), {
      destructive: true, submitLabel: "Confirmar retirada",
      onSubmit: async () => {
        const response = await api("/documents/" + d.id, { method: "DELETE", raw: true });
        state.notifications = null;
        toast(response.status === 202 ? "Registro retirado. A exclusão do arquivo no servidor requer atenção." : "Documento retirado.", response.status === 202);
        render();
      }
    });
  }

  const zone = h("div", { class: "dropzone", tabindex: 0, role: "button", "aria-label": "Selecionar arquivos para envio",
    onclick: () => { if (!busy) fileInput.click(); }, onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); if (!busy) fileInput.click(); } },
    ondragover: (e) => { e.preventDefault(); zone.classList.add("over"); },
    ondragleave: () => zone.classList.remove("over"),
    ondrop: (e) => { e.preventDefault(); zone.classList.remove("over"); addFiles(e.dataTransfer.files); } },
    h("div", { class: "ico tone-blue" }, icon("upload", 26)),
    h("h3", {}, "Arraste e solte os arquivos aqui"),
    h("p", { class: "muted" }, "ou ", h("strong", {}, "clique para selecionar")),
    h("p", { class: "small muted" }, "CSV, OFX, XLSX, XLS, PDF, XML, JPG e PNG"));

  const counts = documents.reduce((acc, d) => { acc[d.status] = (acc[d.status] || 0) + 1; return acc; }, {});
  const recent = documents.map((d) => {
    const ext = (d.original_name.split(".").pop() || "").toLowerCase();
    return h("div", { class: "list-item" },
      h("div", { class: "file-ico tone-" + (FILE_TONES[ext] || "blue") }, ext.toUpperCase().slice(0, 4)),
      h("div", { class: "grow" }, h("div", { class: "title" }, d.original_name),
        h("div", { class: "small muted" }, `${SOURCE_LABEL[d.source] || d.source} · ${dateTimeBR(d.created_at)}`)),
      chip(d.status),
      h("div", { class: "actions" },
        canWrite() && ["received", "error"].includes(d.status) ? h("button", { class: "small", onclick: async () => {
          try { await api(`/documents/${d.id}/process`, { method: "POST" }); toast("Processado."); render(); } catch (e) { toast(e.message, true); }
        } }, d.status === "received" ? "Confirmar processamento" : "Tentar processar") : null,
        canWrite() && d.status === "review_required" ? h("button", { class: "small primary", onclick: () => reviewExtraction(d) }, "Conferir") : null,
        isAdmin() && !d.integration_id && d.status !== "processing"
          ? h("button", { class: "small danger", onclick: () => removeDocument(d) }, "Retirar") : null,
        h("button", { class: "small ghost", title: "Baixar", "aria-label": "Baixar", onclick: () =>
          download(`/documents/${d.id}/download`, d.original_name).catch((e) => toast(e.message, true)) }, icon("download"))));
  });

  return h("div", {},
    pageHead("Documentos", "Envie extratos, relatórios contábeis e notas fiscais para processamento.",
      h("a", { class: "btn", href: "#/conciliacao" }, "Ir para conciliação")),
    h("div", { class: "grid kpis" },
      kpi("file", "blue", "Arquivos enviados", num(documents.length)),
      kpi("check", "green", "Processados", num(counts.extracted)),
      kpi("alert", "amber", "Para conferir", num(counts.review_required)),
      kpi("x", "red", "Com erro", num(counts.error))),
    h("div", { class: "grid cols-2" },
      canWrite() ? card(heading("Enviar arquivos"), h("div", { class: "form-grid", style: "margin-bottom:14px" },
        field("Origem", source), bankControls), zone, fileInput, queue, progress)
        : card("Documentos", "Seu perfil permite consultar e baixar os arquivos desta empresa."),
      card(heading("Como funciona"), h("div", { class: "legend" },
        ["Selecione os arquivos, confirme o envio e depois confirme o processamento para extrair os dados.", "PDFs e imagens com leitura incerta vão para conferência.",
          "Arquivos repetidos são identificados e não duplicam lançamentos.", "Depois, execute a conciliação em Conciliação."]
          .map((t, i) => h("div", {}, h("span", { class: "chip tone-blue" }, String(i + 1)), t))))),
    card(heading("Arquivos recentes", h("span", { class: "muted small" }, `${num(documents.length)} arquivo(s)`)),
      recent.length ? recent : h("div", { class: "empty" }, "Nenhum arquivo enviado ainda.")));
}

async function reviewExtraction(doc) {
  const extraction = await api(`/documents/${doc.id}/extraction`);
  const text = h("textarea", { name: "payload", rows: 16, class: "mono" }, JSON.stringify({
    transactions: extraction.pending_transactions || [], fiscal_documents: extraction.pending_fiscal_documents || [] }, null, 2));
  const closeReview = modal(`Conferência: ${doc.original_name}`, h("div", {},
    h("p", { class: "muted small" }, (extraction.issues || []).join(" ") || "Revise os dados extraídos antes de confirmar."), text,
    h("button", { type: "button", class: "danger", onclick: async () => {
      try { await api(`/documents/${doc.id}/discard-extraction`, { method: "POST" }); closeReview(); toast("Extração descartada."); render(); }
      catch (error) { toast(error.message, true); }
    } }, "Descartar extração")), {
    submitLabel: "Confirmar dados", wide: true,
    onSubmit: async () => {
      await api(`/documents/${doc.id}/confirm`, { method: "POST", body: JSON.parse(text.value) });
      toast("Dados confirmados."); render();
    } });
}

// ------------------------------------------------------------------ movimentações

async function pageTransactions(params) {
  const limit = 50;
  const offset = Math.max(0, parseInt(params.get("offset"), 10) || 0);
  const today = new Date();
  const filters = {
    date_from: params.get("date_from") || isoDay(new Date(today.getFullYear(), today.getMonth() - 2, 1)),
    date_to: params.get("date_to") || isoDay(today),
    source: params.get("source") ?? "bank", direction: params.get("direction") || "",
    reconciled: params.get("reconciled") || "", q: params.get("q") || "",
  };
  const qs = new URLSearchParams(Object.entries(filters).filter(([, v]) => v !== ""));
  const summaryQs = new URLSearchParams({ date_from: filters.date_from, date_to: filters.date_to,
    source: filters.source || "bank" });
  const [result, summary] = await Promise.all([api(`/transactions/?${qs}&limit=${limit + 1}&offset=${offset}`),
    api(`/transactions/summary?${summaryQs}`)]);
  const rows = result.slice(0, limit);

  const go = (changes) => {
    const next = new URLSearchParams({ ...filters, ...changes });
    for (const [k, v] of [...next.entries()]) if (v === "" && k !== "source") next.delete(k);
    location.hash = "#/movimentacoes?" + next.toString();
  };
  const form = h("form", { class: "filters", onsubmit: (e) => {
    e.preventDefault();
    const { date_from: start, date_to: end } = form.elements;
    if (start.value > end.value) { toast("A data inicial deve ser anterior ou igual à final.", true); start.focus(); return; }
    go({ ...formValues(form), offset: 0,
    q: form.elements.q.value.trim(), source: form.elements.source.value, direction: form.elements.direction.value, reconciled: form.elements.reconciled.value }); } },
    field("De", h("input", { type: "date", name: "date_from", required: true, value: filters.date_from })),
    field("Até", h("input", { type: "date", name: "date_to", required: true, value: filters.date_to })),
    field("Origem", h("select", { name: "source" }, [["", "Todas"], ["bank", "Extrato"], ["accounting", "Contabilidade"]]
      .map(([v, l]) => h("option", { value: v, selected: v === filters.source }, l)))),
    field("Tipo", h("select", { name: "direction" }, [["", "Entradas e saídas"], ["in", "Entradas"], ["out", "Saídas"]]
      .map(([v, l]) => h("option", { value: v, selected: v === filters.direction }, l)))),
    field("Situação", h("select", { name: "reconciled" }, [["", "Todas"], ["true", "Conciliadas"], ["false", "Não conciliadas"]]
      .map(([v, l]) => h("option", { value: v, selected: v === filters.reconciled }, l)))),
    field("Busca", h("input", { name: "q", maxlength: 100, value: filters.q, placeholder: "Descrição, contraparte ou CPF/CNPJ" })),
    h("button", { class: "primary", type: "submit" }, icon("search"), "Filtrar"),
    h("a", { class: "btn", href: "#/movimentacoes" }, "Limpar filtros"));

  return h("div", {},
    pageHead("Movimentações", filters.source === "accounting"
      ? "Indicadores da contabilidade no período. Os demais filtros afetam apenas a tabela."
      : "Indicadores do extrato no período. Os demais filtros afetam apenas a tabela."),
    h("div", { class: "grid kpis" },
      kpi("arrowUp", "green", "Entradas no período", brl(summary.inflow)),
      kpi("arrowDown", "red", "Saídas no período", brl(summary.outflow)),
      kpi("swap", "blue", "Movimentações no período", num(summary.transactions)),
      kpi("alert", "amber", "Não conciliadas", num(summary.pending))),
    card(null, form, table([
      { label: "Data", render: (t) => dateBR(t.transaction_date) },
      { label: "Descrição", render: (t) => h("div", {}, h("div", {}, t.description),
        t.counterparty_name ? h("div", { class: "small muted" }, t.counterparty_name) : null) },
      { label: "Origem", render: (t) => t.source === "accounting" ? "Contabilidade" : "Extrato" },
      { label: "Situação", render: (t) => chip(t.reconciled ? "reconciled" : "not_reconciled") },
      { label: "Valor", num: true, render: (t) => h("strong", { class: Number(t.amount) < 0 ? "down" : "up" }, brl(t.amount)) },
    ], rows, "Nenhuma movimentação encontrada com esses filtros."),
      h("div", { class: "pager" }, h("span", {}, rows.length ? `Exibindo ${offset + 1}–${offset + rows.length}` : ""),
        h("div", { class: "actions" },
          h("button", { class: "small", disabled: offset === 0, onclick: () => go({ offset: Math.max(0, offset - limit) }) }, "Anterior"),
          h("button", { class: "small", disabled: result.length <= limit, onclick: () => go({ offset: offset + limit }) }, "Próxima")))));
}

// ------------------------------------------------------------------ conciliação

const MATCH_GROUPS = {
  todas: null,
  conciliadas: ["exact", "approved", "manual"],
  pendentes: ["suggested", "probable", "unmatched", "rejected"],
  divergencias: ["divergent", "duplicate"],
};

function manualDialog(runId, matches) {
  const open = matches.filter((m) => ["unmatched", "duplicate", "rejected"].includes(m.status));
  const side = (label, key) => {
    const unique = new Map(open.flatMap((m) => m[key]).map((t) => [t.id, t]));
    const total = h("output", { class: "small" }, "0 selecionados");
    const inputs = Array.from(unique.values(), (t) => {
      const check = h("input", { type: "checkbox", onchange: update });
      return { check, t };
    });
    const selected = () => inputs.filter(({check}) => check.checked).map(({t}) => t);
    function update() {
      const rows = selected();
      const cents = rows.reduce((sum, t) => sum + Math.round(Number(t.amount) * 100), 0);
      total.textContent = rows.length + " selecionados · " + brl(cents / 100);
    }
    return { ids: () => selected().map((t) => t.id), count: inputs.length,
      view: h("fieldset", { class: "match-list" }, h("legend", {}, label), total,
        inputs.map(({check, t}) => h("label", { class: "check" }, check,
          dateBR(t.transaction_date) + " · " + t.description + " · " + brl(t.amount)))) };
  };
  const bank = side("Extrato", "bank_transactions");
  const ledger = side("Contabilidade", "accounting_transactions");
  if (!bank.count || !ledger.count) {
    modal("Conciliação manual", h("p", {}, "É preciso ter itens livres nos dois arquivos. Revise as sugestões ou desfaça o vínculo anterior antes de selecionar os lançamentos."));
    return;
  }
  const note = h("textarea", { name: "note", maxlength: 1000 });
  modal("Conciliação manual", h("div", { class: "stack" },
    h("p", {}, "Selecione até 100 itens de cada lado. Confira os totais antes de confirmar."),
    h("div", { class: "grid cols-2e" }, bank.view, ledger.view),
    h("label", { class: "check" }, h("input", { type: "checkbox", name: "allow_difference",
      onchange: (e) => { note.required = e.target.checked; } }), "Aceitar diferença de valor com justificativa"),
    field("Justificativa", note)), {
    wide: true, submitLabel: "Confirmar conciliação",
    onSubmit: async (data) => {
      const a = bank.ids(), b = ledger.ids();
      if (!a.length || !b.length || a.length > 100 || b.length > 100) throw new Error("Selecione de 1 a 100 itens de cada lado.");
      await api("/reconciliations/" + runId + "/manual-match", { method: "POST",
        body: { ...data, bank_transaction_ids: a, accounting_transaction_ids: b } });
      state.notifications = null;
      toast("Conciliação manual registrada.");
      render();
    }
  });
}

async function pageReconciliation(params) {
  const runs = await api("/reconciliations/");
  const runId = params.get("id") || runs[0]?.id;
  const tab = Object.hasOwn(MATCH_GROUPS, params.get("aba")) ? params.get("aba") || "todas" : "todas";
  const results = runId ? await api(`/reconciliations/${runId}/matches`) : [];
  const matches = results.filter((m) => m.bank_transactions.length || m.accounting_transactions.length);
  const inGroup = (m, g) => !MATCH_GROUPS[g] || MATCH_GROUPS[g].includes(m.status);
  const shown = matches.filter((m) => inGroup(m, tab));
  const count = (g) => matches.filter((m) => inGroup(m, g)).length;
  const hrefFor = (key) => `#/conciliacao?${runId ? "id=" + runId + "&" : ""}aba=${key}`;

  const describe = (list) => list.length ? list.map((t) => h("div", {}, h("span", { class: "muted small" }, dateBR(t.transaction_date) + " "),
    t.description, " ", h("strong", {}, brl(t.amount)))) : h("span", { class: "muted" }, "—");
  const act = (m, action) => async () => {
    const note = action === "reject" ? prompt("Motivo (opcional)") : null;
    if (action === "reject" && note === null) return;
    if (action === "undo" && !confirm("Desfazer esta conciliação? Os lançamentos voltarão a ficar pendentes.")) return;
    try { await api(`/reconciliations/${runId}/matches/${m.id}/${action}`, { method: "POST", body: { note } }); state.notifications = null; render(); }
    catch (e) { toast(e.message, true); }
  };
  const content = h("div", {},
    pageHead("Conciliação bancária", "Compare o extrato com a contabilidade e revise as sugestões da IA.",
      canWrite() && runId ? h("button", { onclick: () => manualDialog(runId, matches) }, "Conciliar manualmente") : null,
      canWrite() ? h("button", { class: "primary", onclick: openRunDialog }, icon("play"), "Executar Conciliação") : null),
    h("div", { class: "grid kpis" },
      kpi("swap", "blue", "Itens analisados", num(matches.length), h("div", { class: "trend muted" }, "na execução selecionada")),
      kpi("check", "green", "Conciliadas", num(count("conciliadas")), h("div", { class: "trend muted" },
        matches.length ? `${Math.round((count("conciliadas") / matches.length) * 100)}% dos itens` : "—")),
      kpi("clock", "amber", "Pendentes", num(count("pendentes")), h("div", { class: "trend muted" }, "sugestões e itens sem par")),
      kpi("alert", "red", "Divergências", num(count("divergencias")), h("div", { class: "trend muted" }, "valores ou datas diferentes"))),
    card(heading(runId ? `Resultado da conciliação de ${dateTimeBR((runs.find((x) => x.id === runId) || {}).created_at)}` : "Resultado",
      runs.length > 1 ? h("select", { "aria-label": "Execução", onchange: (e) => { location.hash = `#/conciliacao?id=${e.target.value}&aba=${tab}`; } },
        runs.map((x) => h("option", { value: x.id, selected: x.id === runId }, dateTimeBR(x.created_at)))) : null),
      tabs([["todas", "Todas", matches.length], ["conciliadas", "Conciliadas", count("conciliadas")],
        ["pendentes", "Pendentes", count("pendentes")], ["divergencias", "Divergências", count("divergencias")]], tab, hrefFor),
      runId ? table([
        { label: "Situação", render: (m) => chip(m.status) },
        { label: "Extrato", render: (m) => describe(m.bank_transactions) },
        { label: "Contabilidade", render: (m) => describe(m.accounting_transactions) },
        { label: "Confiança", num: true, render: (m) => m.confidence === null || m.confidence === undefined ? "—"
          : `${Math.round(Number(m.confidence) * (Number(m.confidence) <= 1 ? 100 : 1))}%` },
        { label: "Explicação", render: (m) => h("span", { class: "small" }, m.explanation || "—") },
        { label: "", render: (m) => !canWrite() ? null : ["suggested", "probable", "divergent"].includes(m.status)
          ? h("div", { class: "actions" }, h("button", { class: "small primary", onclick: act(m, "approve") }, "Aprovar"),
            h("button", { class: "small danger", onclick: act(m, "reject") }, "Rejeitar"))
          : ["exact", "approved", "manual"].includes(m.status) ? h("button", { class: "small", onclick: act(m, "undo") }, "Desfazer") : null },
      ], shown, "Nenhum item nesta aba.") : h("div", { class: "empty" }, "Nenhuma conciliação executada ainda. Envie um extrato e a contabilidade em Documentos e clique em Executar Conciliação.")),
    card(heading("Histórico de execuções"), table([
      { label: "Data", render: (x) => dateTimeBR(x.created_at) },
      { label: "Situação", render: (x) => chip(x.status) },
      { label: "Resultados", render: (x) => h("div", { class: "actions" }, Object.entries(x.match_counts || {}).map(([k, v]) => chip(k, `${(STATUS[k] || [k])[0]}: ${v}`))) },
      { label: "", render: (x) => h("a", { href: "#/conciliacao?id=" + x.id }, "Abrir") },
    ], runs, "Nenhuma execução.")));
  if (canWrite() && params.get("executar")) setTimeout(openRunDialog);
  return content;
}

async function openRunDialog() {
  let documents;
  const company = state.companyId;
  try { documents = await api("/documents/?status=extracted"); }
  catch (e) { toast(e.message, true); return; }
  if (company !== state.companyId || route().name !== "conciliacao") return;
  const missing = ["bank", "accounting"].filter((src) => !documents.some((d) => d.source === src));
  if (missing.length) {
    modal("Arquivos necessários", h("div", { class: "stack" },
      h("p", {}, "Envie e processe os arquivos que faltam antes de executar a conciliação."),
      h("ul", {}, missing.map((src) => h("li", {}, SOURCE_LABEL[src]))),
      h("a", { class: "btn primary", href: "#/documentos?origem=" + missing[0] }, "Enviar documentos")));
    return;
  }
  const options = (src) => {
    const list = documents.filter((d) => d.source === src);
    return list.length ? list.map((d) => h("option", { value: d.id }, `${d.original_name} · ${dateBR(d.created_at)}`))
      : h("option", { value: "" }, "Nenhum arquivo processado");
  };
  modal("Executar conciliação", h("div", { class: "stack" },
    field("Extrato bancário", h("select", { name: "bank_document_id", required: true }, options("bank"))),
    field("Contabilidade / ERP", h("select", { name: "accounting_document_id", required: true }, options("accounting"))),
    field("Sinais da contabilidade", h("select", { name: "accounting_sign" },
      h("option", { value: "auto" }, "Detectar automaticamente"), h("option", { value: "same" }, "Iguais ao banco"),
      h("option", { value: "inverted" }, "Invertidos"))),
    h("label", { class: "check" }, h("input", { type: "checkbox", name: "rerun" }), "Reprocessar pendências de execuções anteriores")), {
    submitLabel: "Executar",
    onSubmit: async (data) => {
      const result = await api("/reconciliations/", { method: "POST", body: { ...data, rerun: Boolean(data.rerun) } });
      state.notifications = null;
      toast("Conciliação concluída.");
      if (location.hash === "#/conciliacao?id=" + result.id) render(); else location.hash = "#/conciliacao?id=" + result.id;
    } });
}

// ------------------------------------------------------------------ financeiro

// Converte sem ponto flutuante, preservando centavos e rejeitando formatos ambíguos.
function monetaryInput(raw) {
  const value = raw.trim();
  if (/^\d+(?:[.,]\d{1,2})?$/.test(value)) return value.replace(",", ".");
  if (/^\d{1,3}(?:\.\d{3})+,\d{1,2}$/.test(value)) return value.replaceAll(".", "").replace(",", ".");
  throw new Error("Informe um valor como 1500,00 ou 1.500,00.");
}

function entryDialog(parties, existing) {
  const count = h("input", { type: "number", name: "occurrences", min: 2, max: 60, value: 2, required: true, disabled: true });
  const repeats = field("Ocorrências", count, "Inclui o primeiro vencimento. O valor será repetido em cada lançamento.");
  repeats.hidden = true;
  const party = h("select", { name: "counterparty_id" }, h("option", { value: "" }, "Sem contraparte"),
    parties.map((p) => h("option", { value: p.id, selected: p.id === existing?.counterparty_id }, p.name)));
  if (existing?.counterparty_id && !party.value) {
    party.append(h("option", { value: existing.counterparty_id, selected: true }, existing.counterparty_name || "Contraparte atual"));
  }
  modal(existing ? "Editar lançamento" : "Novo lançamento", h("div", { class: "form-grid" },
    existing ? null : field("Tipo", h("select", { name: "kind" }, h("option", { value: "payable" }, "A pagar"), h("option", { value: "receivable" }, "A receber"))),
    field("Descrição", h("input", { name: "description", value: existing?.description, minlength: 2, maxlength: 300, required: true })),
    field("Contraparte", party),
    field("Valor (R$)", h("input", { name: "amount", value: existing?.amount, required: true, inputmode: "decimal", placeholder: "1500,00" })),
    field("Vencimento", h("input", { name: "due_date", value: existing?.due_date, type: "date", required: true })),
    existing ? null : field("Recorrência", h("select", { name: "recurrence", onchange: (e) => {
      count.disabled = repeats.hidden = e.target.value === "none";
    } }, [["none","Nenhuma"], ["weekly","Semanal"], ["monthly","Mensal"], ["yearly","Anual"]]
      .map(([value, label]) => h("option", { value }, label)))),
    repeats), {
    submitLabel: existing ? "Salvar alterações" : "Adicionar",
    onSubmit: async (data) => {
      data.amount = monetaryInput(data.amount);
      data.counterparty_id ||= null;
      const result = await api("/financial/entries" + (existing ? "/" + existing.id : ""), {
        method: existing ? "PATCH" : "POST", body: data
      });
      toast(existing ? "Lançamento atualizado." : result.length + " lançamento(s) criado(s).");
      state.notifications = null;
      render();
    }
  });
}

function partyDialog() {
  modal("Nova contraparte", h("div", { class: "stack" },
    field("Nome", h("input", { name: "name", required: true, minlength: 2, maxlength: 200 })),
    field("Tipo", h("select", { name: "kind" }, h("option", { value: "supplier" }, "Fornecedor"),
      h("option", { value: "customer" }, "Cliente"), h("option", { value: "both" }, "Cliente e fornecedor"))),
    field("CPF ou CNPJ (opcional)", h("input", { name: "document" }))), {
    onSubmit: async (body) => {
      await api("/financial/counterparties", { method: "POST", body });
      toast("Contraparte cadastrada.");
      render();
    }
  });
}

async function pageFinancial(params) {
  const status = params.get("status") || "";
  const offset = Math.max(0, parseInt(params.get("offset"), 10) || 0);
  const query = new URLSearchParams({ limit: 51, offset });
  if (status) query.set("status", status);
  const [summary, entries, parties, settlements] = await Promise.all([
    api("/financial/summary"), api("/financial/entries?" + query),
    canWrite() ? api("/financial/counterparties") : [], api("/financial/settlements")
  ]);
  const nextPage = (start) => "#/financeiro?" + new URLSearchParams({ status, offset: start });
  const decision = (path, question) => async (event) => {
    if (!confirm(question)) return;
    const button = event.currentTarget;
    button.disabled = true;
    try {
      await api("/financial/" + path, { method: "POST", body: {} });
      state.notifications = null;
      toast("Alteração registrada.");
      render();
    } catch (e) { toast(e.message, true); button.disabled = false; }
  };
  const settle = (e) => () => modal(`Baixar: ${e.description}`, h("div", { class: "form-grid" },
    field("Valor", h("input", { name: "amount", value: e.open_balance, required: true, inputmode: "decimal" })),
    field("Data", h("input", { name: "settled_at", type: "date", value: isoDay(new Date()), required: true }))), {
    submitLabel: "Registrar baixa",
    onSubmit: async (data) => { data.amount = monetaryInput(data.amount); await api(`/financial/entries/${e.id}/settle`, { method: "POST", body: data }); state.notifications = null; toast("Baixa registrada."); render(); } });
  const actions = (entry) => {
    if (!canWrite()) return null;
    const editable = ["open", "partial"].includes(entry.status);
    const related = settlements.filter((s) => s.entry_id === entry.id && ["suggested", "confirmed"].includes(s.status));
    return h("div", { class: "stack" },
      editable ? h("div", { class: "actions" },
        h("button", { class: "small", onclick: settle(entry) }, "Registrar baixa"),
        h("button", { class: "small", onclick: () => entryDialog(parties, entry) }, "Editar"),
        entry.status === "open" ? h("button", { class: "small danger", onclick: decision("entries/" + entry.id + "/cancel",
          "Cancelar o lançamento " + entry.description + " de " + brl(entry.amount) + "?") }, "Cancelar lançamento") : null) : null,
      related.map((s) => {
        const label = brl(s.amount) + " em " + dateBR(s.settled_at);
        const path = "settlements/" + s.id + "/";
        const action = (verb, title) => h("button", { class: "small", onclick: decision(path + verb,
          title + " de " + label + " para " + entry.description + "?") }, title);
        return h("div", { class: "small" },
          h("strong", {}, (s.status === "suggested" ? "Sugestão " : "Baixa ") + label),
          s.explanation ? h("p", {}, s.explanation) : null,
          h("div", { class: "actions" }, s.status === "suggested"
            ? [action("confirm", "Confirmar baixa"), action("reject", "Rejeitar sugestão")] : action("reverse", "Estornar baixa")));
      }));
  };

  return h("div", {},
    pageHead("Contas a pagar e receber", "Vencimentos, baixas e sugestões de baixa a partir do extrato.",
      canWrite() ? h("div", { class: "actions" },
      h("button", { onclick: partyDialog }, "Nova contraparte"),
      h("button", { onclick: async () => {
        try { const result = await api("/financial/settlements/suggest", { method: "POST", body: {} });
          toast(`${result.length} sugestão(ões) de baixa encontrada(s).`); render(); } catch (e) { toast(e.message, true); }
      } }, icon("sparkles"), "Sugerir baixas pelo extrato"),
      h("button", { class: "primary", onclick: () => entryDialog(parties) }, icon("plus"), "Novo lançamento")) : null),
    h("div", { class: "grid kpis" },
      kpi("arrowDown", "red", "A pagar em aberto", brl(summary.payable.open_amount)),
      kpi("alert", "amber", "A pagar vencido", brl(summary.payable.overdue_amount)),
      kpi("arrowUp", "green", "A receber em aberto", brl(summary.receivable.open_amount)),
      kpi("clock", "purple", "A receber vencido", brl(summary.receivable.overdue_amount))),
    card(null, tabs([["", "Todas"], ["pending", "Em aberto"], ["partial", "Parciais"], ["overdue", "Vencidas"], ["paid", "Pagas"], ["cancelled", "Canceladas"]], status,
      (k) => "#/financeiro" + (k ? "?status=" + k : "")),
    table([
      { label: "Vencimento", render: (e) => dateBR(e.due_date) },
      { label: "Descrição", render: (e) => h("div", {}, h("div", {}, e.description),
        e.counterparty_name ? h("div", { class: "small muted" }, e.counterparty_name) : null) },
      { label: "Tipo", render: (e) => e.kind === "payable" ? "A pagar" : "A receber" },
      { label: "Situação", render: (e) => chip(e.overdue ? "overdue" : e.status) },
      { label: "Valor", num: true, render: (e) => brl(e.amount) },
      { label: "Em aberto", num: true, render: (e) => h("strong", {}, brl(e.status === "cancelled" ? 0 : e.open_balance)) },
      { label: "Ações e baixas", render: actions },
    ], entries.slice(0, 50), "Nenhum lançamento."),
    h("div", { class: "actions" },
      offset ? h("a", { class: "btn", href: nextPage(Math.max(0, offset - 50)) }, "Anterior") : null,
      entries.length > 50 ? h("a", { class: "btn", href: nextPage(offset + 50) }, "Próxima") : null)));
}

// ------------------------------------------------------------------ fiscal

async function pageFiscal() {
  const [findings, documents] = await Promise.all([api("/fiscal/findings"), api("/fiscal/documents")]);
  const decide = (f, action) => async () => {
    const note = prompt(action === "dismiss" ? "Motivo do descarte" : "Observação (opcional)");
    if (note === null || (action === "dismiss" && !note.trim())) return;
    try { await api(`/fiscal/findings/${f.id}/${action}`, { method: "POST", body: { note } }); state.notifications = null; render(); }
    catch (e) { toast(e.message, true); }
  };
  const today = new Date();
  const bySeverity = findings.reduce((acc, f) => { acc[f.severity] = (acc[f.severity] || 0) + 1; return acc; }, {});
  const runForm = h("form", { class: "filters", onsubmit: onForm(async (data) => {
    const run = await api("/fiscal/reconciliations", { method: "POST", body: data });
    toast(`${run.summary.detected} pendência(s) encontrada(s).`); state.notifications = null; render();
  }) },
    field("De", h("input", { type: "date", name: "period_start", value: isoDay(new Date(today.getFullYear(), today.getMonth() - 1, 1)), required: true })),
    field("Até", h("input", { type: "date", name: "period_end", value: isoDay(today), required: true })),
    h("button", { class: "primary", type: "submit" }, icon("play"), "Executar conciliação fiscal"));
  return h("div", {},
    pageHead("Conciliação fiscal", "Cruza notas fiscais, extrato, financeiro e registros de CBS."),
    h("div", { class: "grid kpis" },
      kpi("receipt", "blue", "Notas fiscais", num(documents.length)),
      kpi("alert", "red", "Pendências altas", num((bySeverity.high || 0) + (bySeverity.critical || 0))),
      kpi("clock", "amber", "Pendências médias", num(bySeverity.medium)),
      kpi("check", "green", "Pendências baixas", num(bySeverity.low))),
    canWrite() ? card(heading("Executar conciliação"), runForm) : null,
    card(heading("Pendências em aberto", h("span", { class: "chip tone-red" }, num(findings.length))), table([
      { label: "Gravidade", render: (f) => chip(f.severity) },
      { label: "Pendência", render: (f) => h("div", {}, h("strong", {}, f.title), h("div", { class: "small muted" }, f.explanation)) },
      { label: "Data", render: (f) => dateBR(f.reference_date) },
      { label: "Valor", num: true, render: (f) => brl(f.amount) },
      { label: "", render: (f) => canWrite() ? h("div", { class: "actions" }, h("button", { class: "small", onclick: decide(f, "resolve") }, "Resolver"),
        h("button", { class: "small danger", onclick: decide(f, "dismiss") }, "Descartar")) : null },
    ], findings, "Nenhuma pendência fiscal em aberto.")),
    card(heading("Notas fiscais"), table([
      { label: "Emissão", render: (d) => dateBR(d.issue_date) },
      { label: "Modelo", render: (d) => String(d.model || "").toUpperCase() },
      { label: "Número", key: "number" },
      { label: "Tipo", render: (d) => chip(d.direction === "outbound" ? "succeeded" : "open", { inbound: "Entrada", outbound: "Saída" }[d.direction] || "—") },
      { label: "Emitente", render: (d) => d.issuer_name || d.issuer_document },
      { label: "Valor", num: true, render: (d) => brl(d.total_amount) },
      { label: "CBS", num: true, render: (d) => brl(d.taxes && d.taxes.cbs) },
    ], documents, "Nenhuma nota fiscal importada.")));
}

// ------------------------------------------------------------------ Receita Federal (CBS)

async function pageTax() {
  const [summary, debits, integrations] = await Promise.all([api("/tax/cbs/summary"),
    api("/tax/records?record_type=debit&status=open"), safe(api("/integrations"), [])]);
  const rf = integrations.find((i) => i.provider === "receita_federal_cbs" && i.status !== "inactive");
  const totals = summary.periods.reduce((acc, p) => {
    for (const k of ["open_debits", "credits", "payments", "estimated_balance"]) acc[k] += Number(p[k] || 0);
    return acc;
  }, { open_debits: 0, credits: 0, payments: 0, estimated_balance: 0 });
  const connected = rf && rf.status === "active";

  return h("div", {},
    pageHead("Receita Federal", "Débitos, créditos e pagamentos de CBS consultados na Receita Federal.",
      rf && canWrite() ? h("button", { class: "primary", onclick: async () => {
        try { const r = await api(`/integrations/${rf.id}/sync`, { method: "POST" });
          toast(`Consulta concluída: ${r.created} novo(s), ${r.updated} atualizado(s).`); render(); } catch (e) { toast(e.message, true); }
      } }, icon("refresh"), "Consultar agora")
        : !rf && isAdmin() ? h("button", { class: "primary", onclick: () => { location.hash = "#/configuracoes?aba=integracoes"; } }, icon("plug"), "Conectar") : null),
    h("div", { class: "status-card", style: "margin-bottom:16px" },
      h("div", { class: "ico" }, icon("landmark", 28)),
      h("div", { class: "grow" }, h("strong", {}, connected ? "Conectado à Receita Federal" : rf ? "Conexão com problema" : "Não conectado"),
        h("div", { class: "small" }, rf ? `${rf.name} · última consulta: ${dateTimeBR(rf.last_sync_at)}${rf.last_error ? " · " + rf.last_error : ""}`
          : "Cadastre a integração da Receita Federal (CBS) em Configurações › Integrações.")),
      chip(connected ? "active" : rf ? "error" : "pending", connected ? "Conectado" : rf ? "Verificar" : "Pendente")),
    integrations.some(i => i.provider === "receita_federal_cbs" && i.config?.sandbox) ? h("p", { class: "legal-draft" }, "Atenção: existem integrações da CBS em modo demonstração. Dados e guias simulados não são documentos oficiais.") : null,
    h("div", { class: "grid kpis" },
      kpi("alert", "red", "Débitos CBS em aberto", brl(totals.open_debits)),
      kpi("arrowUp", "green", "Créditos CBS", brl(totals.credits)),
      kpi("card", "blue", "Pagamentos", brl(totals.payments)),
      kpi("sparkles", "purple", "Apuração assistida", brl(totals.estimated_balance), h("div", { class: "trend muted" }, "saldo estimado"))),
    card(heading("Apuração por competência"), h("p", { class: "muted small" }, summary.disclaimer), table([
      { label: "Competência", key: "period" },
      { label: "Débitos", num: true, render: (p) => brl(p.debits) },
      { label: "Em aberto", num: true, render: (p) => brl(p.open_debits) },
      { label: "Créditos", num: true, render: (p) => brl(p.credits) },
      { label: "Pagamentos", num: true, render: (p) => brl(p.payments) },
      { label: "Adquirente", num: true, render: (p) => brl(p.acquirer_collections) },
      { label: "Saldo estimado", num: true, render: (p) => h("strong", {}, brl(p.estimated_balance)) },
    ], summary.periods, "Sem dados. Conecte a Receita Federal para consultar a CBS.")),
    card(heading("Débitos em aberto"), table([
      { label: "Competência", render: (r) => String(r.period).slice(0, 7) },
      { label: "Identificador", key: "external_id" },
      { label: "Vencimento", render: (r) => dateBR(r.due_date) },
      { label: "Valor", num: true, render: (r) => h("strong", {}, brl(r.amount)) },
      { label: "", render: (r) => canWrite() ? h("button", { class: "small", onclick: async () => {
        try {
          const result = await api("/tax/guides", { method: "POST", body: { debit_ids: [r.id] } });
          toast(`Guia ${result.guide.external_id} gerada.`);
          if (result.pdf_base64) {
            const link = h("a", { href: "data:application/pdf;base64," + result.pdf_base64, download: `guia-${result.guide.external_id}.pdf` });
            document.body.append(link); link.click(); link.remove();
          }
          render();
        } catch (e) { toast(e.message, true); }
      } }, icon("download"), "Gerar guia") : null },
    ], debits, "Nenhum débito em aberto.")));
}

// ------------------------------------------------------------------ assistente

const SUGGESTIONS = ["Qual é a taxa de conciliação deste mês?", "Quais contas vencem nos próximos 7 dias?",
  "Quais são as divergências de conciliação em aberto?", "Quanto tenho de CBS em aberto?",
  "Quais pagamentos estão sem nota fiscal?", "Qual foi o fluxo de caixa dos últimos meses?"];

async function pageAgent() {
  const capabilities = await api("/ai-agent/capabilities");
  const chat = h("div", { class: "chat", "aria-live": "polite" });
  const bubble = (role, text) => h("div", { class: "msg " + role },
    h("div", { class: "avatar " + (role === "user" ? "" : "bot") }, role === "user" ? initials(state.me.full_name) : icon("sparkles", 16)),
    h("div", { class: "bubble" }, text));
  if (state.conversationId) {
    const history = await safe(api(`/ai-agent/conversations/${state.conversationId}`), []);
    history.forEach((m) => chat.append(bubble(m.role, m.content)));
  }
  if (!chat.children.length) chat.append(bubble("assistant",
    "Olá! Sou o assistente da Concilia IA. Pergunte sobre conciliação, contas a pagar e receber, pendências fiscais ou CBS. Respondo apenas com os dados desta empresa."));
  const input = h("input", { name: "question", required: true, autocomplete: "off", placeholder: "Pergunte algo sobre a empresa…" });

  async function ask(question) {
    chat.append(bubble("user", question));
    const thinking = bubble("assistant", "Analisando…");
    chat.append(thinking); chat.scrollTop = chat.scrollHeight;
    try {
      const answer = await api("/ai-agent/ask", { method: "POST", body: { question, conversation_id: state.conversationId } });
      state.conversationId = answer.conversation_id;
      thinking.replaceWith(bubble("assistant", answer.answer));
    } catch (e) { thinking.remove(); toast(e.message, true); }
    chat.scrollTop = chat.scrollHeight;
  }

  return h("div", {},
    pageHead("Assistente IA", `Motor: ${capabilities.engine === "llm" ? "inteligência artificial" : "regras"}. As respostas usam somente os dados do sistema.`,
      h("button", { onclick: () => { state.conversationId = null; render(); } }, icon("plus"), "Nova conversa")),
    h("div", { class: "grid cols-2" },
      h("div", { class: "card chat-card" }, chat, h("form", { class: "chat-input", onsubmit: onForm(async (data) => { input.value = ""; await ask(data.question); }) },
        input, h("button", { class: "primary", type: "submit", "aria-label": "Enviar" }, icon("send"), "Enviar"))),
      h("div", { class: "stack" },
        card(heading("Sugestões"), h("div", { class: "suggestions" },
          SUGGESTIONS.map((q) => h("button", { type: "button", onclick: () => ask(q) }, icon("sparkles"), q)))),
        card(heading("O que posso consultar"), h("div", { class: "legend" },
          capabilities.tools.map((t) => h("div", {}, icon("check"), h("span", { class: "small" }, t.description))))))));
}

// ------------------------------------------------------------------ relatórios

const REPORT_INFO = {
  reconciliation: ["Conciliação bancária", "Transações conciliadas, pendentes e divergentes.", "check", "blue"],
  divergences: ["Divergências", "Itens com diferença de valor ou data para revisar.", "alert", "red"],
  payments: ["Pagamentos", "Contas pagas e a pagar no período.", "arrowDown", "amber"],
  receipts: ["Recebimentos", "Contas recebidas e a receber no período.", "arrowUp", "green"],
  fiscal_documents: ["Documentos fiscais", "Notas fiscais de entrada e saída.", "receipt", "purple"],
  tax: ["Tributário (CBS)", "Débitos, créditos e pagamentos de CBS.", "landmark", "blue"],
  monthly: ["Mensal da empresa", "Resumo do mês: caixa, conciliação e pendências.", "chart", "green"],
};

async function pageReports() {
  const [reports, d] = await Promise.all([api("/reports"), api("/dashboard")]);
  const today = new Date();
  const start = h("input", { type: "date", value: isoDay(new Date(today.getFullYear(), today.getMonth(), 1)) });
  const end = h("input", { type: "date", value: isoDay(today) });
  const query = (format) => `?period_start=${start.value}&period_end=${end.value}&format=${format}`;
  const docsTotal = Object.values(d.documents || {}).reduce((a, b) => a + b, 0);
  const flow = d.cash_flow;
  return h("div", {},
    pageHead("Relatórios", "Indicadores do período e exportação em PDF ou Excel.",
      field("De", start), field("Até", end)),
    h("div", { class: "grid kpis" },
      kpi("check", "blue", "Taxa de conciliação", d.reconciliation.reconciliation_rate === null ? "—" : d.reconciliation.reconciliation_rate.replace(".", ",") + "%"),
      kpi("file", "green", "Documentos enviados", num(docsTotal)),
      kpi("alert", "red", "Pendências fiscais", num(d.fiscal_findings.open_total)),
      kpi("landmark", "purple", "CBS em aberto", brl(d.tax.cbs_open_debits))),
    h("div", { class: "grid cols-2" },
      card(heading("Saldo mensal (extrato)", chartLegend([["Entradas", COLORS.green], ["Saídas", COLORS.red], ["Saldo", COLORS.blue]])),
        lineChart(flow.map((m) => monthLabel(m.month)), [
          { name: "Entradas", color: COLORS.green, values: flow.map((m) => m.inflow) },
          { name: "Saídas", color: COLORS.red, values: flow.map((m) => m.outflow) },
          { name: "Saldo", color: COLORS.blue, values: flow.map((m) => Math.max(0, Number(m.net))) }])),
      card(heading("Relatórios disponíveis"), reports.map((r) => {
        const [label, desc, ico, tone] = REPORT_INFO[r.key] || [r.key, "", "file", "blue"];
        return h("div", { class: "list-item" }, h("div", { class: "file-ico tone-" + tone }, icon(ico)),
          h("div", { class: "grow" }, h("div", { class: "title" }, label), h("div", { class: "small muted" }, desc)),
          h("div", { class: "actions" },
            h("button", { class: "small", onclick: () => download(`/reports/${r.key}${query("pdf")}`, `${r.key}.pdf`).catch((e) => toast(e.message, true)) }, "PDF"),
            h("button", { class: "small", onclick: () => download(`/reports/${r.key}${query("xlsx")}`, `${r.key}.xlsx`).catch((e) => toast(e.message, true)) }, "Excel")));
      }))));
}

// ------------------------------------------------------------------ empresas

async function pageCompanies() {
  const companies = await api("/companies/", { company: false });
  const memberships = state.me.memberships || [];
  const adminTenants = memberships.filter((m) => ["owner", "admin"].includes(m.role));
  const tenantName = (id) => (memberships.find((m) => m.tenant_id === id) || {}).tenant_name || "";
  const companyDialog = (existing) => modal(existing ? "Editar empresa" : "Nova empresa", h("div", { class: "form-grid" },
    existing ? null : adminTenants.length > 1 ? field("Organização", h("select", { name: "tenant_id" },
      adminTenants.map((m) => h("option", { value: m.tenant_id, selected: m.tenant_id === state.tenantId }, m.tenant_name))))
      : h("input", { type: "hidden", name: "tenant_id", value: (adminTenants.find((m) => m.tenant_id === state.tenantId) || adminTenants[0] || {}).tenant_id || "" }),
    field("Razão social", h("input", { name: "legal_name", value: existing?.legal_name, maxlength: 200, required: true, minlength: 2 })),
    field("Nome fantasia", h("input", { name: "trade_name", value: existing?.trade_name, maxlength: 200 })),
    field("CNPJ", h("input", { name: "cnpj", value: existing?.cnpj, required: true, placeholder: "00.000.000/0000-00" }))), {
    submitLabel: existing ? "Salvar alterações" : "Cadastrar",
    onSubmit: async (data) => {
      if (existing) {
        await api("/companies/" + existing.id, { method: "PATCH", company: false, body: { ...data, trade_name: data.trade_name || null } });
        await reloadMe();
        toast("Empresa atualizada.");
        render();
        return;
      }
      const company = await api("/companies/", { method: "POST", body: data, company: false });
      await reloadMe();
      state.tenantId = company.tenant_id; state.companyId = company.id; state.conversationId = null; state.notifications = null; chooseContext();
      toast("Empresa cadastrada."); render();
    } });

  const select = (c) => () => {
    state.tenantId = c.tenant_id; state.companyId = c.id; state.conversationId = null; state.notifications = null; state.plan = undefined;
    localStorage.setItem("tenant_id", c.tenant_id); localStorage.setItem("company_id", c.id);
    location.hash = "#/painel";
  };
  const active = companies.filter((c) => c.is_active).length;
  return h("div", {},
    pageHead(isOffice() ? "Carteira de clientes" : "Gestão de empresas", isOffice() ? "Selecione e gerencie as empresas atendidas pelas suas organizações." : "Empresas vinculadas às suas organizações.",
      adminTenants.length ? h("button", { class: "primary", onclick: () => companyDialog(null) }, icon("plus"), "Nova Empresa") : null),
    h("div", { class: "grid kpis" },
      kpi("building", "blue", "Empresas", num(companies.length)),
      kpi("check", "green", "Ativas", num(active)),
      kpi("x", "red", "Inativas", num(companies.length - active))),
    card(heading("Empresas"), companies.length ? companies.map((c) => h("div", { class: "company" },
      h("div", { class: "avatar" }, initials(c.trade_name || c.legal_name)),
      h("div", { class: "grow" }, h("div", { class: "title" }, c.trade_name || c.legal_name),
        h("div", { class: "small muted" }, `${c.legal_name} · CNPJ ${cnpjFmt(c.cnpj)}${memberships.length > 1 ? " · " + tenantName(c.tenant_id) : ""}`)),
      chip(c.is_active ? "active" : "inactive"),
      c.id === state.companyId ? h("span", { class: "chip tone-blue" }, "Selecionada")
        : c.is_active ? h("button", { class: "small", onclick: select(c) }, "Selecionar") : null,
      adminTenants.some((m) => m.tenant_id === c.tenant_id)
        ? h("button", { class: "small", onclick: () => companyDialog(c) }, "Editar") : null,
      c.is_active && adminTenants.some((m) => m.tenant_id === c.tenant_id) ? h("button", { class: "small danger", onclick: async () => {
        if (!confirm(`Desativar ${c.legal_name}? Os dados são mantidos.`)) return;
        try { await api(`/companies/${c.id}/deactivate`, { method: "PATCH", company: false }); await reloadMe(); render(); }
        catch (e) { toast(e.message, true); }
      } }, "Desativar") : null))
      : h("div", { class: "empty" }, "Nenhuma empresa cadastrada.")));
}

// ------------------------------------------------------------------ configurações

const BANK_TYPES = { checking: "Corrente", savings: "Poupança", payment: "Pagamento", investment: "Investimento" };
const bankLabel = (a) => a.nickname || a.bank_name || "Banco " + a.bank_code;

function bankDialog(existing, saved) {
  const company = state.companyId;
  modal(existing ? "Editar conta bancária" : "Nova conta bancária", h("div", { class: "stack" },
    existing ? h("p", { class: "muted" }, "Banco " + existing.bank_code + " · Agência " + existing.branch + " · Conta " + existing.account_number)
      : h("div", { class: "form-grid" },
        field("Código do banco", h("input", { name: "bank_code", required: true, pattern: "[0-9]{3}", maxlength: 3, inputmode: "numeric", placeholder: "001" }), "Código COMPE de 3 dígitos"),
        field("Agência", h("input", { name: "branch", required: true, placeholder: "0001" })),
        field("Número da conta", h("input", { name: "account_number", required: true, placeholder: "123456-7" }))),
    field("Nome do banco", h("input", { name: "bank_name", value: existing?.bank_name, maxlength: 100 })),
    field("Apelido", h("input", { name: "nickname", value: existing?.nickname, maxlength: 100, placeholder: "Ex. Conta principal" })),
    field("Tipo de conta", h("select", { name: "account_type" }, Object.entries(BANK_TYPES).map(([value, label]) =>
      h("option", { value, selected: value === existing?.account_type }, label))))), {
    onSubmit: async (data) => {
      if (company !== state.companyId) throw new Error("A empresa selecionada mudou.");
      const result = await api("/bank-accounts/" + (existing?.id || ""), {
        method: existing ? "PATCH" : "POST", body: { ...data, nickname: data.nickname || null, bank_name: data.bank_name || null }
      });
      toast(existing ? "Conta atualizada." : "Conta cadastrada.");
      saved(result);
    }
  });
}

async function settingsBanks() {
  if (!state.companyId) return h("a", { class: "btn", href: "#/empresas" }, "Selecionar empresa");
  if (!canWrite()) return card("Contas bancárias", "Seu perfil não permite gerenciar contas bancárias.");
  const accounts = await api("/bank-accounts/?include_inactive=true");
  return card(heading("Contas bancárias", h("button", { class: "primary", onclick: () => bankDialog(null, render) }, icon("plus"), "Nova conta")),
    h("p", { class: "muted" }, "Vincule os extratos da empresa selecionada às respectivas contas. O cadastro não conecta ao banco."),
    accounts.length ? accounts.map((a) => h("div", { class: "company" },
      h("div", { class: "grow" }, h("strong", {}, bankLabel(a)),
        h("div", { class: "small muted" }, BANK_TYPES[a.account_type] + " · Banco " + a.bank_code + " · Ag. " + a.branch + " · Conta " + a.account_number)),
      chip(a.is_active ? "active" : "inactive"),
      a.is_active ? h("div", { class: "actions" },
        h("button", { onclick: () => bankDialog(a, render) }, "Editar"),
        h("button", { class: "danger", onclick: async () => {
          if (!confirm("Desativar a conta " + a.account_number + "? Ela deixará de aparecer em novos envios.")) return;
          try {
            await api("/bank-accounts/" + a.id + "/deactivate", { method: "PATCH" });
            toast("Conta desativada.");
            render();
          } catch (e) { toast(e.message, true); }
        } }, "Desativar")) : null)) : h("p", { class: "empty" }, "Nenhuma conta cadastrada."),
    h("a", { class: "btn send-statement", href: "#/documentos" }, "Enviar extrato"));
}

const SETTINGS_TABS = [["integracoes", "Integrações"], ["contas", "Contas bancárias"], ["usuarios", "Usuários"], ["seguranca", "Segurança"], ["plano", "Plano"]];

async function pageSettings(params) {
  const tab = SETTINGS_TABS.some(([k]) => k === params.get("aba")) ? params.get("aba") : "integracoes";
  const body = tab === "integracoes" ? (state.companyId ? await settingsIntegrations() : h("div", { class: "empty" }, "Selecione uma empresa."))
    : tab === "contas" ? await settingsBanks() : tab === "usuarios" ? await settingsTeam() : tab === "seguranca" ? await settingsSecurity() : await settingsBilling();
  return h("div", {}, pageHead("Configurações", "Integrações, contas bancárias, usuários, segurança e plano."),
    tabs(SETTINGS_TABS, tab, (k) => "#/configuracoes?aba=" + k), body);
}

const PROVIDER_ICON = { open_finance: "swap", receita_federal_cbs: "landmark", nfe: "receipt", nfse_nacional: "receipt", erp_generic: "building" };

async function settingsIntegrations() {
  const [providers, integrations, accounts] = await Promise.all([
    api("/integrations/providers"), api("/integrations"), safe(api("/bank-accounts/"), [])]);
  const action = (i, path, label) => h("button", { class: "small", onclick: async () => {
    try { const r = await api(`/integrations/${i.id}/${path}`, { method: "POST" });
      toast(path === "sync" ? `Sincronizado: ${r.created} novo(s), ${r.updated} atualizado(s), ${r.skipped} ignorado(s).` : r.message || "OK"); render(); }
    catch (e) { toast(e.message, true); }
  } }, label);

  const connect = (provider) => () => modal(`Conectar: ${provider.name}`, h("div", { class: "stack" },
    field("Nome", h("input", { name: "name", required: true, value: provider.name })),
    provider.provider === "open_finance" ? field("Conta bancária", h("select", { name: "bank_account_id" }, h("option", { value: "" }, "—"),
      accounts.map((a) => h("option", { value: a.id }, `${bankLabel(a)} · ${a.account_number}`)))) : null,
    provider.credentials.map((c) => field(c.label + (c.required ? "" : " (opcional)"),
      h("input", { "data-credential": c.name, type: c.secret ? "password" : "text", required: c.required && !provider.supports_sandbox, autocomplete: "off" }))),
    provider.supports_sandbox ? h("label", { class: "check" }, h("input", { type: "checkbox", name: "sandbox" }), "Modo demonstração (dados fictícios)") : null,
    field("URL base (se exigida)", h("input", { name: "base_url", placeholder: "https://..." })),
    h("p", { class: "small muted" }, "As credenciais são armazenadas cifradas e nunca são exibidas novamente.")), {
    submitLabel: "Conectar",
    onSubmit: async (data, form) => {
      const credentials = {};
      form.querySelectorAll("[data-credential]").forEach((el) => { if (el.value) credentials[el.dataset.credential] = el.value; });
      const config = {};
      if (data.sandbox) config.sandbox = true;
      if (data.base_url) config.base_url = data.base_url;
      await api("/integrations", { method: "POST", body: { provider: provider.provider, name: data.name, credentials, config,
        bank_account_id: data.bank_account_id || null } });
      toast("Integração cadastrada."); render();
    } });

  return h("div", {},
    h("div", { class: "grid kpis" }, providers.map((p) => {
      const existing = integrations.filter((i) => i.provider === p.provider && i.status !== "inactive");
      return h("div", { class: "card" }, h("div", { class: "kpi" },
        h("div", { class: "ico tone-blue" }, icon(PROVIDER_ICON[p.provider] || "plug", 20)),
        h("div", { class: "grow" }, h("strong", {}, p.name),
          h("div", { class: "small", style: "margin:6px 0 10px" }, existing.length ? chip("active", `${existing.length} conectada(s)`) : chip("pending", "Não conectado")),
          isAdmin() ? h("button", { class: "small" + (existing.length ? "" : " primary"), onclick: connect(p) }, icon("plus"), existing.length ? "Adicionar" : "Conectar") : null)));
    })),
    card(heading("Integrações cadastradas"), table([
      { label: "Nome", render: (i) => h("div", {}, h("strong", {}, i.name), i.config?.sandbox ? h("span", { class: "chip tone-amber" }, "Simulado") : null, h("div", { class: "small muted" },
        (providers.find((p) => p.provider === i.provider) || {}).name || i.provider)) },
      { label: "Situação", render: (i) => chip(i.status) },
      { label: "Última sincronização", render: (i) => i.last_sync_at ? h("div", {}, dateTimeBR(i.last_sync_at), " ", chip(i.last_sync_status)) : "—" },
      { label: "Erro", render: (i) => h("span", { class: "small down" }, i.last_error || "") },
      { label: "", render: (i) => i.status === "inactive" || !canWrite() ? null : h("div", { class: "actions" }, action(i, "test", "Testar"), action(i, "sync", "Sincronizar"),
        isAdmin() ? h("button", { class: "small danger", onclick: async () => {
          if (!confirm("Desativar e apagar as credenciais?")) return;
          try { await api(`/integrations/${i.id}/deactivate`, { method: "POST" }); render(); } catch (error) { toast(error.message, true); }
        } }, "Desativar") : null) },
    ], integrations, "Nenhuma integração cadastrada.")));
}

async function settingsTeam() {
  const tenant = state.tenantId;
  if (!isAdmin()) return card(null, h("div", { class: "empty" }, "Somente proprietários e administradores gerenciam os usuários."));
  const [members, invitations] = await Promise.all([api(`/tenants/${tenant}/members`, { company: false }),
    api(`/tenants/${tenant}/invitations`, { company: false })]);
  const roles = ["accountant", "user", "admin", "owner"];
  const invite = () => modal("Convidar usuário", h("div", { class: "form-grid" },
    field("E-mail", h("input", { name: "email", type: "email", required: true })),
    field("Perfil", h("select", { name: "role" }, roles.map((r) => h("option", { value: r }, ROLE_LABEL[r]))))), {
    submitLabel: "Enviar convite",
    onSubmit: async (data) => {
      const invitation = await api(`/tenants/${tenant}/invitations`, { method: "POST", body: data, company: false });
      toast(invitation.accept_url ? "Convite criado. E-mail não configurado: copie o link." : "Convite enviado por e-mail.");
      if (invitation.accept_url) prompt("Link do convite", invitation.accept_url);
      render();
    } });
  return h("div", {},
    card(heading("Usuários", h("button", { class: "primary small", onclick: invite }, icon("plus"), "Convidar")), table([
      { label: "Usuário", render: (m) => h("div", { class: "user" }, h("div", { class: "avatar" }, initials(m.full_name)),
        h("div", {}, h("div", { class: "name" }, m.full_name), h("div", { class: "role" }, m.email))) },
      { label: "Perfil", render: (m) => h("select", { "aria-label": "Perfil", onchange: async (e) => {
        try { await api(`/tenants/${tenant}/members/${m.membership_id}`, { method: "PATCH", body: { role: e.target.value }, company: false }); toast("Perfil alterado."); }
        catch (error) { toast(error.message, true); render(); }
      } }, roles.map((r) => h("option", { value: r, selected: r === m.role }, ROLE_LABEL[r]))) },
      { label: "Situação", render: () => chip("active", "Ativo") },
      { label: "", render: (m) => h("button", { class: "small danger", onclick: async () => {
        if (!confirm(`Remover ${m.full_name}?`)) return;
        try { await api(`/tenants/${tenant}/members/${m.membership_id}`, { method: "DELETE", company: false }); render(); }
        catch (e) { toast(e.message, true); }
      } }, "Remover") },
    ], members)),
    card(heading("Convites pendentes"), table([
      { label: "E-mail", key: "email" }, { label: "Perfil", render: (i) => ROLE_LABEL[i.role] || i.role },
      { label: "Expira em", render: (i) => dateBR(i.expires_at) },
      { label: "", render: (i) => h("button", { class: "small", onclick: async () => {
        try { await api(`/tenants/${tenant}/invitations/${i.id}/revoke`, { method: "POST", company: false }); render(); } catch(error) { toast(error.message, true); }
      } }, "Revogar") },
    ], invitations, "Nenhum convite pendente.")));
}

async function settingsSecurity() {
  const sessions = await api("/auth/sessions", { company: false });
  return h("div", { class: "grid cols-2e" },
    card(heading("Alterar senha"), h("form", { class: "stack", onsubmit: onForm(async (data, form) => {
      setTokens(await api("/auth/change-password", { method: "POST", body: data, company: false }));
      form.reset(); toast("Senha alterada. As outras sessões foram encerradas."); render();
    }) },
      field("Senha atual", h("input", { name: "current_password", type: "password", required: true, autocomplete: "current-password" })),
      field("Nova senha (mín. 8)", h("input", { name: "new_password", type: "password", minlength: 8, required: true, autocomplete: "new-password" })),
      h("button", { class: "primary", type: "submit" }, icon("lock"), "Alterar senha"))),
    card(heading("Sessões ativas", h("button", { class: "small danger", onclick: async () => {
      if (!confirm("Encerrar todas as sessões, inclusive esta?")) return;
      try { await api("/auth/logout-all", { method: "POST", company: false }); logoutLocal(); location.hash = "#/login"; } catch(error) { toast(error.message, true); }
    } }, "Encerrar todas")), sessions.length ? sessions.map((x) => h("div", { class: "list-item" },
      h("div", { class: "file-ico tone-blue" }, icon("lock")),
      h("div", { class: "grow" }, h("div", { class: "title" }, x.user_agent || "Navegador desconhecido"),
        h("div", { class: "small muted" }, `${x.ip_address || "IP desconhecido"} · desde ${dateTimeBR(x.created_at)} · expira ${dateTimeBR(x.expires_at)}`)),
      h("button", { class: "small", onclick: async () => {
        try { await api(`/auth/sessions/${x.id}`, { method: "DELETE", company: false }); render(); } catch (e) { toast(e.message, true); }
      } }, "Encerrar"))) : h("div", { class: "empty" }, "Nenhuma sessão.")));
}

async function settingsBilling() {
  const tenant = state.tenantId;
  const [plans, current] = await Promise.all([api("/billing/plans", { company: false }),
    safe(api(`/billing/tenants/${tenant}/subscription`, { company: false }), null)]);
  const isOwner = (currentMembership() || {}).role === "owner";
  const sub = current && current.subscription;
  const stripeEnabled = current && current.stripe_enabled;
  const managedByStripe = sub && sub.provider === "stripe";
  const prepaid = sub && sub.provider === "stripe_pix";
  const prepaidActive = prepaid && !current.blocked;
  const selectingSubscription = stripeEnabled && (!managedByStripe || sub.status === "cancelled");
  const usage = current ? Object.values(current.usage) : [];
  const choosePlan = (plan, method) => async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const result = await api(`/billing/tenants/${tenant}/subscription/change-plan`,
        { method: "POST", body: { plan_code: plan.code, payment_method: method }, company: false });
      if (result.redirect_url) { location.assign(result.redirect_url); return; }
      toast("Plano alterado.");
      state.plan = undefined;
      render();
    } catch (e) { toast(e.message, true); }
    finally { button.disabled = false; }
  };
  return h("div", {},
    route().params.get("pagamento") === "confirmando"
      ? h("div", { class: "actions" }, h("p", { class: "muted" }, "O plano é atualizado após a confirmação da Stripe."),
        h("button", { onclick: () => { state.plan = undefined; render(); } }, "Atualizar situação")) : null,
    current ? h("div", { class: "grid cols-2e" },
      card(heading(`Plano atual: ${current.plan ? current.plan.name : "—"}`, sub ? chip(sub.status) : null),
        sub && sub.trial_ends_at ? h("p", { class: "muted" }, `Período de teste até ${dateBR(sub.trial_ends_at)}.`) : null,
        prepaidActive ? h("p", { class: "muted" }, `Pago via Pix até ${dateBR(sub.current_period_end)}. Após esse período, escolha um plano para pagar o próximo mês.`) : null,
        sub && sub.cancel_at_period_end ? h("p", { class: "muted" }, "Cancelamento agendado para o fim do período.") : null,
        current.blocked ? h("div", { class: "alert-row" }, icon("alert"), "Assinatura bloqueada: novas operações estão suspensas.") : null,
        isOwner && sub && sub.status !== "cancelled" && (!stripeEnabled || managedByStripe)
          ? h("button", { onclick: async () => {
          if (!confirm(sub.cancel_at_period_end ? "Manter a assinatura e retomar as renovações?" : "Cancelar a assinatura ao fim do período atual?")) return;
          try {
            await api(`/billing/tenants/${tenant}/subscription/${sub.cancel_at_period_end ? "resume" : "cancel"}`, { method: "POST", company: false });
            state.plan = undefined; render();
          } catch (e) { toast(e.message, true); }
        } }, sub.cancel_at_period_end ? "Manter assinatura" : "Cancelar ao fim do período") : null,
        isOwner && stripeEnabled && managedByStripe ? h("button", { onclick: async () => {
          try {
            const result = await api(`/billing/tenants/${tenant}/subscription/payment-method`,
              { method: "POST", company: false });
            location.assign(result.redirect_url);
          } catch (e) { toast(e.message, true); }
        } }, "Atualizar cartão") : null),
      card(heading("Uso do plano"), usage.map((u) => {
        const pct = u.limit ? Math.min(100, Math.round((u.used / u.limit) * 100)) : 0;
        const bar = h("div", { class: "bar-fill" }); bar.style.width = pct + "%";
        if (pct >= 90) bar.classList.add("danger");
        return h("div", { class: "usage" }, h("div", { class: "usage-head" }, h("span", {}, u.label),
          h("span", { class: "muted" }, `${num(u.used)} / ${u.limit ?? "ilimitado"}`)), h("div", { class: "bar" }, bar));
      })))
      : card(null, h("div", { class: "empty" }, "Somente proprietários e administradores veem a assinatura.")),
    h("h2", { style: "margin-top:24px" }, "Planos"),
    stripeEnabled ? h("p", { class: "muted" }, current.pix_enabled
      ? "Cartão elegível com renovação automática ou Pix para pagar um mês por vez."
      : "Cartão elegível com renovação automática.") : null,
    h("div", { class: "grid kpis" }, plans.map((p) => {
      const isCurrent = current && current.plan && current.plan.code === p.code;
      return h("div", { class: "card plan" + (isCurrent ? " current" : "") },
        h("div", { class: "card-head" }, h("h2", {}, p.name), isCurrent ? h("span", { class: "chip tone-blue" }, "Atual") : null),
        h("div", { class: "kpi" }, h("div", { class: "value" }, p.price_cents ? brl(p.price_cents / 100) : "Sob consulta"),
          p.price_cents ? h("span", { class: "muted" }, "/mês") : null),
        h("div", { class: "legend", style: "margin:14px 0" }, Object.entries(p.limits).map(([k, v]) =>
          h("div", {}, icon("check"), h("span", { class: "small" }, LIMIT_LABEL[k] || k), h("b", {}, v ?? "ilimitado")))),
        isOwner && current && !prepaidActive && (stripeEnabled ? p.price_cents > 0 : current.plan)
          && (!isCurrent || selectingSubscription)
          ? h("div", { class: "actions" },
            h("button", { class: "primary", onclick: choosePlan(p, "card") },
              selectingSubscription ? "Assinar com cartão" : "Mudar para este plano"),
            current.pix_enabled && selectingSubscription
              ? h("button", { onclick: choosePlan(p, "pix") }, "Pagar 1 mês com Pix") : null)
          : null);
    })));
}

const LIMIT_LABEL = { companies: "Empresas", users: "Usuários", documents_per_month: "Documentos por mês",
  ai_requests_per_month: "Consultas de IA por mês", integrations: "Integrações" };
