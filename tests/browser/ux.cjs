/* Execute somente no servidor local descartável descrito em docs/auditoria-ux.md. */
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const base = "http://127.0.0.1:8011/app/#/";
async function audit() {
  const browser = await chromium.launch(process.env.BROWSER_EXECUTABLE ? { executablePath: process.env.BROWSER_EXECUTABLE, args: ["--no-sandbox", "--disable-dev-shm-usage"] } : { channel: process.env.BROWSER_CHANNEL || "chrome" });
  const page = await browser.newPage({ viewport: { width: 1366, height: 900 } });
  page.setDefaultTimeout(6000);
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  page.on("response", r => {
    if (r.status() >= 400 && !r.url().endsWith("/favicon.ico")) errors.push(r.status() + " " + new URL(r.url()).pathname);
  });
  const button = name => page.getByRole("button", { name, exact: true });
  const fill = async values => {
    for (const [key, value] of Object.entries(values)) await page.locator('[name="' + key + '"]').fill(value);
  };
  const visit = async path => {
    const previous = await page.locator(".content").elementHandle();
    if (page.url() !== base + path) {
      await page.goto(base + path);
      await page.waitForFunction(el => !el.isConnected, previous);
    }
    await page.locator(".content h1").waitFor();
    assert.equal(await page.locator(".content [role=alert]").count(), 0, path);
  };
  const submit = async () => {
    await page.locator("dialog[open] button[type=submit]").click();
    await page.locator("dialog[open]").waitFor({state:"hidden"});
  };
  try {
    await page.goto(base + "cadastro");
    await page.getByLabel("Tipo", {exact:true}).selectOption("direct_company");
    assert.equal(await page.getByLabel("CNPJ").getAttribute("required"), "");
    await page.getByLabel("Tipo", {exact:true}).selectOption("accounting_office");
    await fill({full_name:"Teste Interface", email:randomUUID()+"@example.com", password:"Teste9!"+randomUUID(), tenant_name:"Escritório Exemplo"});
    await page.getByRole("checkbox", {name:/Li e aceito os Termos/}).check();
    await button("Criar conta e iniciar teste grátis").click();
    await page.getByText("Cadastre uma empresa", {exact:true}).click();
    await button("Nova Empresa").click();
    await fill({legal_name:"Aurora Teste Ltda", trade_name:"Aurora", cnpj:"98765042000118"});
    await submit();
    await button("Editar").click();
    await fill({trade_name:"Aurora Teste"});
    await submit();
    await page.locator(".company .title").filter({hasText:"Aurora Teste"}).waitFor();
    await visit("conciliacao");
    await button("Executar Conciliação").click();
    await page.getByText("Enviar documentos",{exact:true}).click();
    await button("Nova conta").click();
    await fill({bank_code:"001", branch:"0001", account_number:"12345-6", nickname:"Principal"});
    await submit();
    assert.ok(await page.getByLabel("Conta bancária",{exact:true}).inputValue());
    const csv = "data,descricao,valor\n2026-12-01,Venda,3200.00\n2026-12-03,Aluguel,-1200.00\n";
    async function upload(name, extra) {
      await page.locator("input[type=file]").setInputFiles({name, mimeType:"text/csv", buffer:Buffer.from(csv+extra)});
      await button("Confirmar envio").click();
      await page.getByRole("dialog").getByRole("button", {name:"Confirmar processamento"}).click();
      await page.locator(".list-item").filter({hasText:name}).filter({hasText:"Processado"}).waitFor();
    }
    const draft = {name:"rascunho.csv", mimeType:"text/csv", buffer:Buffer.from(csv+"2026-12-11,Teste,9.00\n")};
    await page.locator("input[type=file]").setInputFiles(draft);
    await page.locator(".upload-queue").getByText("Retirar").click();
    assert.equal(await button("Confirmar envio").count(), 0);
    await page.locator("input[type=file]").setInputFiles(draft);
    await button("Confirmar envio").click();
    await button("Cancelar").click();
    await page.locator(".list-item").filter({hasText:"rascunho.csv"}).getByText("Retirar").click();
    await button("Cancelar").click();
    await page.locator(".list-item").filter({hasText:"rascunho.csv"}).getByText("Retirar").click();
    await button("Confirmar retirada").click();
    await page.locator(".list-item").filter({hasText:"rascunho.csv"}).waitFor({state:"hidden"});
    await page.getByLabel("Conta bancária",{exact:true}).selectOption({index:1});
    await upload("extrato.csv", "2026-12-10,Tarifa,-18.00\n");
    await page.getByLabel("Origem",{exact:true}).selectOption("accounting");
    assert.equal(await button("Nova conta").isVisible(), false);
    await upload("razao.csv", "");
    await visit("conciliacao");
    await button("Executar Conciliação").click();
    await submit();
    await page.waitForURL(/conciliacao\?id=/);
    page.once("dialog", d => d.accept());
    await page.locator("tr").filter({hasText:"Venda"}).getByText("Desfazer").click();
    await page.locator(".content .chip").filter({hasText:"Rejeitada"}).first().waitFor();
    await button("Conciliar manualmente").click();
    for (const side of ["Extrato", "Contabilidade"]) {
      await page.getByRole("group", { name:side }).getByRole("checkbox", {name:/Venda/}).check();
    }
    await submit();
    await page.locator(".content .chip").filter({hasText:"Manual"}).first().waitFor();
    assert.equal(await page.locator(".content .kpis .value").first().innerText(), "3");
    await visit("configuracoes?aba=contas");
    await button("Editar").click();
    await fill({nickname:"Conta revisada"});
    await submit();
    await page.getByText("Conta revisada").waitFor();
    await button("Editar").click();
    await page.keyboard.press("Escape");
    await page.locator("dialog").waitFor({state:"hidden"});
    await visit("movimentacoes");
    await fill({q:"Venda", date_from:"2026-12-01", date_to:"2026-12-31"});
    await button("Filtrar").click();
    await page.waitForURL(/q=Venda/);
    await page.locator("tbody tr").filter({hasText:"Venda"}).waitFor();
    await page.getByText("Limpar filtros",{exact:true}).click();
    await page.waitForURL(base+"movimentacoes");
    await visit("financeiro");
    await button("Nova contraparte").click();
    await fill({name:"Fornecedor de teste"});
    await submit();
    await button("Novo lançamento").click();
    await fill({description:"Aluguel teste", amount:"1.500,25", due_date:"2026-12-10"});
    await page.getByLabel("Contraparte",{exact:true}).selectOption({label:"Fornecedor de teste"});
    assert.equal(await page.locator("[name=occurrences]").isVisible(), false);
    await page.getByLabel("Recorrência").selectOption("monthly");
    await fill({occurrences:"2"});
    await submit();
    const rows = page.locator("tbody tr").filter({hasText:"Fornecedor de teste"});
    await rows.nth(1).waitFor();
    assert.equal(await rows.count(), 2);
    assert.match(await rows.first().innerText(), /1[.]500,25/);
    await rows.first().getByText("Editar").click();
    await fill({description:"Aluguel revisado"});
    await submit();
    const revised = page.locator("tr").filter({hasText:"Aluguel revisado"});
    await revised.getByText("Registrar baixa").click();
    await fill({amount:"15,25"});
    await submit();
    page.once("dialog", d => d.accept());
    await revised.getByText("Estornar baixa").click();
    page.once("dialog", d => d.accept());
    await revised.getByText("Cancelar lançamento").click();
    await revised.getByText("Cancelada").waitFor();
    assert.match(await page.locator(".kpis .value").first().innerText(), /1[.]500,25/);
    assert.match(await revised.locator("td").nth(5).innerText(), /0,00/);
    await page.reload();
    await page.locator(".content h1").waitFor();
    for (const width of [1366, 360]) {
      await page.setViewportSize({width, height:800});
      for (const path of ["painel","documentos","movimentacoes","conciliacao","financeiro","fiscal","tributos","assistente","relatorios","empresas",
        ...["integracoes","contas","usuarios","seguranca","plano"].map(tab=>"configuracoes?aba="+tab)]) {
        await visit(path);
        if (process.env.UX_SCREENSHOTS && ["documentos","financeiro","conciliacao","configuracoes?aba=contas"].includes(path)) {
          await page.screenshot({path: process.env.UX_SCREENSHOTS + "/" + width + "-" + path.split("?")[0] + ".png"});
        }
        const overflow = await page.locator("html").evaluate(el => el.scrollWidth - el.clientWidth);
        if (overflow > 1) errors.push(path+" "+width+" overflow "+overflow);
      }
    }
    await button("Menu").click();
    await button("Fechar menu").click();
    assert.equal(await page.locator(".sidebar").isVisible(),false);
    await visit("configuracoes?aba=contas");
    page.once("dialog", d => d.accept());
    await button("Desativar").click();
    await button("Desativar").waitFor({state:"hidden"});
    assert.deepEqual(errors, []);
    console.log("Fluxo de cadastro, conciliação e 30 verificações de layout concluídos.");
  } catch(e) {
    console.error(errors, page.url(), await page.locator(".toast").allTextContents());
    throw e;
  } finally { await browser.close(); }
}
audit().catch(e => {console.error(e); process.exitCode=1;});
