/* Auditoria funcional ampliada: somente servidor descartável em 127.0.0.1:8011.
 * Todas as chamadas são reais para a API local; CBS usa o sandbox interno.
 * Não usa contas, cobranças, documentos ou credenciais reais. */
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const { randomUUID } = require("node:crypto");
const BASE = "http://127.0.0.1:8011";
const opts = process.env.BROWSER_EXECUTABLE ?
  { executablePath: process.env.BROWSER_EXECUTABLE, args:["--no-sandbox","--disable-dev-shm-usage"] } :
  { channel: process.env.BROWSER_CHANNEL || "chrome" };
const report = [];
function pdf(lines) {
  const data = "BT /F1 12 Tf 45 780 Td " + lines.map((line,i) =>
    (i?"0 -20 Td ":"")+"("+line.replace(/[()\\]/g,"\\$&")+") Tj ").join("")+"ET";
  const objs = ["<< /Type /Catalog /Pages 2 0 R >>","<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", "<< /Length "+Buffer.byteLength(data)+" >>\nstream\n"+data+"\nendstream"];
  let out="%PDF-1.4\n", offsets=[0];
  objs.forEach((obj,i)=>{offsets.push(Buffer.byteLength(out));out+=(i+1)+" 0 obj\n"+obj+"\nendobj\n";});
  const xref=Buffer.byteLength(out);
  return Buffer.from(out+"xref\n0 6\n0000000000 65535 f \n"+offsets.slice(1).map(n=>String(n).padStart(10,"0")+" 00000 n \n").join("")+
    "trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n"+xref+"\n%%EOF\n");
}
async function run() {
  const browser=await chromium.launch(opts);
  const page=await browser.newPage({viewport:{width:1440,height:1000},acceptDownloads:true});
  page.setDefaultTimeout(12000);
  const errors=[], unexpected=[];
  page.on("pageerror",e=>errors.push(e.message));
  page.on("response",r=>{if(r.status()>=500)unexpected.push(r.status()+" "+new URL(r.url()).pathname);});
  const step=async(name,fn)=>{
    const begin=Date.now();
    try{await fn();report.push({name,status:"passed",duration_ms:Date.now()-begin});console.log("✓ "+name);}
    catch(e){report.push({name,status:"failed",duration_ms:Date.now()-begin});throw e;}
  };
  const button=(name,p=page)=>p.getByRole("button",{name,exact:true});
  const ready=async(p=page)=>{await p.locator(".content:not([aria-busy]) h1").waitFor();assert.equal(await p.locator(".content [role=alert]").count(),0);};
  const visit=async(path,p=page)=>{
    const old=await p.locator(".content h1").elementHandle();
    const dest=BASE+"/app/#/"+path;
    const changed=p.url()!==dest;
    if(!changed){await p.reload();}else{await p.goto(dest);if(old)await p.waitForFunction(e=>!e.isConnected,old);}await ready(p);
  };
  const fill=async(values,p=page)=>{for(const [name,val] of Object.entries(values))await p.locator('[name="'+name+'"]').fill(val);};
  const submit=async(p=page)=>{const d=p.locator("dialog[open]");await d.locator("button[type=submit]").click();await d.waitFor({state:"hidden"});};
  const confirm=async(fn,p=page,answer="")=>{const handled=new Promise((resolve,reject)=>p.once("dialog",d=>d.accept(answer).then(resolve,reject)));await fn();await handled;};
  const download=async(fn,p=page)=>{
    const event=p.waitForEvent("download");await fn();const file=await event;
    assert.ok(await file.path());return {name:file.suggestedFilename(),data:await fs.readFile(await file.path())};
  };
  const call=async(method,path,options={})=>{const r=await page.request[method](BASE+path,options);assert.ok(r.ok(),method+" "+path+" "+r.status());return r.status()===204?null:r.json();};
  const auth={email:randomUUID()+"@example.com",password:"Teste!"+randomUUID()};
  const inviteEmail=randomUUID()+"@example.com", invitePassword="Convite!"+randomUUID();
  let headers,tenant,company,inviteLink,viewer;
  const date=new Date().toISOString().slice(0,10), month=date.slice(0,7);
  async function login(p,credentials) {
    await p.goto(BASE+"/app/#/login");await fill(credentials,p);await button("Entrar",p).click();await ready(p);
  }
  const screenshot=async name=>{if(process.env.UX_SCREENSHOTS)await page.screenshot({path:process.env.UX_SCREENSHOTS+"/"+name+".png",animations:"disabled"});};
  try {
    await step("Cadastro B2B: checkbox desmarcado, validação nativa, diálogo, Esc, foco, download e aceite",async()=>{
      await page.goto(BASE+"/app/#/cadastro");await fill({full_name:"Auditoria Demo",...auth,tenant_name:"Empresa de Testes"});
      await page.locator("[name=tenant_type]").selectOption("direct_company");
      await fill({company_legal_name:"Empresa de Testes LTDA",company_cnpj:"98765042000118"});
      const checkbox=page.getByRole("checkbox",{name:/Li e aceito os Termos/});
      const terms=button("Ler Termos de Uso e Aviso de Privacidade");
      await terms.waitFor();assert.equal(await checkbox.isChecked(),false);
      await button("Criar conta e iniciar teste grátis").click();
      assert.equal(await checkbox.evaluate(e=>e.validity.valueMissing),true);
      assert.match(page.url(),/cadastro/);await terms.click();
      const modal=page.getByRole("dialog",{name:"Termos de Uso e Aviso de Privacidade"});
      await modal.waitFor();assert.match(await modal.innerText(),/Aviso de Privacidade/);
      await screenshot("audit-termos");
      const saved=await download(()=>button("Salvar uma cópia").click());
      assert.match(saved.data.toString(),/SHA-256:/);assert.match(saved.data.toString(),/Registro eletrônico de aceite/);
      for(const width of [320,375,768,1440]){
        await page.setViewportSize({width,height:850});
        assert.ok(await modal.evaluate(e=>e.getBoundingClientRect().width<=innerWidth));
      }
      await page.keyboard.press("Escape");await modal.waitFor({state:"hidden"});
      assert.equal(await terms.evaluate(e=>document.activeElement===e),true);
      assert.equal(await checkbox.isChecked(),false);
      await checkbox.check();await screenshot("audit-cadastro");
      await button("Criar conta e iniciar teste grátis").click();await ready();
      const token=await call("post","/auth/login",{data:auth});
      const me=await call("get","/auth/me",{headers:{Authorization:"Bearer "+token.access_token}});
      tenant=me.memberships[0].tenant_id;company=me.memberships[0].companies[0].id;
      headers={Authorization:"Bearer "+token.access_token,"X-Company-Id":company};
    });
    await step("Documentos: upload PDF, conferência pré-preenchida, descartar, reprocessar, confirmar e baixar",async()=>{
      await visit("documentos");
      const file=pdf(["EXTRATO DE CONTA CORRENTE","05/11/2026 PIX ENVIADO ACME LTDA -2.500,00","06/11/2026 TED RECEBIDA CLIENTE 1.200,50"]);
      await page.locator("input[type=file]").setInputFiles({name:"revisao.pdf",mimeType:"application/pdf",buffer:file});
      await button("Confirmar envio").click();
      await page.getByRole("dialog").getByRole("button",{name:"Confirmar processamento"}).click();
      const row=page.locator(".list-item").filter({hasText:"revisao.pdf"});
      await row.getByRole("button",{name:"Conferir",exact:true}).waitFor();
      await row.getByRole("button",{name:"Conferir",exact:true}).click();
      const editor=page.locator("dialog textarea[name=payload]");
      await editor.waitFor();assert.equal(JSON.parse(await editor.inputValue()).transactions.length,2);
      await button("Descartar extração").click();
      await page.locator("dialog[open]").waitFor({state:"hidden"});
      await row.getByRole("button",{name:"Confirmar processamento"}).click();
      await row.getByRole("button",{name:"Conferir",exact:true}).click();
      await editor.waitFor();assert.equal(JSON.parse(await editor.inputValue()).transactions.length,2);
      await submit();await row.getByText("Processado",{exact:true}).waitFor();
      const saved=await download(()=>row.getByRole("button",{name:"Baixar"}).click());
      assert.equal(saved.name,"revisao.pdf");assert.equal(saved.data.subarray(0,4).toString(),"%PDF");
    });
    await step("Conciliação: divergência/provável, abas, aprovar, rejeitar e histórico",async()=>{
      const upload=async(rows,source)=>{
        const buffer=Buffer.from("data,descricao,valor\n"+rows.join("\n")+"\n");
        const doc=await call("post","/documents/upload",{headers,multipart:{source,file:{name:source+".csv",mimeType:"text/csv",buffer}}});
        await call("post","/documents/"+doc.id+"/process",{headers});return doc.id;
      };
      const d1=month+"-01",d2=month+"-02";
      const bank=await upload([d1+",VENDA CARTAO AUDIT,500.00",d1+",ALUGUEL AUDIT,-300.00",d2+",PIX RECEBIDO CLIENTE,150.00"],"bank");
      const accounting=await upload([d1+",VENDA CARTAO AUDIT,490.00",d2+",ALUGUEL AUDIT,-300.00"],"accounting");
      const rec=await call("post","/reconciliations/",{headers,data:{bank_document_id:bank,accounting_document_id:accounting}});
      await visit("conciliacao?id="+rec.id);
      await page.getByRole("link",{name:/Divergências/}).click();await ready();
      const divergent=page.locator("tr").filter({hasText:"VENDA CARTAO AUDIT"});
      await divergent.getByRole("button",{name:"Aprovar",exact:true}).click();
      await divergent.waitFor({state:"hidden"});
      await page.getByRole("link",{name:/Pendentes/}).click();await ready();
      const probable=page.locator("tr").filter({hasText:"ALUGUEL AUDIT"});
      await confirm(()=>probable.getByRole("button",{name:"Rejeitar",exact:true}).click());
      await probable.waitFor({state:"hidden"});
      await page.getByRole("link",{name:"Abrir",exact:true}).first().click();await ready();
    });
    await step("Financeiro: sugestão de baixa, confirmação, estorno e filtros",async()=>{
      await call("post","/financial/entries",{headers,data:{kind:"receivable",description:"PIX RECEBIDO CLIENTE",amount:"150.00",due_date:month+"-02"}});
      await visit("financeiro");await button("Sugerir baixas pelo extrato").click();
      const row=page.locator("tbody tr").filter({hasText:"PIX RECEBIDO CLIENTE"});
      await confirm(()=>row.getByRole("button",{name:"Confirmar baixa"}).click());await row.getByText("Paga",{exact:true}).waitFor();
      await confirm(()=>row.getByRole("button",{name:"Estornar baixa"}).click());await row.getByRole("button",{name:"Registrar baixa"}).waitFor();
      await page.getByRole("link",{name:"Em aberto",exact:true}).click();await ready();
    });
    await step("Fiscal: executar, resolver e descartar pendências",async()=>{
      const file={name:"fiscal-audit.csv",mimeType:"text/csv",buffer:Buffer.from("data,descricao,valor\n"+month+"-01,PIX ENVIADO 11222333000181,-110.00\n"+month+"-02,PIX ENVIADO 11222333000181,-220.00\n")};
      const doc=await call("post","/documents/upload",{headers,multipart:{source:"bank",file}});
      await call("post","/documents/"+doc.id+"/process",{headers});
      await visit("fiscal");await button("Executar conciliação fiscal").click();await ready();
      const resolve=button("Resolver");
      await resolve.first().waitFor();await confirm(()=>resolve.first().click(),page,"Revisado em teste");
      await button("Descartar").first().waitFor();await confirm(()=>button("Descartar").first().click(),page,"Descarte em teste");
      await ready();
    });
    await step("Integrações e CBS: conectar sandbox, testar, sincronizar, atualizar e gerar guia simulada",async()=>{
      await visit("tributos");await button("Conectar").click();await page.waitForURL(/aba=integracoes/);await ready();
      const provider=page.locator(".card").filter({hasText:/Receita Federal/}).filter({has:button("Conectar")}).last();
      await provider.getByRole("button",{name:"Conectar",exact:true}).click();
      await page.locator("dialog [name=sandbox]").check();await submit();
      const row=page.locator("tr").filter({hasText:"Receita Federal"});
      await row.getByRole("button",{name:"Testar",exact:true}).click();
      await page.locator(".toast").filter({hasText:"Conexão"}).waitFor();
      await row.getByRole("button",{name:"Sincronizar",exact:true}).click();
      await page.locator(".toast").filter({hasText:"Sincronizado"}).waitFor();
      await visit("tributos");await page.getByText(/guias simulados não são documentos oficiais/).waitFor();
      await button("Consultar agora").click();await page.locator(".toast").filter({hasText:"Consulta concluída"}).waitFor();
      await button("Gerar guia").first().click();await page.locator(".toast").filter({hasText:/SIMULADO/}).waitFor();
      await visit("configuracoes?aba=integracoes");await confirm(()=>row.getByRole("button",{name:"Desativar",exact:true}).click());
      await row.getByText("Inativa",{exact:true}).waitFor();
    });
    await step("Assistente: seis sugestões, mensagem livre e nova conversa",async()=>{
      await visit("assistente");
      const suggestions=await page.locator(".suggestions button").allTextContents();
      for(const q of suggestions){
        const n=await page.locator(".msg.assistant").count();
        await button(q.trim()).click();
        await page.waitForFunction(n=>document.querySelectorAll(".msg.assistant").length===n+1 &&
          !document.querySelector(".msg.assistant:last-child")?.innerText.includes("Analisando"),n);
        const answer=await page.locator(".msg.assistant").last().innerText();
        assert.ok(answer.length>5 && !answer.includes("Posso responder"),q);
      }
      await fill({question:"Quais lançamentos estão duplicados?"});await button("Enviar").click();
      await page.waitForFunction(()=>!document.querySelector(".msg.assistant:last-child")?.innerText.includes("Analisando"));
      await button("Nova conversa").click();await page.locator(".msg.user").first().waitFor({state:"hidden"});await ready();
    });
    await step("Relatórios: exportação PDF e Excel de todos os tipos disponíveis",async()=>{
      await visit("relatorios");
      const rows=page.locator(".list-item").filter({has:button("PDF")});
      const n=await rows.count();assert.ok(n>=7);
      for(let i=0;i<n;i++){
        const row=rows.nth(i);
        const pdf=await download(()=>row.getByRole("button",{name:"PDF",exact:true}).click());
        assert.equal(pdf.data.subarray(0,4).toString(),"%PDF");
        const xlsx=await download(()=>row.getByRole("button",{name:"Excel",exact:true}).click());
        assert.equal(xlsx.data.subarray(0,2).toString(),"PK");
      }
    });
    await step("Usuários: convite, aceite legal do convidado, leitura restrita, mudança de perfil e remoção",async()=>{
      await visit("configuracoes?aba=usuarios");await button("Convidar").click();await fill({email:inviteEmail});
      await page.locator("dialog [name=role]").selectOption("user");
      page.once("dialog",async d=>{inviteLink=d.defaultValue();await d.accept();});
      await submit();assert.ok(inviteLink);
      viewer=await browser.newPage({viewport:{width:375,height:850}});
      viewer.on("pageerror",e=>errors.push(e.message));
      await viewer.goto(BASE+new URL(inviteLink).pathname+new URL(inviteLink).hash);
      await fill({full_name:"Convidado Teste",password:invitePassword},viewer);
      await viewer.getByRole("checkbox",{name:/Li e aceito os Termos/}).check();
      await button("Entrar na organização",viewer).click();await ready(viewer);
      for(const [path,name] of [["fiscal","Executar conciliação fiscal"],["tributos","Conectar"],["configuracoes?aba=integracoes","Conectar"],["documentos","Selecionar arquivos para envio"],["financeiro","Novo lançamento"]]){
        await visit(path,viewer);assert.equal(await button(name,viewer).count(),0,path);
      }
      await visit("configuracoes?aba=usuarios");
      const member=page.locator("tr").filter({hasText:inviteEmail});await member.waitFor();
      await member.getByRole("combobox",{name:"Perfil"}).selectOption("accountant");
      await page.locator(".toast").filter({hasText:"Perfil alterado"}).waitFor();
      await confirm(()=>member.getByRole("button",{name:"Remover"}).click());
      await member.waitFor({state:"hidden"});
      await viewer.close();viewer=null;
      await button("Convidar").click();await fill({email:randomUUID()+"@example.com"});
      page.once("dialog",d=>d.accept());await submit();await button("Revogar").first().click();await ready();
    });
    await step("Plano local: troca, cancelamento, retomada e atualização",async()=>{
      await visit("configuracoes?aba=plano");await button("Mudar para este plano").first().click();
      await page.locator(".toast").filter({hasText:"Plano alterado"}).waitFor();
      await confirm(()=>button("Cancelar ao fim do período").click());
      await button("Manter assinatura").waitFor();await confirm(()=>button("Manter assinatura").click());
      await button("Cancelar ao fim do período").waitFor();
      await visit("configuracoes?aba=plano&pagamento=confirmando");await button("Atualizar situação").click();await ready();
    });
    await step("Segurança: encerrar sessão, alterar senha, sair e recuperação",async()=>{
      await call("post","/auth/login",{data:auth,headers:{"User-Agent":"Auditoria Sessao Extra"}});
      await visit("configuracoes?aba=seguranca");
      await page.locator(".list-item").filter({hasText:"Auditoria Sessao Extra"}).getByRole("button",{name:"Encerrar",exact:true}).click();
      await page.locator(".list-item").filter({hasText:"Auditoria Sessao Extra"}).waitFor({state:"hidden"});
      const next="NovaSenha!"+randomUUID();await fill({current_password:auth.password,new_password:next});
      await button("Alterar senha").click();await page.locator(".toast").filter({hasText:"Senha alterada"}).waitFor();
      auth.password=next;
      await confirm(()=>button("Encerrar todas").click());await page.getByRole("heading",{name:"Entrar",exact:true}).waitFor();
      await page.getByRole("link",{name:"Esqueci a senha"}).click();await fill({email:auth.email});await button("Enviar instruções").click();
      await page.locator(".toast").waitFor();await login(page,auth);await page.getByRole("button",{name:"Sair",exact:true}).click();
      await page.getByRole("heading",{name:"Entrar",exact:true}).waitFor();
    });
    assert.deepEqual(errors,[]);assert.deepEqual(unexpected,[]);
    console.log("Auditoria funcional ampliada concluída: "+report.length+" cenários.");
  } finally {
    if(process.env.UX_AUDIT_OUTPUT)await fs.writeFile(process.env.UX_AUDIT_OUTPUT, JSON.stringify({steps:report,page_errors:errors,unexpected_5xx:unexpected},null,2));
    await browser.close();
  }
}
run().catch(e=>{console.error(e);process.exitCode=1});
