// Execute com Node.js >= 18: node tests/engine.test.cjs
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const {spawnSync} = require('node:child_process');
const portal=path.join(__dirname,"../../app/web/developers");
const scripts=Object.fromEntries(["config","match-engine","transport","snippet-engine","ui"].map(id=>[id,fs.readFileSync(path.join(portal,id+".js"),"utf8")]));
for (const [id,script] of Object.entries(scripts)) new vm.Script(script,{filename:id+'.js'});
const context = vm.createContext({URLSearchParams,setTimeout});
vm.runInContext(['config','match-engine','transport','snippet-engine'].map(id=>scripts[id]).join('\n')+'\nglobalThis.exports={ConcilEngine,SnippetEngine,createSandboxTransport,createHttpTransport};',context);
const {ConcilEngine:E,SnippetEngine:S,createSandboxTransport,createHttpTransport}=context.exports;
let passed=0;
async function test(name,fn){await fn();passed++;console.log('✓ '+name)}
const run=(endpoint,scenario,payload=E.payloadFor(endpoint,scenario),batchContext)=>E.execute({endpoint,scenario,payload,batchContext});
const own=x=>JSON.parse(JSON.stringify(x));

(async()=>{
  await test('200: PIX, cartão crédito/débito, boleto; valores líquidos inteiros',()=>{
    const r=run('batch','200');
    assert.equal(r.status,200);assert.equal(r.metrics.match_rate_pct,100);
    assert.equal(r.metrics.expected_cents,274337);assert.equal(r.metrics.actual_cents,274337);
    assert.deepEqual(own(r.rows.map(x=>x.expected.net_cents)),[129000,82875,23712,38750]);
  });
  await test('206: MDR de 2,50% para 2,75%, diferença de 213 centavos; match de 75%',()=>{
    const r=run('batch','206');
    assert.equal(r.status,206);assert.equal(r.metrics.match_rate_pct,75);
    assert.equal(r.metrics.difference_cents,-213);assert.equal(r.rows[1].difference_cents,-213);
    assert.deepEqual(own(r.rows[1].reasons),['MDR_DIVERGENCE']);
  });
  await test('Alteração de um centavo computada, sem forçar 200 escolhido',()=>{
    const p=E.fixture();p.statement.entries[0].credit_cents--;
    const r=run('batch','200',p);
    assert.equal(r.status,206);assert.equal(r.metrics.difference_cents,-1);
    assert.ok(r.rows[0].reasons.includes('AMOUNT_DIVERGENCE'));
  });
  await test('MDR divergente e diferença de valor residual coexistem',()=>{
    const p=E.fixture('206');p.statement.entries[1].credit_cents--;
    const r=run('batch','206',p);
    assert.deepEqual(own(r.rows[1].reasons),['MDR_DIVERGENCE','AMOUNT_DIVERGENCE']);
  });
  await test('Data divergente',()=>{
    const p=E.fixture();p.statement.entries[0].settlement_date='2026-12-30';
    assert.ok(run('batch','200',p).rows[0].reasons.includes('DATE_DIVERGENCE'));
  });
  await test('Crédito ausente, excedente e duplicado',()=>{
    const p=E.fixture();p.statement.entries.splice(0,1);
    p.statement.entries.push({...p.statement.entries[0],id:'bank-extra'});
    p.statement.entries.push({...p.statement.entries[1],id:'bank-unexpected',reference:'REF-DESCONHECIDA'});
    const r=run('batch','200',p);
    assert.equal(r.status,206);assert.ok(r.rows[0].reasons.includes('MISSING_SETTLEMENT'));
    assert.ok(r.rows[1].reasons.includes('DUPLICATE_SETTLEMENT'));
    assert.equal(r.rows.filter(x=>x.reasons.includes('UNEXPECTED_SETTLEMENT')).length,2);
  });
  await test('422: formatos OFX/CNAB inválidos e campos inválidos',()=>{
    assert.equal(run('batch','422').status,422);
    const p=E.fixture();p.transactions[0].settlement_date='2026-02-30';
    assert.equal(run('batch','200',p).status,422);
    p.transactions[0].settlement_date='2026-12-29';p.transactions[0].gross_cents=1.5;
    assert.equal(run('batch','200',p).status,422);
    p.transactions[0].gross_cents=129000;p.statement.format='CNAB';
    assert.equal(run('batch','200',p).status,200);
  });
  await test('401: token de demonstração inválido em todos os endpoints',()=>{
    for(const endpoint of ['batch','discrepancies','webhooks','audit']) assert.equal(run(endpoint,'401').status,401);
  });
  await test('GET divergências por MDR e por valor; batch desconhecido',()=>{
    const p={batch_id:'batch_demo_01',type:'mdr'};
    assert.equal(run('discrepancies','206',p).body.filtered_count,1);
    assert.equal(run('discrepancies','206',{...p,type:'amount'}).body.filtered_count,0);
    assert.equal(run('discrepancies','206',{...p,batch_id:'x'}).status,404);
    assert.equal(run('discrepancies','422').status,422);
  });
  await test('Webhook de divergência e liquidação; entrega inativa',()=>{
    const a=run('webhooks','206'),b=run('webhooks','200');
    assert.equal(a.body.type,'reconciliation.discrepancy_found');
    assert.equal(b.body.type,'settlement.confirmed');assert.equal(a.body.delivery.attempted,false);
    assert.equal(run('webhooks','422').status,422);
  });
  await test('GET auditoria: previsto R$ 4.243,37 e realizado R$ 4.241,24',()=>{
    const r=run('audit','206');
    assert.equal(r.body.expected_balance_cents,424337);
    assert.equal(r.body.actual_balance_cents,424124);
    assert.equal(r.body.difference_cents,-213);assert.equal(run('audit','422').status,422);
    const empty=run('audit','200',{...E.payloadFor('audit'),from:'2026-01-01',to:'2026-01-31'});
    assert.equal(empty.body.expected_balance_cents,150000);
    assert.equal(empty.metrics.match_rate_pct,null);
  });
  await test('Lote customizado mantém dados e IDs para consultas seguintes',()=>{
    const p=E.fixture();p.batch_id='meu_lote';p.account_id='minha_conta';p.statement.entries[0].credit_cents--;
    assert.equal(run('discrepancies','200',{batch_id:p.batch_id,type:'all'},p).body.filtered_count,1);
    assert.equal(run('audit','200',{...E.payloadFor('audit'),account_id:p.account_id},p).body.difference_cents,-1);
  });
  await test('Snippets reativos e sem body para GET; sintaxe Node e cURL',()=>{
    for (const endpoint of ['batch','discrepancies','webhooks','audit']) {
      const p=E.payloadFor(endpoint),get=['discrepancies','audit'].includes(endpoint);
      for (const lang of ['curl','node','python','php']){
        const sample=S.generate(lang,endpoint,p);
        assert.ok(sample.includes('CONCIL_API_URL')&&sample.includes('CONCIL_API_KEY'));
        assert.ok(sample.includes(E.requestTarget(endpoint,p)));
        if(get)assert.ok(!['--data-raw','body: JSON.stringify','json=payload','CURLOPT_POSTFIELDS'].some(t=>sample.includes(t)));
      }
      const js=spawnSync(process.execPath,['--input-type=module','--check'],{input:S.generate('node',endpoint,p),encoding:'utf8'});
      assert.equal(js.status,0,js.stderr);
      const shell=spawnSync('bash',['-n'],{input:S.generate('curl',endpoint,p),encoding:'utf8'});
      assert.equal(shell.status,0,shell.stderr);
      const python=spawnSync('python3',['-c','import sys; compile(sys.stdin.read(), "<snippet>", "exec")'],{input:S.generate('python',endpoint,p),encoding:'utf8'});
      if(!python.error)assert.equal(python.status,0,python.stderr);
      const php=spawnSync('php',['-l'],{input:S.generate('php',endpoint,p),encoding:'utf8'});
      if(!php.error)assert.equal(php.status,0,php.stderr);
    }
  });
  await test('cURL preserva apóstrofos e URL completa em um mesmo argumento',()=>{
    const p=E.fixture();p.statement.entries[0].description="PIX d'Art";
    const program='curl(){ printf "%s\\0" "$@"; };\nexport CONCIL_API_URL=https://demo.invalid; export CONCIL_API_KEY=demo;\n'+S.generate('curl','batch',p);
    const cmd=spawnSync('bash',['-c',program],{encoding:'utf8'});
    assert.equal(cmd.status,0,cmd.stderr);
    const args=cmd.stdout.split('\0');assert.ok(args.includes('https://demo.invalid/v1/reconciliations/batches'));
    assert.equal(JSON.parse(args[args.indexOf('--data-raw')+1]).statement.entries[0].description,"PIX d'Art");
  });
  await test('Transporte real: GET query, POST JSON e Bearer efêmero com fetch simulado',async()=>{
    const log=[];
    context.fetch=async(url,opts)=>{log.push({url,opts});return {status:200,statusText:'OK',ok:true,text:async()=>JSON.stringify({hello:'demo'})}};
    const transport=createHttpTransport({baseUrl:'https://api.demo.invalid/',getToken:async()=> 'ephemeral'});
    await transport.request({endpoint:'audit',payload:E.payloadFor('audit')});
    assert.match(log[0].url,/\/v1\/accounts\/balances\/audit\?account_id=acc_demo_001/);
    assert.equal(log[0].opts.body,undefined);assert.equal(log[0].opts.headers.Authorization,'Bearer ephemeral');
    await transport.request({endpoint:'batch',payload:E.fixture()});
    assert.equal(log[1].opts.method,'POST');assert.equal(log[1].opts.headers['Content-Type'],'application/json');
    assert.equal(JSON.parse(log[1].opts.body).currency,'BRL');
  });
  await test('Transporte sandbox executa sem rede',async()=>{
    context.fetch=()=>{throw new Error('A simulação não deve acessar rede')};
    const r=await createSandboxTransport().request({endpoint:'batch',scenario:'200',payload:E.fixture()});
    assert.equal(r.status,200);
  });
  console.log('\n'+passed+' testes passaram.');
})().catch(e=>{console.error(e);process.exitCode=1});
