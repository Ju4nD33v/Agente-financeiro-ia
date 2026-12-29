(() => {
  "use strict";
  const $=id=>document.getElementById(id);
  const q=(selector,root=document)=>root.querySelector(selector);
  const qa=(selector,root=document)=>Array.from(root.querySelectorAll(selector));
  const money=new Intl.NumberFormat("pt-BR",{style:"currency",currency:"BRL"});
  const decimal=new Intl.NumberFormat("pt-BR",{minimumFractionDigits:2,maximumFractionDigits:2});
  const percent=new Intl.NumberFormat("pt-BR",{maximumFractionDigits:2});
  const brDate=d=>typeof d==="string"&&/^\d{4}-\d{2}-\d{2}$/.test(d)?d.split("-").reverse().join("/"):String(d??"—");
  const brl=c=>typeof c==="number"?money.format(c/100):"—";
  const brPct=bps=>typeof bps==="number"?decimal.format(bps/100)+"%":"—";
  const typeNames={PIX:"PIX",CREDIT_CARD:"Cartão de crédito",DEBIT_CARD:"Cartão de débito",BOLETO:"Boleto",BANK_CREDIT:"Crédito bancário"};
  const motion=window.matchMedia("(prefers-reduced-motion: reduce)");
  const state={endpoint:"batch",scenario:"200",event:"settlement.confirmed",context:ConcilEngine.fixture("200"),result:null,lang:"curl",view:"visual",payload:null,payloadError:null,runSerial:0,controller:null,busy:false,latency:null,preview:true,activeNav:"overview",snippet:""};
  const editor=$("payload");
  const responsePanel=$("response-body");
  const esc=s=>String(s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);
  const make=(tag,cls,text)=>{
    const node=document.createElement(tag);
    if(cls)node.className=cls;
    if(text!==undefined&&text!==null)node.textContent=String(text);
    return node;
  };
  const ep=()=>ENDPOINTS.find(e=>e.id===state.endpoint);
  function formatJSON(text){
    const token=/"(?:[^"\\]|\\.)*"(?:\s*:)?|-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b|\b(?:true|false|null)\b|[{}\[\],:]/g;
    let out="",pos=0;
    for(const match of text.matchAll(token)){
      out+=esc(text.slice(pos,match.index));
      const t=match[0];pos=match.index+t.length;
      const cls=t.startsWith('"')?(t.trimEnd().endsWith(":")?"json-key":"json-string"):/^-?\d/.test(t)?"json-number":/^(true|false|null)$/.test(t)?"json-literal":"json-punct";
      out+='<span class="'+cls+'">'+esc(t)+'</span>';
    }
    return out+esc(text.slice(pos));
  }
  function highlightCode(text){
    const token=/(?:^|(?<=\n))[ \t]*(?:#|\/\/)[^\n]*|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|\b(?:const|let|await|async|return|throw|if|import|from|true|false|null|echo|new)\b|\b\d+(?:\.\d+)?\b/g;
    let out="",pos=0;
    for(const m of text.matchAll(token)){
      out+=esc(text.slice(pos,m.index));const t=m[0];pos=m.index+t.length;
      const c=/^\s*(?:#|\/\/)/.test(t)?"code-comment":/^["']/.test(t)?"code-string":/^\d/.test(t)?"code-lit":"code-key";
      out+='<span class="'+c+'">'+esc(t)+'</span>';
    }
    return out+esc(text.slice(pos));
  }
  function showToast(message,error=false){
    clearTimeout(showToast.timer);
    $("toast").dataset.tone=error?"error":"success";
    $("toast-icon").textContent=error?"!":"✓";
    $("toast-text").textContent=message;
    $("toast").classList.add("show");
    showToast.timer=setTimeout(()=>$("toast").classList.remove("show"),2600);
  }
  async function copyText(text,label){
    try{
      if(navigator.clipboard?.writeText)await navigator.clipboard.writeText(text);
      else throw new Error("Clipboard indisponível");
    }catch{
      const prev=document.activeElement;
      const input=make("textarea");input.value=text;input.setAttribute("readonly","");
      Object.assign(input.style,{position:"fixed",left:"-10000px",top:"0"});
      document.body.append(input);input.select();let ok=false;
      try{ok=document.execCommand("copy")}catch{}finally{input.remove();prev?.focus()}
      if(!ok){showToast("Não foi possível copiar. Selecione o texto manualmente.",true);return}
    }
    showToast(label+" copiado"+(label==="Chave de teste"?"a":"")+".");
  }
  function syncEditorScroll(){
    const pre=$("editor-highlight");pre.scrollTop=editor.scrollTop;pre.scrollLeft=editor.scrollLeft;
  }
  function refreshPayload(){
    const raw=editor.value;
    $("editor-highlight").innerHTML=formatJSON(raw)+"\n";
    syncEditorScroll();
    $("payload-size").textContent=new TextEncoder().encode(raw).length.toLocaleString("pt-BR")+" bytes";
    let parsed,error=null;
    try{parsed=JSON.parse(raw);if(parsed===null||typeof parsed!=="object"||Array.isArray(parsed))throw new Error("O JSON deve ser um objeto.")}
    catch(e){error=e.message}
    state.payload=error?null:parsed;state.payloadError=error;
    const field=$("payload-error");
    field.textContent=error?"JSON inválido. Revise a sintaxe antes de executar.":"";
    field.classList.toggle("visible",!!error);
    editor.setAttribute("aria-invalid",String(!!error));
    refreshTarget();
    refreshSnippet();
    if(state.endpoint==="webhooks"){
      const selected=state.payload?.event;
      qa("[data-event]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.event===selected)));
    }
  }
  function defaultPayload(){
    const p=ConcilEngine.payloadFor(state.endpoint,state.scenario,state.event);
    if(state.endpoint!=="batch"){
      if("batch_id" in p)p.batch_id=state.context.batch_id;
      if("account_id" in p)p.account_id=state.context.account_id;
    }
    return p;
  }
  function setEditor(value){
    editor.value=JSON.stringify(value,null,2);editor.scrollTop=0;editor.scrollLeft=0;refreshPayload();
  }
  function refreshTarget(){
    const endpoint=ep(),target=ConcilEngine.requestTarget(state.endpoint,state.payload||{});
    for(const id of ["request-method","sdk-method"]){
      $(id).textContent=endpoint.method;$(id).classList.toggle("get",endpoint.method==="GET");
    }
    $("request-url").textContent=target;
    $("sdk-path").textContent=target;
    $("payload-label").textContent=endpoint.method==="GET"?"PARÂMETROS · PATH / QUERY":"BODY · APPLICATION/JSON";
  }
  function refreshSnippet(){
    state.snippet=state.payload?SnippetEngine.generate(state.lang,state.endpoint,state.payload):"// Corrija o JSON para gerar o snippet.";
    $("snippet").innerHTML=highlightCode(state.snippet);
    $("copy-snippet").disabled=!!state.payloadError;
  }
  function setNav(section,endpoint){
    state.activeNav=section;
    qa(".nav-item").forEach(a=>{
      const active=endpoint?a.dataset.endpoint===endpoint:a.dataset.section===section;
      a.classList.toggle("active",active);
      if(active)a.setAttribute("aria-current","location");else a.removeAttribute("aria-current");
    });
    const label={overview:"Visão geral",playground:"API Playground",sdk:"SDKs e exemplos",errors:"Códigos de erro",webhooks:"Eventos de webhook",integration:"Integração real"};
    $("breadcrumb").textContent=endpoint?ENDPOINTS.find(e=>e.id===endpoint).nav:label[section]||"API Playground";
  }
  function navigate(section,endpoint){
    setNav(section,endpoint);
    const dest=$(section);if(dest)dest.scrollIntoView({behavior:motion.matches?"instant":"smooth",block:"start"});
    closeMenu();
  }
  function updateScenarioButtons(){
    qa("[data-scenario]",$("scenario-group")).forEach(b=>{
      const active=b.dataset.scenario===state.scenario;b.setAttribute("aria-checked",String(active));b.tabIndex=active?0:-1;
    });
  }
  function cancelRun(){
    state.runSerial++;
    state.controller?.abort();
    state.controller=null;
    setBusy(false);
  }
  function chooseEndpoint(id,{scroll=false,mark=true}={}){
    if(!ENDPOINTS.some(e=>e.id===id))return;
    cancelRun();state.endpoint=id;
    $("endpoint-select").value=id;$("endpoint-hint").textContent=ep().hint;
    $("event-switch").hidden=id!=="webhooks";
    setEditor(defaultPayload());
    paintExample();
    if(mark)setNav("playground",id);
    if(scroll)navigate("playground",id);
  }
  function chooseScenario(scenario,{scroll=false,endpoint, event}={}){
    if(!(scenario in SCENARIOS))return;
    cancelRun();
    state.scenario=scenario;
    state.context=ConcilEngine.fixture(scenario==="206"?"206":"200");
    state.event=event||(scenario==="206"?"reconciliation.discrepancy_found":"settlement.confirmed");
    updateScenarioButtons();
    if(endpoint)chooseEndpoint(endpoint,{scroll,mark:true});
    else{
      setEditor(defaultPayload());
      paintExample();
      if(scroll)navigate("playground",state.endpoint);
    }
  }
  function paintExample(){
    const result=ConcilEngine.execute({endpoint:state.endpoint,scenario:state.scenario,payload:state.payload,batchContext:state.context});
    applyResult(result,null,true);
    $("execution-announcement").textContent="Exemplo: "+result.label+". "+$("response-note").textContent;
  }
  function setBusy(busy){
    state.busy=busy;
    $("run").disabled=busy;
    $("run-label").textContent=busy?"Processando…":"Executar requisição";
    const glyph=q(".run-glyph",$("run"));glyph.className=busy?"run-glyph spinner":"run-glyph";glyph.textContent=busy?"":"▶";
    $("response").setAttribute("aria-busy",String(busy));
    responsePanel.dataset.busy=String(busy);
    $("overview").dataset.busy=String(busy);
    $("copy-response").disabled=busy;
    $("response-view-toggle").disabled=busy;
    if(busy){
      $("hero-outcome").dataset.tone="loading";
      $("hero-status").textContent="Processando…";$("hero-status-sub").textContent="Comparando registros";
      $("hero-symbol").textContent="⟲";
      $("response-status").className="chip neutral";$("response-status").textContent="Processando…";
      $("execution-announcement").textContent="Processando requisição simulada.";
    }
  }
  async function run(){
    if(state.busy)return;
    const serial=++state.runSerial,controller=new AbortController();state.controller=controller;
    const request={endpoint:state.endpoint,scenario:state.scenario,payload:state.payload?ConcilEngine.copy(state.payload):null,batchContext:ConcilEngine.copy(state.context),signal:controller.signal};
    setBusy(true);const start=performance.now();
    try{
      let result;
      if(state.payloadError){
        await new Promise(resolve=>setTimeout(resolve,CONFIG.simulatedDelayMs));
        result=ConcilEngine.error(422,"INVALID_JSON","O JSON não é um objeto válido. Revise o payload.");
      }else result=await transport.request(request);
      if(serial!==state.runSerial)return;
      setBusy(false);const latency=Math.round(performance.now()-start);
      applyResult(result,latency,false);state.controller=null;
      $("execution-announcement").textContent=result.label+". "+$("response-note").textContent;
    }catch(e){
      if(serial!==state.runSerial)return;
      setBusy(false);
      applyResult({status:0,label:"Falha de transporte",kind:"error",body:{error:{code:"NETWORK_ERROR",message:String(e?.message||e)}},rows:[],metrics:null},Math.round(performance.now()-start),false);
    }
  }
  function counter(el,target,formatter,animated){
    if(el._raf)cancelAnimationFrame(el._raf);
    if(target===null||!Number.isFinite(target)){el.textContent="—";el._value=null;return}
    const from=Number.isFinite(el._value)?el._value:0;
    const finish=()=>{el._value=target;el.textContent=formatter(target)};
    if(!animated||motion.matches){finish();return}
    const start=performance.now(),duration=320;
    const tick=t=>{
      const progress=Math.min(1,(t-start)/duration),val=from+(target-from)*(1-Math.pow(1-progress,3));
      el._value=val;el.textContent=formatter(val);
      if(progress<1)el._raf=requestAnimationFrame(tick);else finish();
    };
    el._raf=requestAnimationFrame(tick);
  }
  function updateHero(result,latency,preview){
    const m=result.metrics,animated=!preview;
    counter($("metric-match"),m?.match_rate_pct??null,v=>percent.format(v)+"%",animated);
    counter($("metric-latency"),latency,v=>Math.round(v)+" ms",animated);
    counter($("metric-total"),m?.expected_cents??null,v=>decimal.format(v/100),animated);
    $("metric-match").style.color=m?(m.discrepancy_records?"#ffd18a":"var(--green-text)"):"var(--muted)";
    $("metric-match-caption").textContent=m?m.matched_records+" de "+m.total_records+" registros":"Sem batimentos";
    $("metric-latency-caption").textContent=latency===null?"Execute uma requisição":"Tempo local do simulador";
    $("metric-total-caption").textContent=m?"BRL · valor líquido":"Sem total previsto";
    $("hero-lot").textContent=result.report?.batch_id||state.context.batch_id||"sandbox";
    const out=$("hero-outcome"),ok=result.status===200||result.status===206;
    if(!ok){
      out.dataset.tone="danger";$("hero-status").textContent=result.status===401?"Acesso negado":"Falha na requisição";$("hero-symbol").textContent="!";$("hero-status-sub").textContent=result.status?String(result.status):"Transporte";
    }else if(m&&m.discrepancy_records>0){
      out.dataset.tone="warning";$("hero-status").textContent="Divergência detectada";$("hero-symbol").textContent="!";$("hero-status-sub").textContent=m.discrepancy_records+" de "+m.total_records+" registros";
    }else if(m&&m.total_records>0){
      out.dataset.tone="success";$("hero-status").textContent="Conciliado "+percent.format(m.match_rate_pct)+"%";$("hero-symbol").textContent="✓";$("hero-status-sub").textContent=m.matched_records+" de "+m.total_records+" registros";
    }else{
      out.dataset.tone="success";$("hero-status").textContent="Resposta recebida";$("hero-symbol").textContent="✓";$("hero-status-sub").textContent="Sem registros no período";
    }
  }
  function compareSide(title,amount,sub1,sub2,changed=false){
    const box=make("div","match-side"+(changed?" actual changed":title==="Extrato bancário"?" actual":""));
    box.append(make("span","",title),make("strong","money",brl(amount)),make("small","",sub1||"—"));
    if(sub2)box.append(make("small","",sub2));
    return box;
  }
  function matchCard(row){
    const divergent=row.status!=="matched",card=make("article","match-card"+(divergent?" divergent":""));
    const top=make("div","match-top"),title=make("div","match-title",typeNames[row.type]||row.type||"Transação");
    title.prepend(make("span",divergent?"warning":"success",divergent?"!":"✓"));
    top.append(title,make("span","match-status",divergent?"DIVERGENTE":"CONCILIADO"));
    const id=make("div","muted mono",row.nsu?"NSU "+row.nsu+" · "+(row.tid||row.reference):row.reference||row.id||"");
    id.classList.add("match-ref");
    const grid=make("div","match-grid"),e=row.expected,a=row.actual;
    const eInfo=e?(e.mdr_bps?"MDR "+brPct(e.mdr_bps):e.fixed_fee_cents?"Tarifa "+brl(e.fixed_fee_cents):"Sem tarifa")+" · "+e.settlement_term:"Sem venda prevista";
    const aInfo=a?(a.mdr_bps!==null&&a.mdr_bps!==undefined?"MDR "+brPct(a.mdr_bps):"Crédito realizado"):"Lançamento não localizado";
    grid.append(compareSide("ERP / Adquirente",e?.net_cents,eInfo,e?brDate(e.settlement_date):""),
      compareSide("Extrato bancário",a?.credit_cents,aInfo,a?brDate(a.settlement_date):"",divergent));
    const desc=row.reasons?.length?row.reasons.map(r=>ConcilEngine.reasonNames[r]||r).join(" · "):"Valor e data coincidem";
    const diff=make("div","diff-line");diff.append(make("span","",desc),make("strong","money",typeof row.difference_cents==="number"?(row.difference_cents>0?"+":"")+brl(row.difference_cents):"—"));
    card.append(top,id,grid,diff);return card;
  }
  function renderVisual(result){
    const panel=$("visual-panel");panel.replaceChildren();
    if(result.kind==="error"||result.status>=400||result.status===0){
      const error=result.body?.error||{};
      const box=make("div","error-visual");
      box.append(make("strong","",result.label),make("p","",error.message||result.body?.message||"A requisição não foi concluída."));
      if(error.code){const c=make("code","",error.code);c.classList.add("error-code");box.append(c)}
      if(error.hint){const hint=make("p","",error.hint);hint.classList.add("error-hint");box.append(hint)}
      panel.append(box);return;
    }
    if(result.kind==="event"){
      const ev=make("div","event-panel");
      ev.append(make("strong","","Evento gerado"),make("code","",result.event),make("p","","Simulação local — nenhuma entrega HTTP externa."));
      panel.append(ev);
    }
    if(result.kind==="audit"&&result.audit){
      const a=result.audit,card=make("article","match-card"+(a.difference_cents?" divergent":""));
      const top=make("div","match-top");top.append(make("span","match-title","Saldo auditado"),make("span","match-status",a.difference_cents?"DIVERGÊNCIA":"SALDO CONFERIDO"));
      const g=make("div","match-grid");
      g.append(compareSide("Saldo previsto",a.expected_balance_cents,"Abertura "+brl(a.opening_balance_cents)),compareSide("Saldo realizado",a.actual_balance_cents,"Créditos "+brl(a.actual_credits_cents),"",a.difference_cents!==0));
      const d=make("div","diff-line");d.append(make("span","","Diferença de saldo"),make("strong","money",brl(a.difference_cents)));
      card.append(top,g,d);panel.append(card);
    }
    const rows=Array.isArray(result.rows)?result.rows:[];
    const info=make("div","visual-info"),m=result.metrics;
    info.append(make("p","",result.kind==="discrepancies"?"Divergências retornadas":result.kind==="event"?"Registro do evento":"Registros comparados"),make("strong","",m?rows.length+" / "+m.total_records:String(rows.length)));
    if(result.kind==="audit")info.classList.add("audit-info");
    panel.append(info);
    if(!rows.length){
      const empty=make("div","empty-visual");
      empty.append(make("strong","",result.kind==="discrepancies"?"Nenhuma divergência neste filtro":"Nenhum registro para exibir"),make("p","",result.kind==="discrepancies"?"Altere o cenário ou o filtro type para consultar outras ocorrências.":"Consulte o JSON para detalhes da resposta."));
      panel.append(empty);return;
    }
    const list=make("div","comparison");
    for(const r of rows)list.append(matchCard(r));
    panel.append(list);
  }
  function applyResult(result,latency,preview){
    state.result=result;state.latency=latency;state.preview=preview;
    if(result.sourcePayload)state.context=ConcilEngine.copy(result.sourcePayload);
    const good=result.status===200,warn=result.status===206;
    const status=$("response-status");status.className="chip "+(good?"good":warn?"warn":"bad");status.replaceChildren(make("span","dot"),document.createTextNode(result.label));status.firstChild.setAttribute("aria-hidden","true");
    $("response-latency").textContent=preview?"Exemplo · sandbox":latency===null?"Sandbox":latency+" ms · sandbox";
    $("response-json").innerHTML=formatJSON(JSON.stringify(result.body,null,2));
    renderVisual(result);
    responsePanel.scrollTop=0;responsePanel.scrollLeft=0;
    const m=result.metrics;
    $("response-note").textContent=preview?"Resposta de exemplo":m?m.matched_records+" conciliados · "+m.discrepancy_records+" divergentes":"Resposta simulada · "+(result.body?.error?.code||"erro");
    $("response-note").style.color=good?"#b7dace":warn?"#ffd18a":"#ffc7cb";
    updateHero(result,latency,preview);
  }
  function moveIndicator(bar){
    const b=q('[aria-selected="true"]',bar);if(!b)return;
    bar.style.setProperty("--indicator-left",b.offsetLeft+"px");bar.style.setProperty("--indicator-width",b.offsetWidth+"px");
  }
  function setTab(bar,selected,attr){
    for(const b of qa("[role=tab]",bar)){
      const active=b.dataset[attr]===selected;b.setAttribute("aria-selected",String(active));b.tabIndex=active?0:-1;
    }
    moveIndicator(bar);
  }
  function selectView(view){
    state.view=view;setTab($("response-tabs"),view,"tab");
    $("visual-panel").hidden=view!=="visual";$("json-panel").hidden=view!=="json";
    $("response-view-toggle").textContent=view==="visual"?"Ver JSON":"Visão visual";
    responsePanel.scrollTop=0;
  }
  function selectLanguage(lang){
    state.lang=lang;setTab($("sdk-tabs"),lang,"lang");
    $("snippet-panel").setAttribute("aria-labelledby",q('[aria-selected="true"]',$("sdk-tabs")).id);
    $("snippet-panel").scrollTop=0;$("snippet-panel").scrollLeft=0;refreshSnippet();
  }
  function installTabs(id,attr,select){
    const bar=$(id);
    bar.addEventListener("click",event=>{const b=event.target.closest('[role="tab"]');if(b)select(b.dataset[attr])});
    bar.addEventListener("keydown",event=>{
      const buttons=qa('[role="tab"]',bar),i=buttons.indexOf(document.activeElement);if(i<0)return;
      let next=i;
      if(event.key==="ArrowRight")next=(i+1)%buttons.length;
      else if(event.key==="ArrowLeft")next=(i+buttons.length-1)%buttons.length;
      else if(event.key==="Home")next=0;
      else if(event.key==="End")next=buttons.length-1;
      else return;
      event.preventDefault();select(buttons[next].dataset[attr]);buttons[next].focus();
    });
    if(window.ResizeObserver)new ResizeObserver(()=>moveIndicator(bar)).observe(bar);
  }
  function eventPick(eventId,scroll=false){
    const event=WEBHOOK_EVENTS.find(e=>e.id===eventId);if(!event)return;
    // Um cenário de erro anterior não deve ser herdado ao escolher um evento.
    // O preset adequado contém um registro que pode originar o evento.
    chooseScenario(event.scenario,{endpoint:"webhooks",event:event.id,scroll});
  }
  const searchItems=[
    ...ENDPOINTS.map(e=>({label:e.name,detail:e.method+" "+e.path,kind:"Endpoint",method:e.method,keywords:e.nav+" "+e.hint,action:()=>chooseEndpoint(e.id,{scroll:true})})),
    ...Object.entries(SCENARIOS).map(([id,s])=>({label:s.label,detail:s.name+" · "+s.description,kind:"HTTP",action:()=>chooseScenario(id,{scroll:true,endpoint:"batch"})})),
    ...WEBHOOK_EVENTS.map(e=>({label:e.id,detail:e.title,kind:"Evento",action:()=>eventPick(e.id,true)}))
  ];
  const searchDialog=$("search-dialog"),searchInput=$("search-input");let searchIndex=0,filtered=[],searchReturn=null;
  searchInput.setAttribute("role","combobox");searchInput.setAttribute("aria-controls","search-results");searchInput.setAttribute("aria-autocomplete","list");searchInput.setAttribute("aria-expanded","false");
  $("search-results").setAttribute("role","listbox");
  const clean=s=>String(s).normalize("NFD").replace(/[\u0300-\u036f]/g,"").toLowerCase();
  function chooseSearchIndex(i,scroll=true){
    if(!filtered.length){searchInput.removeAttribute("aria-activedescendant");return}
    searchIndex=(i+filtered.length)%filtered.length;
    qa("[role=option]",$("search-results")).forEach((el,j)=>{const sel=j===searchIndex;el.classList.toggle("active",sel);el.setAttribute("aria-selected",String(sel))});
    const el=$("search-option-"+searchIndex);searchInput.setAttribute("aria-activedescendant",el.id);
    if(scroll)el.scrollIntoView({block:"nearest"});
  }
  function refreshSearch(){
    const query=clean(searchInput.value.trim());
    filtered=searchItems.filter(item=>query.split(/\s+/).every(part=>clean(item.label+" "+item.detail+" "+item.kind+" "+(item.keywords||"")).includes(part)));
    $("search-results").replaceChildren();$("search-empty").hidden=!!filtered.length;
    filtered.forEach((item,i)=>{
      const b=make("button","","");b.type="button";b.id="search-option-"+i;b.setAttribute("role","option");b.tabIndex=-1;b.setAttribute("aria-selected","false");
      if(item.method)b.append(make("span","method"+(item.method==="GET"?" get":""),item.method));
      const label=make("span","result-label");label.append(make("span","",item.label),make("small","",item.detail));b.append(label,make("span","result-kind",item.kind));
      b.addEventListener("pointermove",()=>chooseSearchIndex(i,false));
      b.addEventListener("click",()=>activateSearch(i));
      $("search-results").append(b);
    });
    chooseSearchIndex(0,false);
  }
  function openSearch(){
    if(searchDialog.open)return;
    searchReturn=document.activeElement;
    searchDialog.showModal();searchInput.value="";searchInput.setAttribute("aria-expanded","true");refreshSearch();searchInput.focus();
  }
  function activateSearch(i){
    const item=filtered[i];if(!item)return;
    searchDialog.close();item.action();
    requestAnimationFrame(()=>$("playground-title").scrollIntoView({behavior:motion.matches?"instant":"smooth",block:"start"}));
  }
  function closeMenu(restore=false){
    const open=$("sidebar").classList.contains("open");
    $("sidebar").classList.remove("open");$("overlay").classList.remove("open");
    $("menu-toggle").setAttribute("aria-expanded","false");$("main-content").inert=false;
    if(open&&restore)$("menu-toggle").focus();
  }
  function openMenu(){
    $("sidebar").classList.add("open");$("overlay").classList.add("open");
    $("menu-toggle").setAttribute("aria-expanded","true");$("main-content").inert=true;
    q(".brand",$("sidebar")).focus();
  }
  // Controles declarativos do layout.
  ENDPOINTS.forEach(e=>{
    const option=make("option","",e.method+" "+e.path);option.value=e.id;$("endpoint-select").append(option);
    const b=make("button","nav-item endpoint");b.type="button";b.dataset.endpoint=e.id;b.append(make("span","method"+(e.method==="GET"?" get":""),e.method),make("span","nav-text",e.nav));b.addEventListener("click",()=>chooseEndpoint(e.id,{scroll:true}));$("nav-endpoints").append(b);
  });
  for(const [id,s] of Object.entries(SCENARIOS)){
    const b=make("button","doc-row");b.type="button";b.append(make("span","chip "+s.tone,id),make("code","",s.label.replace(id+" ","")),make("span","description",s.name));b.addEventListener("click",()=>chooseScenario(id,{endpoint:"batch",scroll:true}));$("error-list").append(b);
  }
  for(const e of WEBHOOK_EVENTS){
    const b=make("button","doc-row");b.type="button";b.append(make("span","icon success","◎"),make("code","",e.id));b.addEventListener("click",()=>eventPick(e.id,true));$("webhook-list").append(b);
  }
  qa("[data-section]").forEach(a=>a.addEventListener("click",event=>{event.preventDefault();navigate(a.dataset.section)}));
  qa('a[href="#overview"], a[href="#playground"], a[href="#sdk"]').filter(a=>!a.dataset.section).forEach(a=>a.addEventListener("click",event=>{event.preventDefault();navigate(a.getAttribute("href").slice(1))}));
  $("endpoint-select").addEventListener("change",e=>chooseEndpoint(e.target.value));
  $("scenario-group").addEventListener("click",e=>{const b=e.target.closest("[data-scenario]");if(b)chooseScenario(b.dataset.scenario)});
  $("scenario-group").addEventListener("keydown",e=>{
    const items=qa("[data-scenario]",$("scenario-group")),i=items.indexOf(document.activeElement);if(i<0)return;
    let next;if(e.key==="ArrowRight"||e.key==="ArrowDown")next=(i+1)%items.length;else if(e.key==="ArrowLeft"||e.key==="ArrowUp")next=(i+items.length-1)%items.length;else if(e.key==="Home")next=0;else if(e.key==="End")next=items.length-1;else return;
    e.preventDefault();chooseScenario(items[next].dataset.scenario);items[next].focus();
  });
  $("event-switch").addEventListener("click",e=>{const b=e.target.closest("[data-event]");if(b)eventPick(b.dataset.event)});
  editor.addEventListener("input",()=>{refreshPayload();if(!state.busy)$("response-note").textContent="Payload alterado · execute para atualizar"});
  editor.addEventListener("scroll",syncEditorScroll);
  editor.addEventListener("keydown",e=>{
    // Tab continua navegando para fora do editor, evitando armadilha de foco.
    if(e.key==="Enter"&&(e.ctrlKey||e.metaKey)){e.preventDefault();e.stopPropagation();run()}
  });
  $("reset-payload").addEventListener("click",()=>{cancelRun();setEditor(defaultPayload());paintExample();showToast("Exemplo restaurado.")});
  $("run").addEventListener("click",run);
  $("copy-key").addEventListener("click",()=>copyText(CONFIG.demoKey,"Chave de teste"));
  $("copy-payload").addEventListener("click",()=>copyText(editor.value,"JSON"));
  $("copy-response").addEventListener("click",()=>state.result&&copyText(JSON.stringify(state.result.body,null,2),"JSON"));
  $("copy-snippet").addEventListener("click",()=>copyText(state.snippet,"Código"));
  $("response-view-toggle").addEventListener("click",()=>selectView(state.view==="visual"?"json":"visual"));
  installTabs("response-tabs","tab",selectView);installTabs("sdk-tabs","lang",selectLanguage);
  $("search-trigger").addEventListener("click",openSearch);
  $("close-search").addEventListener("click",()=>searchDialog.close());
  searchDialog.addEventListener("close",()=>{
    searchInput.setAttribute("aria-expanded","false");searchInput.removeAttribute("aria-activedescendant");if(searchReturn?.isConnected)searchReturn.focus();
  });
  searchDialog.addEventListener("click",e=>{if(e.target===searchDialog)searchDialog.close()});
  searchInput.addEventListener("input",refreshSearch);
  searchInput.addEventListener("keydown",e=>{
    if(e.key==="ArrowDown"||e.key==="ArrowUp"){e.preventDefault();chooseSearchIndex(searchIndex+(e.key==="ArrowDown"?1:-1))}
    else if(e.key==="Enter"){e.preventDefault();activateSearch(searchIndex)}
  });
  document.addEventListener("keydown",e=>{
    if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==="k"){e.preventDefault();if(searchDialog.open)searchDialog.close();else openSearch()}
    else if((e.ctrlKey||e.metaKey)&&e.key==="Enter"&&!searchDialog.open){e.preventDefault();run()}
    else if(e.key==="Escape"&&searchDialog.open){e.preventDefault();searchDialog.close()}
    else if(e.key==="Escape"&&$("sidebar").classList.contains("open"))closeMenu(true);
  });
  $("menu-toggle").addEventListener("click",()=>{if($("sidebar").classList.contains("open"))closeMenu(true);else openMenu()});
  $("overlay").addEventListener("click",()=>closeMenu(true));
  matchMedia("(min-width:861px)").addEventListener("change",e=>{if(e.matches)closeMenu()});
  if(/Mac|iPhone|iPad/.test(navigator.platform||""))$("search-shortcut").textContent="⌘ K";
  updateScenarioButtons();
  chooseEndpoint("batch",{mark:false});
  selectView("visual");selectLanguage("curl");setNav("overview");
  $("api-key").textContent=CONFIG.demoKey;
})();
