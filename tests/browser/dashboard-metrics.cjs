/* Teste de regressão do dashboard com API e banco locais descartáveis.
 * Execute como os outros testes de navegador, com a aplicação na porta 8011. */
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const BASE = "http://127.0.0.1:8011";
const opts = process.env.BROWSER_EXECUTABLE ?
  { executablePath: process.env.BROWSER_EXECUTABLE, args:["--no-sandbox", "--disable-dev-shm-usage"] } :
  { channel: process.env.BROWSER_CHANNEL || "chrome" };

async function test() {
  const browser = await chromium.launch(opts);
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  const call = async (method, path, options = {}) => {
    const response = await page.request[method](BASE + path, options);
    assert.ok(response.ok(), method + " " + path + ": " + await response.text());
    return response.json();
  };
  const snapshot = async (name) => {
    if (process.env.UX_SCREENSHOTS)
      await page.screenshot({ path: process.env.UX_SCREENSHOTS + "/" + name + ".png", animations: "disabled" });
  };
  const freshDate = date => date.toISOString().slice(0, 10);
  try {
    const credentials = {email: randomUUID() + "@example.com", password: "Teste!" + randomUUID()};
    const terms = await call("get", "/legal/terms");
    const registered = await call("post", "/auth/register", {data:{
      accept_terms:true, terms_version:terms.version,
      ...credentials, full_name: "Cliente Demo", tenant_name: "Aurora Demo",
      tenant_type: "direct_company", company_legal_name: "Aurora Comércio — demonstração",
      company_cnpj: "98765042000118"
    }});
    const session = await call("post", "/auth/login", {data: credentials});
    const headers = {Authorization: "Bearer " + session.access_token, "X-Company-Id": registered.company.id};
    const rec = async () => (await call("get", "/dashboard", {headers})).reconciliation;
    const period = await call("get", "/dashboard", {headers});
    assert.deepEqual(period.reconciliation, {
      bank_transactions:0,reconciled:0,pending:0,divergent_transactions:0,reconciliation_rate:null,pending_review:0,divergent:0
    });
    const first = new Date(period.period_start + "T00:00:00Z");
    const prev = freshDate(new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth()-1, 10)));
    const bankDay = period.period_start;
    const nearDay = freshDate(new Date(first.getTime() + 86400000));
    const bank = [
      [bankDay, "PIX VENDA ACME", "14800.00"],
      [bankDay, "ALUGUEL ESCRITORIO", "-1250.00"],
      [bankDay, "VENDA CARTAO CREDITO", "5200.00"],
      [bankDay, "PAGAMENTO FORNECEDOR ALFA", "-2450.00"],
      [prev, "VENDA CARTAO HISTORICO", "6300.00"],
    ];
    const accounting = [
      [bankDay, "PIX VENDA ACME", "14800.00"],
      [bankDay, "ALUGUEL ESCRITORIO", "-1250.00"],
      [bankDay, "VENDA CARTAO CREDITO", "5151.35"],
      [nearDay, "PAGAMENTO FORNECEDOR ALFA", "-2450.00"],
      [prev, "VENDA CARTAO HISTORICO", "6250.00"],
    ];
    for (let offset=1; offset<=5; offset++) {
      const day = freshDate(new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth()-offset, 15)));
      const rows = [[day, "RECEBIMENTOS PIX", String(12500+offset*840)], [day, "PAGAMENTO DE FORNECEDORES", String(-8200-offset*420)]];
      bank.push(...rows); accounting.push(...rows);
    }
    const upload = async (rows, source) => {
      const buffer = Buffer.from("data,descricao,valor\n" + rows.map(r=>r.join(",")).join("\n") + "\n");
      const doc = await call("post", "/documents/upload", {headers, multipart: {
        source, file:{name:source+".csv", mimeType:"text/csv", buffer}
      }});
      await call("post", "/documents/" + doc.id + "/process", {headers});
      return doc.id;
    };
    const bank_document_id = await upload(bank, "bank");
    const accounting_document_id = await upload(accounting, "accounting");
    const run = await call("post", "/reconciliations/", {headers, data:{bank_document_id, accounting_document_id}});
    const matches = await call("get", "/reconciliations/" + run.id + "/matches", {headers});
    assert.equal(matches.filter(m=>m.status==="divergent").length, 2);
    assert.equal(matches.filter(m=>m.status==="probable").length, 1);
    const before = {
      bank_transactions:4,reconciled:2,pending:2,divergent_transactions:1,reconciliation_rate:"50.00",pending_review:3,divergent:2
    };
    assert.deepEqual(await rec(), before);
    await page.goto(BASE + "/app/#/login");
    await page.locator("[name=email]").fill(credentials.email);
    await page.locator("[name=password]").fill(credentials.password);
    await page.getByRole("button",{name:"Entrar",exact:true}).click();
    const checkUI = async (expected) => {
      const actual = await rec();
      assert.deepEqual(actual, expected);
      const rate = expected.reconciliation_rate.replace(".", ",") + "%";
      await page.locator(".donut-value").filter({hasText:rate}).waitFor();
      assert.equal(await page.locator(".donut-value").textContent(), rate);
      const legend = (await page.locator(".donut .legend b").allTextContents()).map(Number);
      assert.deepEqual(legend, [expected.reconciled, expected.pending-expected.divergent_transactions, expected.divergent_transactions]);
      assert.equal(legend.reduce((a,b)=>a+b,0), expected.bank_transactions);
      const pending = page.locator(".kpis .kpi").filter({hasText:"Pendências do mês"});
      assert.equal(await pending.locator(".value").innerText(), String(expected.pending));
      assert.equal(await page.getByText(/divergência\(s\) bancária\(s\) aguardando revisão \(todos os períodos\)/).count(),1);
      for (const width of [320,375,768,1440]) {
        await page.setViewportSize({width,height:900});
        assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth-document.documentElement.clientWidth)<=1);
      }
    };
    await checkUI(before);
    await snapshot("dashboard-metrics");
    await page.setViewportSize({width:375,height:900});
    await snapshot("dashboard-metrics-mobile");
    const approve = async (m) => call("post","/reconciliations/"+run.id+"/matches/"+m.id+"/approve",{headers});
    await approve(matches.find(m=>m.status==="divergent" && m.bank_transactions[0].transaction_date===bankDay));
    await approve(matches.find(m=>m.status==="probable"));
    await page.setViewportSize({width:1440,height:900});
    await page.reload();
    await checkUI({...before,reconciled:4,pending:0,divergent_transactions:0,reconciliation_rate:"100.00",pending_review:1,divergent:1});
    await snapshot("dashboard-metrics-confirmed");
    assert.deepEqual(errors,[]);
    console.log("✓ Dashboard real: 50% com divergência atual; 100% após aprovações, divergência histórica fora do gráfico; 4 larguras sem overflow.");
  } finally { await browser.close(); }
}

test().catch(error=>{console.error(error);process.exitCode=1});
