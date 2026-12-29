/* O sandbox não usa credenciais reais e não realiza chamadas de rede. */
const CONFIG = Object.freeze({
  mode: "sandbox",
  demoKey: "sk_test_concil_demo",
  currency: "BRL",
  simulatedDelayMs: 420,
  // Em uma integração real, prefira um BFF/proxy autenticado e token de curta duração.
  apiBaseUrl: "",
  maxRecords: 1000
});
const ENDPOINTS = [
  {id:"batch",method:"POST",path:"/v1/reconciliations/batches",nav:"Enviar lote",name:"Enviar lote de conciliação",hint:"Compare vendas da adquirente com os créditos efetivamente lançados no extrato."},
  {id:"discrepancies",method:"GET",path:"/v1/reconciliations/{batch_id}/discrepancies",nav:"Listar divergências",name:"Listar divergências do lote",hint:"Consulte as diferenças de MDR, valor, data ou referência do lote selecionado."},
  {id:"webhooks",method:"POST",path:"/v1/webhooks/simulate",nav:"Simular webhook",name:"Simular evento de webhook",hint:"Gere um evento de exemplo a partir do último lote; a entrega externa fica desativada."},
  {id:"audit",method:"GET",path:"/v1/accounts/balances/audit",nav:"Auditoria de saldo",name:"Auditar saldo bancário",hint:"Compare saldo previsto e realizado, com período e conta informados nos parâmetros."}
];
const SCENARIOS = {
  "200":{label:"200 OK",name:"100% conciliado",description:"Todos os registros esperados e bancários coincidem.",tone:"good"},
  "206":{label:"206 Partial Content",name:"Divergência de MDR",description:"Taxa observada no cartão superior à taxa pactuada.",tone:"warn"},
  "422":{label:"422 Unprocessable Entity",name:"Arquivo OFX/CNAB inválido",description:"Formato, parâmetros ou conteúdo fora do contrato.",tone:"bad"},
  "401":{label:"401 Unauthorized",name:"Autenticação inválida",description:"Token de teste simulado como inválido ou ausente.",tone:"bad"}
};
const WEBHOOK_EVENTS = [
  {id:"reconciliation.discrepancy_found",title:"Divergência encontrada",scenario:"206"},
  {id:"settlement.confirmed",title:"Liquidação confirmada",scenario:"200"}
];
