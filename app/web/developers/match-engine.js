const ConcilEngine = (() => {
  const copy = value => JSON.parse(JSON.stringify(value));
  const isObject = v => v !== null && typeof v === "object" && !Array.isArray(v);
  const validId = v => typeof v === "string" && v.trim().length > 0 && v.trim().length <= 180;
  const cents = v => Number.isSafeInteger(v) && Math.abs(v) <= 1e12;
  const isoDate = v => {
    if (typeof v !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(v)) return false;
    const d = new Date(v + "T00:00:00Z");
    return !Number.isNaN(d.valueOf()) && d.toISOString().slice(0,10) === v;
  };
  const sum = (items, picker) => items.reduce((total,item)=>total+(picker(item) ?? 0),0);
  const pct = value => Math.round(value*100)/100;
  // Multiplicação exata em inteiros (incluindo meio centavo) e devolução segura em Number.
  const mdrFee = (gross,bps) => Number((BigInt(gross)*BigInt(bps)+5000n)/10000n);
  const date = "2026-12-29";
  const batchId = "batch_demo_01";
  const accountId = "acc_demo_001";
  const reasonNames = {
    MDR_DIVERGENCE:"Taxa MDR divergente",AMOUNT_DIVERGENCE:"Valor divergente",DATE_DIVERGENCE:"Data de liquidação divergente",
    MISSING_SETTLEMENT:"Crédito não localizado",DUPLICATE_SETTLEMENT:"Lançamento bancário duplicado",UNEXPECTED_SETTLEMENT:"Crédito sem venda associada"
  };
  function fixture(scenario = "200") {
    const transactions = [
      {id:"txn_pix_001",type:"PIX",reference:"E00000000202612291200DEMO0000001",endToEndId:"E00000000202612291200DEMO0000001",sale_date:date,settlement_date:date,settlement_term:"D+0",gross_cents:129000,mdr_bps:0,fixed_fee_cents:0},
      {id:"txn_credit_002",type:"CREDIT_CARD",reference:"TID_DEMO_782341",tid:"TID_DEMO_782341",nsu:"782341",sale_date:"2026-11-29",settlement_date:date,settlement_term:"D+30",gross_cents:85000,mdr_bps:250,fixed_fee_cents:0},
      {id:"txn_debit_003",type:"DEBIT_CARD",reference:"NSU_DEMO_098425",nsu:"098425",tid:"TID_DEMO_098425",sale_date:"2026-12-28",settlement_date:date,settlement_term:"D+1",gross_cents:24000,mdr_bps:120,fixed_fee_cents:0},
      {id:"txn_boleto_004",type:"BOLETO",reference:"BOLETO_DEMO_392084",nosso_numero:"DEMO392084",sale_date:"2026-12-28",settlement_date:date,settlement_term:"D+1",gross_cents:39000,mdr_bps:0,fixed_fee_cents:250}
    ];
    const entries=transactions.map((t,i)=>({
      id:"bank_demo_"+String(i+1).padStart(3,"0"),reference:t.reference,
      credit_cents:t.gross_cents-mdrFee(t.gross_cents,t.mdr_bps)-t.fixed_fee_cents,
      settlement_date:t.settlement_date,
      ...(t.type.endsWith("_CARD")?{mdr_bps:t.mdr_bps}:{}),
      description:"CRÉDITO "+t.type+" DEMO"
    }));
    if(scenario==="206"){entries[1].mdr_bps=275;entries[1].credit_cents=82662}
    return {batch_id:batchId,account_id:accountId,currency:"BRL",transactions,statement:{format:scenario==="422"?"INVALID_OFX":"OFX",entries}};
  }
  function payloadFor(endpoint,scenario="200",eventId){
    if(endpoint==="batch")return fixture(scenario);
    if(endpoint==="discrepancies")return {batch_id:batchId,type:scenario==="422"?"invalid_filter":"all"};
    if(endpoint==="webhooks")return {batch_id:batchId,event:scenario==="422"?"invalid_event":eventId||(scenario==="206"?"reconciliation.discrepancy_found":"settlement.confirmed")};
    if(endpoint==="audit")return {account_id:accountId,from:scenario==="422"?"2026-99-99":"2026-12-01",to:"2026-12-31",opening_balance_cents:150000};
    throw new Error("Endpoint desconhecido");
  }
  function validate(payload){
    if(!isObject(payload))throw new Error("O payload precisa ser um objeto JSON.");
    if(!validId(payload.batch_id) || !validId(payload.account_id) || payload.currency!=="BRL")throw new Error("Informe batch_id, account_id e currency igual a BRL.");
    if(!isObject(payload.statement) || !["OFX","CNAB"].includes(payload.statement.format))throw new Error("Arquivo OFX/CNAB inválido: use statement.format igual a OFX ou CNAB e uma lista entries normalizada.");
    const ts=payload.transactions,bs=payload.statement.entries;
    if(!Array.isArray(ts)||ts.length===0||!Array.isArray(bs)||ts.length>CONFIG.maxRecords||bs.length>CONFIG.maxRecords)throw new Error("Informe pelo menos uma venda e listas de até "+CONFIG.maxRecords+" registros.");
    const refs=new Set(),ids=new Set(),bankIds=new Set();
    for(const [i,t] of ts.entries()){
      if(!isObject(t)||!validId(t.id)||!validId(t.reference)||!["PIX","CREDIT_CARD","DEBIT_CARD","BOLETO"].includes(t.type)||!cents(t.gross_cents)||t.gross_cents<0||!Number.isInteger(t.mdr_bps)||t.mdr_bps<0||t.mdr_bps>10000||!cents(t.fixed_fee_cents)||t.fixed_fee_cents<0||!isoDate(t.sale_date)||!isoDate(t.settlement_date)||t.settlement_date<t.sale_date||!validId(t.settlement_term))
        throw new Error("Venda "+(i+1)+": verifique IDs, tipo, valores inteiros em centavos, MDR em bps e datas ISO.");
      if(t.gross_cents-mdrFee(t.gross_cents,t.mdr_bps)-t.fixed_fee_cents<0)throw new Error("Venda "+(i+1)+": taxas excedem o valor bruto.");
      if(refs.has(t.reference)||ids.has(t.id))throw new Error("Venda "+(i+1)+": ID ou referência repetida no lote.");
      refs.add(t.reference);ids.add(t.id);
    }
    for(const [i,b] of bs.entries()){
      if(!isObject(b)||!validId(b.id)||!validId(b.reference)||!cents(b.credit_cents)||b.credit_cents<0||!isoDate(b.settlement_date)||(b.mdr_bps!==undefined&&(!Number.isInteger(b.mdr_bps)||b.mdr_bps<0||b.mdr_bps>10000)))throw new Error("Lançamento "+(i+1)+": verifique referência, data e crédito em centavos.");
      if(bankIds.has(b.id))throw new Error("Lançamento "+(i+1)+": ID bancário repetido.");
      bankIds.add(b.id);
    }
  }
  function compute(payload){
    validate(payload);
    const used=new Set(),index=new Map();
    for(const b of payload.statement.entries){if(!index.has(b.reference))index.set(b.reference,[]);index.get(b.reference).push(b)}
    const rows=payload.transactions.map(t=>{
      const fee=mdrFee(t.gross_cents,t.mdr_bps)+t.fixed_fee_cents;
      const expected=t.gross_cents-fee;
      const candidates=index.get(t.reference)||[];
      // Emparelhamento determinístico por referência única. Para duplicados, o primeiro
      // crédito é mostrado com aviso; os restantes aparecem como registros excedentes.
      const bank=candidates[0]||null;
      if(bank)used.add(bank.id);
      const difference=bank?bank.credit_cents-expected:null;
      const reasons=[];
      if(!bank)reasons.push("MISSING_SETTLEMENT");
      else {
        if(candidates.length>1)reasons.push("DUPLICATE_SETTLEMENT");
        if(bank.mdr_bps!==undefined && bank.mdr_bps!==t.mdr_bps)reasons.push("MDR_DIVERGENCE");
        const explainedNet=bank.mdr_bps===undefined?expected:t.gross_cents-mdrFee(t.gross_cents,bank.mdr_bps)-t.fixed_fee_cents;
        if(bank.credit_cents!==explainedNet)reasons.push("AMOUNT_DIVERGENCE");
        if(bank.settlement_date!==t.settlement_date)reasons.push("DATE_DIVERGENCE");
      }
      return {id:t.id,type:t.type,reference:t.reference,status:reasons.length?"discrepancy":"matched",
        ...(t.nsu?{nsu:t.nsu}:{}),...(t.tid?{tid:t.tid}:{}),...(t.endToEndId?{endToEndId:t.endToEndId}:{}),
        expected:{gross_cents:t.gross_cents,net_cents:expected,mdr_bps:t.mdr_bps,fixed_fee_cents:t.fixed_fee_cents,settlement_date:t.settlement_date,settlement_term:t.settlement_term},
        actual:bank?{bank_entry_id:bank.id,credit_cents:bank.credit_cents,settlement_date:bank.settlement_date,mdr_bps:bank.mdr_bps??null}:null,
        difference_cents:difference,reasons};
    });
    for(const b of payload.statement.entries)if(!used.has(b.id))rows.push({
      id:b.id,type:"BANK_CREDIT",reference:b.reference,status:"discrepancy",expected:null,
      actual:{bank_entry_id:b.id,credit_cents:b.credit_cents,settlement_date:b.settlement_date,mdr_bps:b.mdr_bps??null},
      difference_cents:b.credit_cents,reasons:["UNEXPECTED_SETTLEMENT"]
    });
    const matched=rows.filter(r=>r.status==="matched").length;
    const expected=sum(payload.transactions,t=>t.gross_cents-mdrFee(t.gross_cents,t.mdr_bps)-t.fixed_fee_cents);
    const actual=sum(payload.statement.entries,b=>b.credit_cents);
    const metrics={total_records:rows.length,matched_records:matched,discrepancy_records:rows.length-matched,match_rate_pct:pct(100*matched/rows.length),expected_cents:expected,actual_cents:actual,difference_cents:actual-expected};
    return {batch_id:payload.batch_id,account_id:payload.account_id,currency:"BRL",rows,metrics};
  }
  const codeLabel={200:"200 OK",206:"206 Partial Content",401:"401 Unauthorized",422:"422 Unprocessable Entity",404:"404 Not Found"};
  const error=(status,code,message,details={})=>({status,label:codeLabel[status]||String(status),kind:"error",body:{error:{code,message,...details}},rows:[],metrics:null});
  function success(report,body,rows=report.rows,kind="match",extras={}){
    const status=report.metrics.discrepancy_records?206:200;
    return {status,label:codeLabel[status],kind,body,metrics:report.metrics,rows,...extras};
  }
  function execute({endpoint,scenario,payload,batchContext}) {
    if(scenario==="401")return error(401,"UNAUTHORIZED","Token de demonstração simulado como inválido.",{hint:"Em produção, verifique o cabeçalho Authorization: Bearer <token>."});
    try{
      if(!isObject(payload))throw new Error("O payload precisa ser um objeto JSON.");
      if(endpoint==="batch"){
        const report=compute(payload);
        return success(report,{batch_id:report.batch_id,status:report.metrics.discrepancy_records?"partial":"reconciled",currency:"BRL",...report.metrics,matches:report.rows},report.rows,"match",{report,sourcePayload:copy(payload)});
      }
      const source=batchContext||fixture(scenario==="206"?"206":"200");
      const report=compute(source);
      if(endpoint==="discrepancies"){
        if(!validId(payload.batch_id))throw new Error("Informe o batch_id na URL.");
        if(!["all","mdr","amount","date","missing"].includes(payload.type))throw new Error("Filtro type inválido. Use all, mdr, amount, date ou missing.");
        if(payload.batch_id!==report.batch_id)return error(404,"BATCH_NOT_FOUND","O lote informado não foi encontrado no sandbox.",{batch_id:payload.batch_id});
        const filter={mdr:"MDR_DIVERGENCE",amount:"AMOUNT_DIVERGENCE",date:"DATE_DIVERGENCE",missing:"MISSING_SETTLEMENT"};
        const rows=report.rows.filter(r=>r.status==="discrepancy"&&(payload.type==="all"||r.reasons.includes(filter[payload.type])));
        return success(report,{batch_id:report.batch_id,currency:"BRL",total_discrepancies:report.metrics.discrepancy_records,filtered_count:rows.length,type:payload.type,discrepancies:rows},rows,"discrepancies",{report});
      }
      if(endpoint==="webhooks"){
        if(!validId(payload.batch_id)||!WEBHOOK_EVENTS.some(e=>e.id===payload.event))throw new Error("Evento inválido. Escolha reconciliation.discrepancy_found ou settlement.confirmed.");
        if(payload.batch_id!==report.batch_id)return error(404,"BATCH_NOT_FOUND","O lote informado não foi encontrado no sandbox.");
        const selected=report.rows.filter(r=>payload.event==="settlement.confirmed"?r.status==="matched":r.status==="discrepancy");
        if(!selected.length)throw new Error("O lote não contém um registro compatível com esse evento. Selecione um cenário adequado.");
        const row=selected[0];
        const body={id:"evt_demo_"+payload.event.split(".")[0]+"_"+row.id,type:payload.event,created_at:"2026-12-29T12:00:00Z",simulation:true,delivery:{attempted:false,status:"not_sent"},data:{batch_id:report.batch_id,currency:"BRL",record:row}};
        return success(report,body,[row],"event",{report,event:payload.event});
      }
      if(endpoint==="audit"){
        if(!validId(payload.account_id)||!isoDate(payload.from)||!isoDate(payload.to)||payload.from>payload.to||!cents(payload.opening_balance_cents))throw new Error("Informe uma conta, datas ISO válidas (from ≤ to) e saldo inicial em centavos inteiros.");
        if(payload.account_id!==report.account_id)return error(404,"ACCOUNT_NOT_FOUND","A conta informada não está disponível no sandbox.");
        const inRange=d=>d>=payload.from&&d<=payload.to;
        const expectedTransactions=source.transactions.filter(t=>inRange(t.settlement_date));
        const actualEntries=source.statement.entries.filter(t=>inRange(t.settlement_date));
        const expected=sum(expectedTransactions,t=>t.gross_cents-mdrFee(t.gross_cents,t.mdr_bps)-t.fixed_fee_cents);
        const actual=sum(actualEntries,t=>t.credit_cents);
        const rows=report.rows.filter(r=>(r.expected&&inRange(r.expected.settlement_date))||(r.actual&&inRange(r.actual.settlement_date)));
        const matched=rows.filter(r=>r.status==="matched").length;
        const actualBalance=payload.opening_balance_cents+actual,expectedBalance=payload.opening_balance_cents+expected;
        const auditReport={...report,rows,metrics:{total_records:rows.length,matched_records:matched,discrepancy_records:rows.length-matched,match_rate_pct:rows.length?pct(matched*100/rows.length):null,expected_cents:expected,actual_cents:actual,difference_cents:actual-expected}};
        const audit={account_id:report.account_id,from:payload.from,to:payload.to,currency:"BRL",opening_balance_cents:payload.opening_balance_cents,expected_balance_cents:expectedBalance,actual_balance_cents:actualBalance,difference_cents:actualBalance-expectedBalance,expected_credits_cents:expected,actual_credits_cents:actual,...(rows.length?{matched_records:matched,discrepancy_records:rows.length-matched}:{matched_records:0,discrepancy_records:0})};
        return success(auditReport,audit,rows,"audit",{report:auditReport,audit});
      }
      return error(404,"ENDPOINT_NOT_FOUND","Endpoint desconhecido.");
    }catch(e){return error(422,"VALIDATION_ERROR",e instanceof Error?e.message:"Payload inválido.")}
  }
  // O endpoint GET utiliza parâmetros de URL, nunca um body.
  function requestTarget(endpoint,payload) {
    const ep=ENDPOINTS.find(e=>e.id===endpoint);
    if(!ep)return "/v1";
    const p=isObject(payload)?payload:{};
    if(endpoint==="discrepancies"){
      const id=encodeURIComponent(String(p.batch_id??"{batch_id}"));
      const q=new URLSearchParams({type:String(p.type??"all")});
      return "/v1/reconciliations/"+id+"/discrepancies?"+q;
    }
    if(endpoint==="audit"){
      const q=new URLSearchParams();
      for(const key of ["account_id","from","to","opening_balance_cents"])if(p[key]!==undefined)q.set(key,String(p[key]));
      return ep.path+(q.size?"?"+q:"");
    }
    return ep.path;
  }
  return {fixture,payloadFor,compute,execute,error,requestTarget,reasonNames,copy};
})();
