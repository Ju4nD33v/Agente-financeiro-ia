/* Teste de integração visual; somente em ambiente local descartável (porta 8011). */
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const { randomBytes } = require("node:crypto");
const BASE = "http://127.0.0.1:8011";
const opts = process.env.BROWSER_EXECUTABLE ?
  { executablePath: process.env.BROWSER_EXECUTABLE, args:["--no-sandbox","--disable-dev-shm-usage"] } :
  { channel: process.env.BROWSER_CHANNEL || "chrome" };
const cnpj = () => {
  const base = Array.from(randomBytes(8), n => n % 10).join("")+"0001";
  const digit = (s, weights) => { const r= [...s].reduce((sum,c,i)=>sum+Number(c)*weights[i],0)%11; return r<2?0:11-r; };
  const first=base+digit(base,[5,4,3,2,9,8,7,6,5,4,3,2]);
  return first+digit(first,[6,5,4,3,2,9,8,7,6,5,4,3,2]);
};
async function audit() {
  const browser=await chromium.launch(opts);
  const errors=[];
  const screenshot = async(page,name) => {if(process.env.UX_SCREENSHOTS) await page.screenshot({path:process.env.UX_SCREENSHOTS+"/"+name+".png",animations:"disabled"})};
  const assertNoOverflow=async(page,label)=>{
    const n=await page.evaluate(()=>document.documentElement.scrollWidth-document.documentElement.clientWidth);
    assert.ok(n<=1,label+": overflow "+n);
  };
  try {
    for(const role of ["direct_company","accounting_office"]){
      const page=await browser.newPage({viewport:{width:1440,height:900}});
      page.setDefaultTimeout(10000);
      page.on("pageerror",err=>errors.push(err.message));
      page.on("console",msg=>{if(msg.type()==="error"&&/Content Security Policy|Refused to/.test(msg.text()))errors.push(msg.text())});
      await page.goto(BASE+"/app/#/login");
      await page.getByRole("heading",{name:"Entrar",exact:true}).waitFor();
      assert.equal(await page.locator("body").evaluate(e=>getComputedStyle(e).backgroundColor),"rgb(9, 11, 16)");
      await page.locator(".auth-brand .brand img").waitFor();
      await assertNoOverflow(page,"login");
      if(role==="direct_company")await screenshot(page,"unified-login");
      await page.getByRole("link",{name:"Criar conta",exact:true}).click();
      await page.getByRole("heading",{name:"Criar conta",exact:true}).waitFor();
      for(const width of [320,375,768,1440]){
        await page.setViewportSize({width,height:900});
        await assertNoOverflow(page,"cadastro "+width);
      }
      const suffix=randomBytes(6).toString("hex");
      for(const [key,value] of Object.entries({full_name:"Pessoa Teste",email:"visual-"+suffix+"@example.com",password:"Teste!"+suffix+"Aa9",tenant_name:role==="direct_company"?"Empresa Exemplo":"Contabilidade Exemplo"}))
        await page.locator('[name="'+key+'"]').fill(value);
      await page.locator("[name=tenant_type]").selectOption(role);
      assert.equal(await page.locator(".profile-choice strong").innerText(),role==="direct_company"?"Empresa":"Escritório de contabilidade");
      if(role==="direct_company"){
        await page.locator("[name=company_legal_name]").fill("Empresa Fictícia");
        await page.locator("[name=company_cnpj]").fill(cnpj());
      }
      const terms = page.getByRole("checkbox", {name:/Li e aceito os Termos/});
      await terms.waitFor();
      assert.equal(await terms.isChecked(), false);
      await page.getByRole("button", {name:"Ler Termos de Uso e Aviso de Privacidade"}).click();
      await page.getByRole("dialog", {name:"Termos de Uso e Aviso de Privacidade"}).waitFor();
      assert.match(await page.locator(".legal-body").innerText(), /Registro eletrônico de aceite/);
      await page.keyboard.press("Escape");
      await page.locator(".legal-modal").waitFor({state:"hidden"});
      await terms.check();
      await screenshot(page,"unified-cadastro-"+role);
      await page.getByRole("button",{name:"Criar conta e iniciar teste grátis"}).click();
      if(role==="accounting_office"){
        await page.getByRole("link",{name:"Cadastre uma empresa"}).click();
        await page.getByRole("button",{name:"Nova Empresa"}).click();
        for(const [key,value] of Object.entries({legal_name:"Cliente Fictício",trade_name:"Cliente Teste",cnpj:cnpj()}))
          await page.locator('dialog [name="'+key+'"]').fill(value);
        await page.locator("dialog button[type=submit]").click();
        await page.locator(".company .title").filter({hasText:"Cliente Teste"}).waitFor();
        await page.locator('.sidebar .nav a[href="#/painel"]').click();
      }
      await page.locator(".dashboard-intro").waitFor();
      assert.match(await page.locator(".intro-label").innerText(),role==="direct_company"?/Ambiente empresarial/:/Ambiente contábil/);
      if(role==="accounting_office"){
        assert.equal(await page.locator(".context-count b").innerText(),"1");
        assert.match(await page.locator(".intro-main p").innerText(),/exclusivamente ao cliente selecionado/);
      }
      assert.equal(await page.locator('.sidebar .nav a[href="#/painel"]').getAttribute("aria-current"),"page");
      await screenshot(page,"unified-"+role);
      for(const width of [320,375,768,1440]){
        await page.setViewportSize({width,height:900});
        await assertNoOverflow(page,"dashboard "+role+" "+width);
        if(width<820){
          await page.getByRole("button",{name:"Menu",exact:true}).click();
          await page.locator(".sidebar.open").waitFor();
          await page.keyboard.press("Escape");
          assert.equal(await page.locator(".sidebar.open").count(),0);
        }
      }
      await page.setViewportSize({width:375,height:900});
      await screenshot(page,"unified-mobile-"+role);
      await page.emulateMedia({reducedMotion:"reduce"});
      assert.equal(await page.locator(".dashboard-intro").evaluate(e=>getComputedStyle(e).animationName),"none");
      await page.setViewportSize({width:1440,height:900});
      await page.getByRole("link",{name:"API Playground",exact:true}).click();
      await page.waitForURL("**/app/developers/");
      await page.getByRole("heading",{name:/Concilie cada centavo/}).waitFor();
      const financialCalls=[];
      page.on("request",r=>{if(new URL(r.url()).pathname.startsWith("/v1/"))financialCalls.push(r.url())});
      await page.getByRole("radio",{name:"206 MDR divergente"}).click();
      await page.getByRole("button",{name:"Executar requisição"}).click();
      await page.locator("#response").getByText("206 Partial Content",{exact:true}).waitFor();
      await page.getByText("-R$ 2,13",{exact:true}).first().waitFor();
      assert.equal(financialCalls.length,0);
      await page.getByRole("tab",{name:"JSON",exact:true}).click();
      await page.getByRole("tab",{name:"Python",exact:true}).click();
      await page.keyboard.press("Control+k");
      await page.getByRole("combobox",{name:/Pesquisar endpoints/}).fill("auditoria");
      await page.getByRole("option",{name:/Auditar saldo bancário/}).waitFor();
      await page.keyboard.press("Escape");
      await page.locator("#search-dialog").waitFor({state:"hidden"});
      await page.setViewportSize({width:1440,height:900});
      await screenshot(page,"unified-developers");
      for(const width of [320,375,768,1440]){
        await page.setViewportSize({width,height:900});
        await assertNoOverflow(page,"developer "+width);
      }
      await page.getByRole("link",{name:"Voltar à plataforma"}).click();
      await page.locator(".dashboard-intro").waitFor();
      await page.close();
      console.log("✓ "+role+": identidade, cadastro, dashboard, mobile, portal sandbox e retorno");
    }
    assert.deepEqual(errors,[]);
    console.log("Identidade validada nos dois perfis, 4 larguras e navegação com movimento reduzido.");
  } finally {await browser.close()}
}
audit().catch(error=>{console.error(error);process.exitCode=1});
