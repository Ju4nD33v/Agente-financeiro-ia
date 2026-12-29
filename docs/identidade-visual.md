# Identidade visual unificada — Concilia IA

A interface existente foi mantida em HTML/CSS/JS, sem adicionar dependências ou alterar contratos de API, permissões, tabelas do banco ou regras financeiras.

## Áreas

- **Empresas:** painel de operações, caixa, conciliação, documentos e ações rápidas; contexto da empresa ativa explícito.
- **Escritórios:** carteira de clientes destacada na navegação, seleção de empresa e quantidade de empresas acessíveis da organização ativa. Os indicadores continuam **por empresa selecionada**, não são consolidados da carteira. A API mantém as permissões.
- **Desenvolvedores:** `/app/developers/`, acessível pelo menu e com retorno ao painel. É documentação interativa demonstrativa, separada do motor real. O portal não obtém nem envia dados financeiros reais, não lê os tokens da aplicação e não entrega webhooks. Os endpoints `/v1/...` e a chave demo são ilustrativos. 206 é uma convenção do cenário de teste, não uma recomendação de contrato HTTP.

## Design system e arquitetura

- `app/web/theme.css`: fonte, cores, contraste, foco, tokens compartilhados.
- `app/web/styles.css`: layout, autenticação, navegação, indicadores, estados de documentos e formulários, tabelas, gráficos, modais, responsividade e animações.
- `app/web/app.js`: componentes existentes, contexto visual de organização e navegação. A API continua a fornecer os dados reais.
- `app/web/developers/`: CSS, HTML e scripts externos (configuração, motor simulado, transporte, gerador de exemplos e UI). O sandbox calcula os valores em centavos inteiros e não usa rede; a política de segurança CSP permanece sem liberação de scripts inline ou conexões externas.

A marca existente foi reutilizada em ambos os contextos. A paleta institucional usa fundo #090B10, superfície #11151F, ação #10B981, verde claro para confirmação, âmbar para revisão e vermelho claro para falha. A identidade azul-violeta do símbolo permanece. O contraste dos pares principais de texto e estado foi verificado; não se trata de uma certificação WCAG completa. Animações usam transform/opacity e são desativadas conforme prefers-reduced-motion.

## Testar localmente

Use o servidor isolado e o PostgreSQL descartável descritos em [auditoria-ux.md](auditoria-ux.md), na porta 8011, com migrações e um usuário restrito; nunca a base real. Execute:

```bash
node tests/browser/developers-engine.cjs
node tests/browser/identity.cjs
node tests/browser/ux.cjs
```

Os testes de navegador usam Playwright/Chrome; `BROWSER_EXECUTABLE` admite um binário de Chromium previamente instalado, em ambiente de testes isolado. `UX_SCREENSHOTS` é opcional. O novo teste cobre os dois perfis, o link para o playground, a simulação de MDR, busca, Escape, responsividade em 320/375/768/1440 px e retorno à aplicação. O roteiro existente cobre upload, criação de empresas e contas, batimento manual, financeiro e as telas do produto.

## Integração futura do portal

O adaptador `createHttpTransport` em `app/web/developers/transport.js` fica inativo. Para conectar a API real, primeiro defina o contrato, autenticação e mapeamento de respostas reais, e substitua o adaptador de sandbox por um proxy/BFF autenticado. Não coloque chaves privadas no browser. As variáveis `CONCIL_API_URL` e `CONCIL_API_KEY` dos exemplos em cURL, Node/TS, Python e PHP são variáveis do ambiente servidor da integração, não do navegador.
