/* Interface web do sistema de conciliação. Sem dependências externas.
 * Todo conteúdo vindo da API é inserido como texto (textContent), nunca como HTML. */
"use strict";

const state = {
  access: null,
  refresh: sessionStorage.getItem("refresh_token"),
  me: null,
  tenantId: localStorage.getItem("tenant_id"),
  companyId: localStorage.getItem("company_id"),
  conversationId: null,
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

const brl = (v) => v === null || v === undefined || v === "" ? "—"
  : Number(v).toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
const dateBR = (v) => v ? new Date(String(v).length === 10 ? v + "T12:00:00" : v).toLocaleDateString("pt-BR") : "—";
const statusClass = (s) => ({ exact: "ok", approved: "ok", manual: "ok", paid: "ok", resolved: "ok", active: "ok",
  succeeded: "ok", extracted: "ok", probable: "warn", suggested: "warn", partial: "warn", review_required: "warn",
  medium: "warn", trialing: "warn", divergent: "bad", duplicate: "bad", error: "bad", high: "bad", failed: "bad",
  open: "", past_due: "bad", cancelled: "bad" }[s] ?? "");
const badge = (s, text) => h("span", { class: "badge " + statusClass(s) }, text || s);

function toast(message, error = false) {
  const el = h("div", { class: "toast" + (error ? " error" : "") }, message);
  document.body.append(el);
  setTimeout(() => el.remove(), 4500);
}

function table(columns, rows, empty = "Nenhum registro.") {
  if (!rows.length) return h("p", { class: "muted" }, empty);
  return h("table", {},
    h("thead", {}, h("tr", {}, columns.map((c) => h("th", { class: c.num ? "num" : "" }, c.label)))),
    h("tbody", {}, rows.map((row) => h("tr", {}, columns.map((c) =>
      h("td", { class: c.num ? "num" : "" }, c.render ? c.render(row) : row[c.key] ?? "—"))))));
}

function field(label, input) { return h("div", { class: "field" }, h("label", {}, label), input); }

function formValues(form) {
  const data = {};
  for (const el of form.querySelectorAll("input[name], select[name], textarea[name]")) {
    if (el.type === "checkbox") data[el.name] = el.checked;
    else if (el.type !== "file" && el.value !== "") data[el.name] = el.value;
  }
  return data;
}

// ------------------------------------------------------------------ API

async function api(path, { method = "GET", body, form, company = true, raw = false, retry = true } = {}) {
  const headers = {};
  if (state.access) headers.Authorization = "Bearer " + state.access;
  if (company && state.companyId) headers["X-Company-Id"] = state.companyId;
  let payload;
  if (form) payload = form;
  else if (body !== undefined) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }

  const response = await fetch(path, { method, headers, body: payload });
  if (response.status === 401 && retry && state.refresh && !path.startsWith("/auth/refresh")) {
    if (await refreshSession()) return api(path, { method, body, form, company, raw, retry: false });
  }
  if (raw && response.ok) return response;
  if (response.status === 204) return null;
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : data.detail;
    const error = new Error(detail || `Erro ${response.status}`);
    error.status = response.status;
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

async function refreshSession() {
  try {
    setTokens(await api("/auth/refresh", { method: "POST", body: { refresh_token: state.refresh }, company: false, retry: false }));
    return true;
  } catch {
    logoutLocal();
    return false;
  }
}

function logoutLocal() {
  state.access = null; state.refresh = null; state.me = null;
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

// ------------------------------------------------------------------ rotas

const PAGES = {
  painel: ["Painel", pageDashboard],
  documentos: ["Documentos", pageDocuments],
  conciliacao: ["Conciliação bancária", pageReconciliation],
  financeiro: ["Contas a pagar e receber", pageFinancial],
  fiscal: ["Conciliação fiscal", pageFiscal],
  tributos: ["Tributos (CBS)", pageTax],
  integracoes: ["Integrações", pageIntegrations],
  assistente: ["Assistente IA", pageAgent],
  relatorios: ["Relatórios", pageReports],
  equipe: ["Equipe", pageTeam],
  assinatura: ["Assinatura", pageBilling],
};
const PUBLIC = { login: pageLogin, cadastro: pageRegister, "esqueci-senha": pageForgot,
  "redefinir-senha": pageReset, convite: pageInvitation };

function route() {
  const [name, query] = location.hash.replace(/^#\/?/, "").split("?");
  return { name: name || "painel", params: new URLSearchParams(query || "") };
}

async function render() {
  const root = document.getElementById("root");
  const { name, params } = route();

  if (PUBLIC[name]) { root.replaceChildren(PUBLIC[name](params)); return; }
  if (!state.access && state.refresh) await refreshSession();
  if (!state.access) { location.hash = "#/login"; return; }

  if (!state.me) {
    try { state.me = await api("/auth/me", { company: false }); }
    catch { logoutLocal(); location.hash = "#/login"; return; }
    chooseContext();
  }

  const page = PAGES[name] || PAGES.painel;
  const main = h("div", { class: "main" }, topbar(), h("h1", {}, page[0]));
  root.replaceChildren(h("div", { class: "layout" }, sidebar(name), main));
  const body = h("div", {}, h("p", { class: "muted" }, "Carregando…"));
  main.append(body);
  if (!state.companyId && !["equipe", "assinatura"].includes(name)) {
    body.replaceChildren(h("p", {}, "Nenhuma empresa disponível. Cadastre uma empresa para começar."));
    return;
  }
  try { body.replaceChildren(await page[1](params)); }
  catch (error) { body.replaceChildren(h("p", { class: "muted" }, error.message)); }
}

function chooseContext() {
  const memberships = state.me.memberships || [];
  let membership = memberships.find((m) => m.tenant_id === state.tenantId) || memberships[0];
  state.tenantId = membership ? membership.tenant_id : null;
  const companies = membership ? membership.companies : [];
  if (!companies.some((c) => c.id === state.companyId)) state.companyId = companies[0] ? companies[0].id : null;
  localStorage.setItem("tenant_id", state.tenantId || "");
  localStorage.setItem("company_id", state.companyId || "");
}

function currentMembership() {
  return (state.me.memberships || []).find((m) => m.tenant_id === state.tenantId);
}

function sidebar(active) {
  return h("nav", { class: "sidebar" }, h("div", { class: "brand" }, "Conciliação IA"),
    Object.entries(PAGES).map(([key, [label]]) =>
      h("a", { href: "#/" + key, class: key === active ? "active" : "" }, label)));
}

function topbar() {
  const memberships = state.me.memberships || [];
  const tenantSelect = h("select", { onchange: (e) => { state.tenantId = e.target.value; state.companyId = null; chooseContext(); render(); } },
    memberships.map((m) => h("option", { value: m.tenant_id, selected: m.tenant_id === state.tenantId }, `${m.tenant_name} (${m.role})`)));
  const membership = currentMembership();
  const companySelect = h("select", { onchange: (e) => { state.companyId = e.target.value; localStorage.setItem("company_id", state.companyId); render(); } },
    (membership ? membership.companies : []).map((c) => h("option", { value: c.id, selected: c.id === state.companyId }, c.legal_name)));
  return h("div", { class: "topbar" }, tenantSelect, companySelect,
    h("span", { class: "muted" }, state.me.full_name),
    h("button", { onclick: async () => {
      try { await api("/auth/logout", { method: "POST", body: { refresh_token: state.refresh }, company: false }); } catch {}
      logoutLocal(); location.hash = "#/login";
    } }, "Sair"));
}

window.addEventListener("hashchange", render);
window.addEventListener("DOMContentLoaded", render);

// ------------------------------------------------------------------ autenticação

function authCard(title, form, links) {
  return h("div", { class: "auth card" }, h("h1", {}, title), form, h("p", { class: "small" }, links));
}

function submitter(handler) {
  return async (event) => {
    event.preventDefault();
    const button = event.target.querySelector("button[type=submit]");
    if (button) button.disabled = true;
    try { await handler(formValues(event.target), event.target); }
    catch (error) { toast(error.message, true); }
    finally { if (button) button.disabled = false; }
  };
}

function pageLogin() {
  return authCard("Entrar", h("form", { onsubmit: submitter(async (data) => {
    setTokens(await api("/auth/login", { method: "POST", body: data, company: false }));
    state.me = null; location.hash = "#/painel"; render();
  }) },
    field("E-mail", h("input", { name: "email", type: "email", required: true, autocomplete: "username" })),
    field("Senha", h("input", { name: "password", type: "password", required: true, autocomplete: "current-password" })),
    h("button", { class: "primary", type: "submit" }, "Entrar")),
    [h("a", { href: "#/cadastro" }, "Criar conta"), " · ", h("a", { href: "#/esqueci-senha" }, "Esqueci a senha")]);
}

function pageRegister() {
  const companyFields = h("div", { hidden: true },
    field("Razão social", h("input", { name: "company_legal_name" })),
    field("CNPJ", h("input", { name: "company_cnpj" })));
  return authCard("Criar conta", h("form", { onsubmit: submitter(async (data) => {
    await api("/auth/register", { method: "POST", body: data, company: false });
    setTokens(await api("/auth/login", { method: "POST", body: { email: data.email, password: data.password }, company: false }));
    state.me = null; location.hash = "#/painel"; render();
  }) },
    field("Nome", h("input", { name: "full_name", required: true })),
    field("E-mail", h("input", { name: "email", type: "email", required: true })),
    field("Senha (mín. 8)", h("input", { name: "password", type: "password", minlength: 8, required: true })),
    field("Organização", h("input", { name: "tenant_name", required: true })),
    field("Tipo", h("select", { name: "tenant_type", onchange: (e) => { companyFields.hidden = e.target.value !== "direct_company"; } },
      h("option", { value: "accounting_office" }, "Escritório de contabilidade"),
      h("option", { value: "direct_company" }, "Empresa"))),
    companyFields,
    h("button", { class: "primary", type: "submit" }, "Criar conta e iniciar teste grátis")),
    [h("a", { href: "#/login" }, "Já tenho conta")]);
}

function pageForgot() {
  return authCard("Recuperar senha", h("form", { onsubmit: submitter(async (data) => {
    const result = await api("/auth/password-reset/request", { method: "POST", body: data, company: false });
    toast(result.message);
  }) }, field("E-mail", h("input", { name: "email", type: "email", required: true })),
    h("button", { class: "primary", type: "submit" }, "Enviar instruções")), [h("a", { href: "#/login" }, "Voltar")]);
}

function pageReset(params) {
  return authCard("Nova senha", h("form", { onsubmit: submitter(async (data) => {
    await api("/auth/password-reset/confirm", { method: "POST", body: { token: params.get("token"), new_password: data.new_password }, company: false });
    toast("Senha redefinida. Entre novamente."); location.hash = "#/login";
  }) }, field("Nova senha", h("input", { name: "new_password", type: "password", minlength: 8, required: true })),
    h("button", { class: "primary", type: "submit" }, "Salvar")), [h("a", { href: "#/login" }, "Voltar")]);
}

function pageInvitation(params) {
  return authCard("Aceitar convite", h("form", { onsubmit: submitter(async (data) => {
    setTokens(await api("/auth/invitations/accept", { method: "POST", body: { token: params.get("token"), ...data }, company: false }));
    state.me = null; location.hash = "#/painel"; render();
  }) },
    h("p", { class: "muted small" }, "Se você já tem conta com este e-mail, entre primeiro e abra o link novamente."),
    field("Seu nome", h("input", { name: "full_name" })),
    field("Crie uma senha", h("input", { name: "password", type: "password", minlength: 8 })),
    h("button", { class: "primary", type: "submit" }, "Entrar na organização")), [h("a", { href: "#/login" }, "Entrar")]);
}

// ------------------------------------------------------------------ painel

function stat(label, value) {
  return h("div", { class: "card stat" }, h("div", { class: "label" }, label), h("div", { class: "value" }, value));
}

async function pageDashboard() {
  const d = await api("/dashboard");
  const max = Math.max(1, ...d.cash_flow.flatMap((m) => [Number(m.inflow), Number(m.outflow)]));
  return h("div", {},
    h("div", { class: "grid" },
      stat("Conciliação", d.reconciliation.reconciliation_rate === null ? "—" : d.reconciliation.reconciliation_rate.replace(".", ",") + "%"),
      stat("Transações pendentes", d.reconciliation.pending),
      stat("Itens para revisão", d.reconciliation.pending_review),
      stat("Pendências fiscais", d.fiscal_findings.open_total),
      stat("A pagar vencido", brl(d.financial.payable.overdue_amount)),
      stat("A receber vencido", brl(d.financial.receivable.overdue_amount)),
      stat("CBS em aberto", brl(d.tax.cbs_open_debits))),
    h("div", { class: "card" }, h("h2", {}, "Fluxo de caixa (extrato)"),
      h("div", { class: "bars" }, d.cash_flow.map((m) => h("div", { class: "col", title: `Entradas ${brl(m.inflow)} · Saídas ${brl(m.outflow)}` },
        h("div", { class: "pair" },
          h("div", { class: "in", style: `height:${Math.round(Number(m.inflow) / max * 100)}%` }),
          h("div", { class: "out", style: `height:${Math.round(Number(m.outflow) / max * 100)}%` })),
        h("span", { class: "small muted" }, m.month)))),
      h("p", { class: "small muted" }, "Verde: entradas · Vermelho: saídas")),
    d.financial.alerts.length ? h("div", { class: "card" }, h("h2", {}, "Alertas"), h("ul", {}, d.financial.alerts.map((a) => h("li", {}, a)))) : null);
}

// ------------------------------------------------------------------ documentos

async function pageDocuments() {
  const [documents, accounts] = await Promise.all([api("/documents/"), api("/bank-accounts/")]);
  const container = h("div", {});
  const upload = h("form", { class: "card row", onsubmit: submitter(async (data, form) => {
    const body = new FormData(form);
    const created = await api("/documents/upload", { method: "POST", form: body });
    const processed = await api(`/documents/${created.id}/process`, { method: "POST" }).catch((e) => ({ error: e.message }));
    toast(processed.error ? `Enviado, mas o processamento falhou: ${processed.error}` : "Documento enviado e processado.", Boolean(processed.error));
    render();
  }) },
    field("Arquivo (CSV, OFX, XLSX, XLS, PDF, XML, JPG, PNG)", h("input", { name: "file", type: "file", required: true })),
    field("Origem", h("select", { name: "source" }, h("option", { value: "bank" }, "Extrato bancário"),
      h("option", { value: "accounting" }, "Contabilidade / ERP"), h("option", { value: "fiscal" }, "Documento fiscal"))),
    field("Conta bancária", h("select", { name: "bank_account_id" }, h("option", { value: "" }, "—"),
      accounts.map((a) => h("option", { value: a.id }, `${a.bank_name} ${a.account_number}`)))),
    h("button", { class: "primary", type: "submit" }, "Enviar"));

  container.append(upload, table([
    { label: "Arquivo", key: "original_name" },
    { label: "Origem", key: "source" },
    { label: "Tipo", key: "document_type" },
    { label: "Situação", render: (d) => badge(d.status) },
    { label: "Enviado em", render: (d) => dateBR(d.created_at) },
    { label: "", render: (d) => h("span", {},
      ["received", "error"].includes(d.status) ? h("button", { onclick: async () => {
        try { await api(`/documents/${d.id}/process`, { method: "POST" }); toast("Processado."); render(); } catch (e) { toast(e.message, true); }
      } }, "Processar") : null,
      d.status === "review_required" ? h("button", { onclick: () => reviewExtraction(d, container) }, "Conferir") : null,
      h("button", { onclick: () => download(`/documents/${d.id}/download`, d.original_name) }, "Baixar")) },
  ], documents));
  return container;
}

async function reviewExtraction(doc, container) {
  const extraction = await api(`/documents/${doc.id}/extraction`);
  const text = h("textarea", { rows: 14, style: "width:100%;font-family:monospace" }, JSON.stringify({
    transactions: extraction.transactions || [], fiscal_documents: extraction.fiscal_documents || [] }, null, 2));
  container.prepend(h("div", { class: "card" }, h("h2", {}, `Conferência: ${doc.original_name}`),
    h("p", { class: "muted small" }, (extraction.issues || []).join(" ") || "Revise os dados extraídos antes de confirmar."),
    text, h("div", { class: "row" },
      h("button", { class: "primary", onclick: async () => {
        try { await api(`/documents/${doc.id}/confirm`, { method: "POST", body: JSON.parse(text.value) }); toast("Dados confirmados."); render(); }
        catch (e) { toast(e.message, true); }
      } }, "Confirmar"),
      h("button", { onclick: async () => { await api(`/documents/${doc.id}/discard-extraction`, { method: "POST" }); render(); } }, "Descartar"))));
}

// ------------------------------------------------------------------ conciliação

async function pageReconciliation(params) {
  const id = params.get("id");
  if (id) return reconciliationDetail(id);
  const [runs, documents] = await Promise.all([api("/reconciliations/"), api("/documents/?status=extracted")]);
  const options = (source) => documents.filter((d) => d.source === source).map((d) => h("option", { value: d.id }, d.original_name));
  return h("div", {},
    h("form", { class: "card row", onsubmit: submitter(async (data) => {
      const result = await api("/reconciliations/", { method: "POST", body: { ...data, rerun: Boolean(data.rerun) } });
      location.hash = "#/conciliacao?id=" + result.id;
    }) },
      field("Extrato", h("select", { name: "bank_document_id", required: true }, options("bank"))),
      field("Contabilidade", h("select", { name: "accounting_document_id", required: true }, options("accounting"))),
      field("Sinais da contabilidade", h("select", { name: "accounting_sign" },
        h("option", { value: "auto" }, "Detectar"), h("option", { value: "same" }, "Iguais ao banco"), h("option", { value: "inverted" }, "Invertidos"))),
      h("label", {}, h("input", { type: "checkbox", name: "rerun" }), " Reprocessar pendências"),
      h("button", { class: "primary", type: "submit" }, "Conciliar")),
    table([
      { label: "Data", render: (r) => dateBR(r.created_at) },
      { label: "Situação", render: (r) => badge(r.status) },
      { label: "Resultados", render: (r) => Object.entries(r.match_counts).map(([k, v]) => `${k}: ${v}`).join(" · ") },
      { label: "", render: (r) => h("a", { href: "#/conciliacao?id=" + r.id }, "Abrir") },
    ], runs));
}

async function reconciliationDetail(id) {
  const matches = await api(`/reconciliations/${id}/matches`);
  const describe = (list) => list.map((t) => `${dateBR(t.transaction_date)} ${t.description} ${brl(t.amount)}`).join("\n") || "—";
  const act = (m, action) => async () => {
    const note = action === "reject" ? prompt("Motivo (opcional)") : null;
    try { await api(`/reconciliations/${id}/matches/${m.id}/${action}`, { method: "POST", body: { note } }); render(); }
    catch (e) { toast(e.message, true); }
  };
  return h("div", {}, h("p", {}, h("a", { href: "#/conciliacao" }, "← Voltar")),
    table([
      { label: "Situação", render: (m) => badge(m.status) },
      { label: "Confiança", render: (m) => m.confidence ?? "—" },
      { label: "Extrato", render: (m) => h("span", { style: "white-space:pre-line" }, describe(m.bank_transactions)) },
      { label: "Contabilidade", render: (m) => h("span", { style: "white-space:pre-line" }, describe(m.accounting_transactions)) },
      { label: "Explicação", key: "explanation" },
      { label: "", render: (m) => ["suggested", "probable", "divergent"].includes(m.status)
        ? h("span", {}, h("button", { onclick: act(m, "approve") }, "Aprovar"), h("button", { class: "danger", onclick: act(m, "reject") }, "Rejeitar"))
        : ["exact", "approved", "manual"].includes(m.status) ? h("button", { onclick: act(m, "undo") }, "Desfazer") : null },
    ], matches));
}

// ------------------------------------------------------------------ financeiro

async function pageFinancial(params) {
  const status = params.get("status") || "";
  const [summary, entries] = await Promise.all([api("/financial/summary"), api("/financial/entries" + (status ? "?status=" + status : ""))]);
  const settle = (e) => async () => {
    const amount = prompt("Valor da baixa", e.open_balance);
    if (!amount) return;
    try { await api(`/financial/entries/${e.id}/settle`, { method: "POST", body: { amount, settled_at: new Date().toISOString().slice(0, 10) } }); render(); }
    catch (error) { toast(error.message, true); }
  };
  return h("div", {},
    h("div", { class: "grid" },
      stat("A pagar em aberto", brl(summary.payable.open_balance)), stat("A pagar vencido", brl(summary.payable.overdue_amount)),
      stat("A receber em aberto", brl(summary.receivable.open_balance)), stat("A receber vencido", brl(summary.receivable.overdue_amount))),
    h("form", { class: "card row", onsubmit: submitter(async (data) => {
      await api("/financial/entries", { method: "POST", body: data }); toast("Lançamento criado."); render();
    }) },
      field("Tipo", h("select", { name: "kind" }, h("option", { value: "payable" }, "A pagar"), h("option", { value: "receivable" }, "A receber"))),
      field("Descrição", h("input", { name: "description", required: true })),
      field("Valor", h("input", { name: "amount", required: true, inputmode: "decimal", placeholder: "1500.00" })),
      field("Vencimento", h("input", { name: "due_date", type: "date", required: true })),
      field("Recorrência", h("select", { name: "recurrence" }, h("option", { value: "none" }, "Nenhuma"), h("option", { value: "monthly" }, "Mensal"))),
      h("button", { class: "primary", type: "submit" }, "Adicionar"),
      h("button", { type: "button", onclick: async () => {
        const result = await api("/financial/settlements/suggest", { method: "POST", body: {} });
        toast(`${result.length} sugestão(ões) de baixa encontrada(s).`); render();
      } }, "Sugerir baixas pelo extrato")),
    h("div", { class: "row" }, ["", "open", "overdue", "paid"].map((s) =>
      h("a", { href: "#/financeiro" + (s ? "?status=" + s : "") }, { "": "Todas", open: "Em aberto", overdue: "Vencidas", paid: "Pagas" }[s]))),
    table([
      { label: "Vencimento", render: (e) => dateBR(e.due_date) },
      { label: "Descrição", key: "description" },
      { label: "Tipo", render: (e) => e.kind === "payable" ? "A pagar" : "A receber" },
      { label: "Situação", render: (e) => badge(e.overdue ? "high" : e.status, e.overdue ? "vencida" : e.status) },
      { label: "Valor", num: true, render: (e) => brl(e.amount) },
      { label: "Em aberto", num: true, render: (e) => brl(e.open_balance) },
      { label: "", render: (e) => ["open", "partial"].includes(e.status) ? h("button", { onclick: settle(e) }, "Baixar") : null },
    ], entries));
}

// ------------------------------------------------------------------ fiscal

async function pageFiscal() {
  const [findings, documents] = await Promise.all([api("/fiscal/findings"), api("/fiscal/documents")]);
  const decide = (f, action) => async () => {
    const note = prompt(action === "dismiss" ? "Motivo do descarte" : "Observação (opcional)");
    if (action === "dismiss" && !note) return;
    try { await api(`/fiscal/findings/${f.id}/${action}`, { method: "POST", body: { note } }); render(); }
    catch (e) { toast(e.message, true); }
  };
  const today = new Date();
  const first = new Date(today.getFullYear(), today.getMonth() - 1, 1).toISOString().slice(0, 10);
  return h("div", {},
    h("form", { class: "card row", onsubmit: submitter(async (data) => {
      const run = await api("/fiscal/reconciliations", { method: "POST", body: data });
      toast(`${run.summary.detected} pendência(s) encontrada(s).`); render();
    }) },
      field("De", h("input", { type: "date", name: "period_start", value: first, required: true })),
      field("Até", h("input", { type: "date", name: "period_end", value: today.toISOString().slice(0, 10), required: true })),
      h("button", { class: "primary", type: "submit" }, "Executar conciliação fiscal")),
    h("h2", {}, "Pendências em aberto"),
    table([
      { label: "Gravidade", render: (f) => badge(f.severity) },
      { label: "Pendência", render: (f) => h("div", {}, h("strong", {}, f.title), h("div", { class: "small muted" }, f.explanation)) },
      { label: "Valor", num: true, render: (f) => brl(f.amount) },
      { label: "", render: (f) => h("span", {}, h("button", { onclick: decide(f, "resolve") }, "Resolver"),
        h("button", { class: "danger", onclick: decide(f, "dismiss") }, "Descartar")) },
    ], findings, "Nenhuma pendência fiscal em aberto."),
    h("h2", {}, "Notas fiscais"),
    table([
      { label: "Emissão", render: (d) => dateBR(d.issue_date) },
      { label: "Modelo", render: (d) => d.model.toUpperCase() },
      { label: "Número", key: "number" },
      { label: "Tipo", render: (d) => ({ inbound: "Entrada", outbound: "Saída" }[d.direction] || "—") },
      { label: "Emitente", render: (d) => d.issuer_name || d.issuer_document },
      { label: "Valor", num: true, render: (d) => brl(d.total_amount) },
      { label: "CBS", num: true, render: (d) => brl(d.taxes && d.taxes.cbs) },
    ], documents));
}

// ------------------------------------------------------------------ tributos

async function pageTax() {
  const [summary, debits] = await Promise.all([api("/tax/cbs/summary"), api("/tax/records?record_type=debit&status=open")]);
  return h("div", {},
    h("p", { class: "muted small" }, summary.disclaimer),
    table([
      { label: "Competência", key: "period" },
      { label: "Débitos", num: true, render: (p) => brl(p.debits) },
      { label: "Em aberto", num: true, render: (p) => brl(p.open_debits) },
      { label: "Créditos", num: true, render: (p) => brl(p.credits) },
      { label: "Pagamentos", num: true, render: (p) => brl(p.payments) },
      { label: "Adquirente", num: true, render: (p) => brl(p.acquirer_collections) },
      { label: "Saldo estimado", num: true, render: (p) => brl(p.estimated_balance) },
    ], summary.periods, "Sem dados. Configure a integração com a Receita Federal em Integrações."),
    h("h2", {}, "Débitos em aberto"),
    table([
      { label: "Competência", render: (r) => String(r.period).slice(0, 7) },
      { label: "Identificador", key: "external_id" },
      { label: "Vencimento", render: (r) => dateBR(r.due_date) },
      { label: "Valor", num: true, render: (r) => brl(r.amount) },
      { label: "", render: (r) => h("button", { onclick: async () => {
        try {
          const result = await api("/tax/guides", { method: "POST", body: { debit_ids: [r.id] } });
          toast(`Guia ${result.guide.external_id} gerada.`);
          if (result.pdf_base64) {
            const link = h("a", { href: "data:application/pdf;base64," + result.pdf_base64, download: `guia-${result.guide.external_id}.pdf` });
            document.body.append(link); link.click(); link.remove();
          }
          render();
        } catch (e) { toast(e.message, true); }
      } }, "Gerar guia") },
    ], debits));
}

// ------------------------------------------------------------------ integrações

async function pageIntegrations() {
  const [providers, integrations, accounts] = await Promise.all([
    api("/integrations/providers"), api("/integrations"), api("/bank-accounts/")]);
  const credentialBox = h("div", { class: "row" });
  const providerSelect = h("select", { name: "provider", onchange: () => fillCredentials() },
    providers.map((p) => h("option", { value: p.provider }, p.name)));
  function fillCredentials() {
    const provider = providers.find((p) => p.provider === providerSelect.value);
    credentialBox.replaceChildren(...provider.credentials.map((c) =>
      field(c.label + (c.required ? "" : " (opcional)"), h("input", { "data-credential": c.name, type: c.secret ? "password" : "text" }))),
      provider.supports_sandbox ? h("label", {}, h("input", { type: "checkbox", name: "sandbox" }), " Modo demonstração (dados fictícios)") : "",
      field("URL base (se exigida)", h("input", { name: "base_url", placeholder: "https://..." })));
  }
  fillCredentials();
  const action = (i, path, label) => h("button", { onclick: async () => {
    try { const r = await api(`/integrations/${i.id}/${path}`, { method: "POST" });
      toast(path === "sync" ? `Sincronizado: ${r.created} novo(s), ${r.updated} atualizado(s), ${r.skipped} ignorado(s).` : r.message || "OK"); render(); }
    catch (e) { toast(e.message, true); }
  } }, label);
  return h("div", {},
    h("form", { class: "card", onsubmit: submitter(async (data, form) => {
      const credentials = {};
      form.querySelectorAll("[data-credential]").forEach((el) => { if (el.value) credentials[el.dataset.credential] = el.value; });
      const config = {};
      if (data.sandbox) config.sandbox = true;
      if (data.base_url) config.base_url = data.base_url;
      await api("/integrations", { method: "POST", body: { provider: data.provider, name: data.name, credentials, config,
        bank_account_id: data.bank_account_id || null } });
      toast("Integração cadastrada. Credenciais armazenadas cifradas."); render();
    }) },
      h("div", { class: "row" }, field("Provedor", providerSelect), field("Nome", h("input", { name: "name", required: true })),
        field("Conta bancária (Open Finance)", h("select", { name: "bank_account_id" }, h("option", { value: "" }, "—"),
          accounts.map((a) => h("option", { value: a.id }, `${a.bank_name} ${a.account_number}`))))),
      credentialBox, h("button", { class: "primary", type: "submit" }, "Cadastrar")),
    table([
      { label: "Nome", key: "name" },
      { label: "Provedor", key: "provider" },
      { label: "Situação", render: (i) => badge(i.status) },
      { label: "Última sincronização", render: (i) => i.last_sync_at ? `${dateBR(i.last_sync_at)} (${i.last_sync_status})` : "—" },
      { label: "Erro", render: (i) => i.last_error || "" },
      { label: "", render: (i) => i.status === "inactive" ? null : h("span", {}, action(i, "test", "Testar"), action(i, "sync", "Sincronizar"),
        h("button", { class: "danger", onclick: async () => { if (confirm("Desativar e apagar as credenciais?")) { await api(`/integrations/${i.id}/deactivate`, { method: "POST" }); render(); } } }, "Desativar")) },
    ], integrations));
}

// ------------------------------------------------------------------ assistente

async function pageAgent() {
  const capabilities = await api("/ai-agent/capabilities");
  const chat = h("div", { class: "chat" });
  if (state.conversationId) {
    const history = await api(`/ai-agent/conversations/${state.conversationId}`).catch(() => []);
    history.forEach((m) => chat.append(h("div", { class: "msg " + m.role }, m.content)));
  }
  const input = h("input", { name: "question", required: true, style: "flex:1", placeholder: "Ex.: Quais contas vencem nos próximos 7 dias?" });
  return h("div", { class: "card" },
    h("p", { class: "muted small" }, `Motor: ${capabilities.engine === "llm" ? "IA" : "regras"}. As respostas usam somente os dados do sistema.`),
    chat,
    h("form", { class: "row", onsubmit: submitter(async (data) => {
      chat.append(h("div", { class: "msg user" }, data.question));
      input.value = "";
      const answer = await api("/ai-agent/ask", { method: "POST", body: { question: data.question, conversation_id: state.conversationId } });
      state.conversationId = answer.conversation_id;
      chat.append(h("div", { class: "msg assistant" }, answer.answer));
      chat.scrollTop = chat.scrollHeight;
    }) }, input, h("button", { class: "primary", type: "submit" }, "Perguntar"),
      h("button", { type: "button", onclick: () => { state.conversationId = null; render(); } }, "Nova conversa")),
    h("p", { class: "small muted" }, capabilities.help));
}

// ------------------------------------------------------------------ relatórios

async function pageReports() {
  const reports = await api("/reports");
  const labels = { reconciliation: "Conciliação bancária", divergences: "Divergências", payments: "Pagamentos",
    receipts: "Recebimentos", fiscal_documents: "Documentos fiscais", tax: "Tributário (CBS)", monthly: "Mensal da empresa" };
  const today = new Date();
  const start = h("input", { type: "date", value: new Date(today.getFullYear(), today.getMonth(), 1).toISOString().slice(0, 10) });
  const end = h("input", { type: "date", value: today.toISOString().slice(0, 10) });
  const query = (format) => `?period_start=${start.value}&period_end=${end.value}&format=${format}`;
  return h("div", {},
    h("div", { class: "card row" }, field("De", start), field("Até", end)),
    table([
      { label: "Relatório", render: (r) => labels[r.key] || r.key },
      { label: "", render: (r) => h("span", {},
        h("button", { onclick: () => download(`/reports/${r.key}${query("pdf")}`, `${r.key}.pdf`).catch((e) => toast(e.message, true)) }, "PDF"),
        h("button", { onclick: () => download(`/reports/${r.key}${query("xlsx")}`, `${r.key}.xlsx`).catch((e) => toast(e.message, true)) }, "Excel")) },
    ], reports));
}

// ------------------------------------------------------------------ equipe

async function pageTeam() {
  const tenant = state.tenantId;
  const membership = currentMembership();
  if (!membership || !["owner", "admin"].includes(membership.role)) return h("p", { class: "muted" }, "Somente owner e admin gerenciam a equipe.");
  const [members, invitations] = await Promise.all([api(`/tenants/${tenant}/members`, { company: false }),
    api(`/tenants/${tenant}/invitations`, { company: false })]);
  const roles = ["accountant", "user", "admin", "owner"];
  return h("div", {},
    h("form", { class: "card row", onsubmit: submitter(async (data) => {
      const invitation = await api(`/tenants/${tenant}/invitations`, { method: "POST", body: data, company: false });
      toast(invitation.accept_url ? "Convite criado. E-mail não configurado: copie o link na lista." : "Convite enviado por e-mail.");
      if (invitation.accept_url) prompt("Link do convite", invitation.accept_url);
      render();
    }) },
      field("E-mail", h("input", { name: "email", type: "email", required: true })),
      field("Perfil", h("select", { name: "role" }, roles.map((r) => h("option", { value: r }, r)))),
      h("button", { class: "primary", type: "submit" }, "Convidar")),
    h("h2", {}, "Membros"),
    table([
      { label: "Nome", key: "full_name" }, { label: "E-mail", key: "email" },
      { label: "Perfil", render: (m) => h("select", { onchange: async (e) => {
        try { await api(`/tenants/${tenant}/members/${m.membership_id}`, { method: "PATCH", body: { role: e.target.value }, company: false }); toast("Perfil alterado."); }
        catch (error) { toast(error.message, true); render(); }
      } }, roles.map((r) => h("option", { value: r, selected: r === m.role }, r))) },
      { label: "", render: (m) => h("button", { class: "danger", onclick: async () => {
        if (!confirm(`Remover ${m.full_name}?`)) return;
        try { await api(`/tenants/${tenant}/members/${m.membership_id}`, { method: "DELETE", company: false }); render(); }
        catch (e) { toast(e.message, true); }
      } }, "Remover") },
    ], members),
    h("h2", {}, "Convites pendentes"),
    table([
      { label: "E-mail", key: "email" }, { label: "Perfil", key: "role" },
      { label: "Expira em", render: (i) => dateBR(i.expires_at) },
      { label: "", render: (i) => h("button", { onclick: async () => { await api(`/tenants/${tenant}/invitations/${i.id}/revoke`, { method: "POST", company: false }); render(); } }, "Revogar") },
    ], invitations));
}

// ------------------------------------------------------------------ assinatura

async function pageBilling() {
  const tenant = state.tenantId;
  const [plans, current] = await Promise.all([api("/billing/plans", { company: false }),
    api(`/billing/tenants/${tenant}/subscription`, { company: false }).catch(() => null)]);
  const isOwner = (currentMembership() || {}).role === "owner";
  const sub = current && current.subscription;
  return h("div", {},
    current ? h("div", { class: "card" },
      h("h2", {}, `Plano atual: ${current.plan ? current.plan.name : "—"}`),
      sub ? h("p", {}, badge(sub.status), sub.trial_ends_at ? ` Teste até ${dateBR(sub.trial_ends_at)}.` : "",
        sub.cancel_at_period_end ? " Cancelamento agendado para o fim do período." : "") : null,
      current.blocked ? h("p", { class: "badge bad" }, "Assinatura bloqueada: novas operações estão suspensas.") : null,
      table([{ label: "Recurso", render: (r) => r[1].label }, { label: "Uso", num: true, render: (r) => r[1].used },
        { label: "Limite", num: true, render: (r) => r[1].limit ?? "ilimitado" }], Object.entries(current.usage)),
      isOwner && sub ? h("div", { class: "row" }, h("button", { onclick: async () => {
        await api(`/billing/tenants/${tenant}/subscription/${sub.cancel_at_period_end ? "resume" : "cancel"}`, { method: "POST", company: false }); render();
      } }, sub.cancel_at_period_end ? "Manter assinatura" : "Cancelar ao fim do período")) : null)
      : h("p", { class: "muted" }, "Somente owner e admin veem a assinatura."),
    h("h2", {}, "Planos"),
    h("div", { class: "grid" }, plans.map((p) => h("div", { class: "card" },
      h("strong", {}, p.name), h("div", { class: "stat" }, h("div", { class: "value" }, p.price_cents ? brl(p.price_cents / 100) + "/mês" : "Sob consulta")),
      h("ul", { class: "small" }, Object.entries(p.limits).map(([k, v]) => h("li", {}, `${k}: ${v ?? "ilimitado"}`))),
      isOwner && current && current.plan && current.plan.code !== p.code ? h("button", { onclick: async () => {
        try { await api(`/billing/tenants/${tenant}/subscription/change-plan`, { method: "POST", body: { plan_code: p.code }, company: false }); toast("Plano alterado."); render(); }
        catch (e) { toast(e.message, true); }
      } }, "Mudar para este plano") : null))));
}
