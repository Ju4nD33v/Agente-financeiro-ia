const SnippetEngine = (() => {
  const shellQuote=s=>"'"+String(s).replace(/'/g,"'\\''")+"'";
  function generate(lang,endpoint,payload){
    const ep=ENDPOINTS.find(e=>e.id===endpoint);
    const target=ConcilEngine.requestTarget(endpoint,payload);
    const post=ep.method==="POST";
    const json=JSON.stringify(payload,null,2);
    if(lang==="curl"){
      const lines=['curl --request '+ep.method+' \\', '  "${CONCIL_API_URL%/}"'+shellQuote(target)+' \\', '  --header "Authorization: Bearer $CONCIL_API_KEY" \\', '  --header "Accept: application/json"'+(post?' \\':'')];
      if(post)lines.push('  --header "Content-Type: application/json" \\', '  --data-raw '+shellQuote(json));
      return lines.join("\n");
    }
    if(lang==="node")return [
      '// Node.js 18+ / TypeScript (ESM)',
      'const baseUrl = process.env.CONCIL_API_URL;',
      'const apiKey = process.env.CONCIL_API_KEY;',
      'if (!baseUrl || !apiKey) throw new Error("Configure a API");',
      '',
      ...(post?['const payload = '+json+';','']:[]),
      'const response = await fetch(',
      '  baseUrl.replace(/\\/$/, "") + '+JSON.stringify(target)+',',
      '  {',
      '    method: '+JSON.stringify(ep.method)+',',
      '    headers: {',
      '      Authorization: "Bearer " + apiKey,',
      '      Accept: "application/json",',
      ...(post?['      "Content-Type": "application/json",']:[]),
      '    },',
      ...(post?['    body: JSON.stringify(payload),']:[]),
      '  }',
      ');',
      'const result = await response.json();',
      'console.log(response.status, result);',
      'if (!response.ok) throw new Error("HTTP " + response.status);'
    ].join("\n");
    if(lang==="python")return [
      '# pip install requests',
      'import os',
      'import requests',
      ...(post?['import json']:[]),
      '',
      'base_url = os.environ["CONCIL_API_URL"].rstrip("/")',
      'api_key = os.environ["CONCIL_API_KEY"]',
      '',
      ...(post?['payload = json.loads('+JSON.stringify(json)+')','']:[]),
      'response = requests.request(',
      '    '+JSON.stringify(ep.method)+',',
      '    base_url + '+JSON.stringify(target)+',',
      '    headers={"Authorization": f"Bearer {api_key}",',
      '             "Accept": "application/json"},',
      ...(post?['    json=payload,']:[]),
      '    timeout=30,',
      ')',
      'print(response.status_code, response.json())',
      'response.raise_for_status()'
    ].join("\n");
    if(lang==="php")return [
      '<?php',
      '$base = getenv("CONCIL_API_URL");',
      '$key = getenv("CONCIL_API_KEY");',
      'if (!$base || !$key) { throw new RuntimeException("Configure a API"); }',
      '',
      ...(post?['$payload = <<<\'JSON\'',json,'JSON;','']:[]),
      '$ch = curl_init(rtrim($base, "/") . '+JSON.stringify(target)+');',
      'curl_setopt_array($ch, [',
      '    CURLOPT_CUSTOMREQUEST => '+JSON.stringify(ep.method)+',',
      '    CURLOPT_RETURNTRANSFER => true,',
      '    CURLOPT_TIMEOUT => 30,',
      '    CURLOPT_HTTPHEADER => [',
      '        "Authorization: Bearer " . $key,',
      '        "Accept: application/json",',
      ...(post?['        "Content-Type: application/json",']:[]),
      '    ],',
      ...(post?['    CURLOPT_POSTFIELDS => $payload,']:[]),
      ']);',
      '$result = curl_exec($ch);',
      'if ($result === false) { throw new RuntimeException(curl_error($ch)); }',
      '$status = curl_getinfo($ch, CURLINFO_HTTP_CODE);',
      'curl_close($ch);',
      'echo $status . PHP_EOL . $result;'
    ].join("\n");
    return "";
  }
  return {generate};
})();
