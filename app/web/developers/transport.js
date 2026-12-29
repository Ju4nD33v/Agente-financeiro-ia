function createSandboxTransport(){
  return {
    async request(input){
      await new Promise(resolve=>setTimeout(resolve,CONFIG.simulatedDelayMs));
      return ConcilEngine.execute(input);
    }
  };
}
/*
 * Esta função é o ponto de integração. Não é ativada pelo sandbox.
 * Passe uma base HTTPS confiável ou um proxy same-origin e getToken() que
 * devolva um token efêmero do usuário. Nunca coloque chaves privadas no HTML.
 * normalizeResponse permite mapear campos do backend para o formato de visualização.
 */
function normalizeResponse(response,body){
  const rows=Array.isArray(body?.matches)?body.matches:Array.isArray(body?.discrepancies)?body.discrepancies:[];
  const keys=["total_records","matched_records","discrepancy_records","match_rate_pct","expected_cents","actual_cents","difference_cents"];
  const metrics=keys.every(k=>typeof body?.[k]==="number")?Object.fromEntries(keys.map(k=>[k,body[k]])):null;
  return {status:response.status,label:[response.status,response.statusText].filter(Boolean).join(" "),kind:response.ok?"match":"error",body,rows,metrics};
}
function createHttpTransport({baseUrl,getToken,normalize=normalizeResponse}){
  if(typeof baseUrl!=="string"||!baseUrl)throw new Error("Informe a URL base da API.");
  return {
    async request({endpoint,payload,signal}){
      const ep=ENDPOINTS.find(e=>e.id===endpoint);
      if(!ep)throw new Error("Endpoint desconhecido.");
      const token=await getToken?.();
      const headers={Accept:"application/json",...(token?{Authorization:"Bearer "+token}:{})};
      const opts={method:ep.method,headers,signal,credentials:"same-origin"};
      if(ep.method==="POST"){headers["Content-Type"]="application/json";opts.body=JSON.stringify(payload)}
      const response=await fetch(baseUrl.replace(/\/$/,"")+ConcilEngine.requestTarget(endpoint,payload),opts);
      const raw=await response.text();
      let body;
      try{body=JSON.parse(raw)}catch{body={message:raw||"Resposta sem conteúdo."}}
      return normalize(response,body);
    }
  };
}
const transport=createSandboxTransport();
