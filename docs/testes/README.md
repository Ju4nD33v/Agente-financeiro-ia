# Auditoria da Concilia IA — 29/12/2026

## Resumo e rastreabilidade

Ambiente isolado: Python 3.13, FastAPI, PostgreSQL 16, migrations reais, usuário restrito com RLS, arquivos descartáveis, Chromium headless e Playwright. Sem clientes, cobranças, chaves ou documentos reais; IA e serviços externos simulados/mocados. Os 5xx nos casos de falhas controladas são esperados, não falhas inesperadas.

| Execução | Resultado observado |
|---|---|
| Inicial | 623/623 aprovados (198,88 s) |
| Ampliada | 630/631 aprovados (222,17 s): 1 cenário novo inválido |
| Reprodução | 1 falha reproduzida: payload inválido gerava 422, teste esperava 404 |
| Reteste corrigido | 1/1 aprovado: testa 422 para nome inválido e 404 para acesso cruzado com payload válido |
| Consolidado da execução ampliada + reteste | 631 casos distintos aprovados; nenhum caso pendente. Não equivale a uma única execução integral verde da revisão final. |

**107 de 107 operações OpenAPI com resposta 2xx observada**, 93 caminhos únicos, distribuídos em 48 GET, 48 POST, 8 PATCH e 3 DELETE. 97 operações observaram 401 e as 93 rotas responderam 405 ao método TRACE não permitido. 102 operações tiveram algum 4xx/5xx observado. A presença de sucesso não implica cobertura de cada condição, combinação ou ataque possível.

### Histórico completo pesquisável

- [Casos Python — primeira execução, ampliada, reprodução e reteste](casos-python.csv): IDs, nomes, resultados e duração em segundos; campos vazios significam que o caso não foi executado naquela etapa.
- [Operações HTTP — vínculo com cada teste](operacoes-http.csv): método, rota parametrizada, status observado, IDs dos casos e execução. Inclui HTTP não documentado, como TRACE. Consulte IDs no CSV anterior.
- [Metadados das execuções](execucoes-python.json).
- [Histórico dos 11 cenários de usabilidade em Chromium](usabilidade.json).

## Correções encontradas e implementadas

| Área | Problema | Alteração |
|---|---|---|
| Conferência de documentos | A interface consultava nomes errados para transações e notas pendentes, e descartava extração tentando remover elemento inexistente | Pré-preenchimento a partir dos campos reais e fechamento correto do diálogo |
| Permissões | Algumas ações de escrita eram mostradas a perfis sem permissão | Interface adaptada ao perfil, com verificação também na API |
| Integrações CBS | Resultado sandbox podia ser confundido com dado real | Identificação visível de dados/guia simulados; tratamento de falha em ações |
| Assistente | Sugestão de taxa mensal não acionava ferramenta de consulta | Mesma lógica de taxa do dashboard, baseada em transações reais; sugestão fiscal suportada |
| Validação HTTP | Erro Pydantic podia ecoar campos sensíveis | Resposta 422 limita os dados a localização, mensagem e tipo de erro |
| Cabeçalhos | Respostas de erro genérico e preflight não tinham todos os cabeçalhos de segurança | Ordem dos middlewares revista e teste de regressão |
| Cadastro/convites | Faltava aceite contratual obrigatório e evidência | Checkbox + diálogo, validação de versão no servidor e registro de auditoria; minuta não comercial sem aprovação |
| Teste financeiro | Nome de 1 caractere não era um payload válido para validar isolamento | Teste corrigido para verificar separadamente 422 e 404, com reteste aprovado |

## Matriz HTTP (execução ampliada + reteste)

Cada linha é uma operação realmente declarada pelo backend em OpenAPI. Os códigos 206 do playground e suas rotas /v1 exemplificativas não são confundidos com os endpoints reais. O inventário é reproduzível pelo plugin `tests.http_audit`.

| Método | Endpoint | 2xx observados | Outros status observados |
|---|---|---|---|
| `DELETE` | `/auth/sessions/{session_id}` | 204 | 401 |
| `DELETE` | `/documents/{document_id}` | 204 | 401, 403, 404, 409 |
| `DELETE` | `/tenants/{tenant_id}/members/{membership_id}` | 204 | 401, 403, 409 |
| `GET` | `/ai-agent/capabilities` | 200 | 401, 402, 403 |
| `GET` | `/ai-agent/conversations` | 200 | 401 |
| `GET` | `/ai-agent/conversations/{conversation_id}` | 200 | 401, 404 |
| `GET` | `/auth/me` | 200 | 401 |
| `GET` | `/auth/sessions` | 200 | 401 |
| `GET` | `/bank-accounts/` | 200 | 401, 404 |
| `GET` | `/bank-accounts/{bank_account_id}` | 200 | 401, 404 |
| `GET` | `/billing/plans` | 200 | — |
| `GET` | `/billing/tenants/{tenant_id}/subscription` | 200 | 401 |
| `GET` | `/companies/` | 200 | 401 |
| `GET` | `/companies/{company_id}` | 200 | 401, 404 |
| `GET` | `/dashboard` | 200 | 401 |
| `GET` | `/documents/` | 200 | 401, 404 |
| `GET` | `/documents/{document_id}` | 200 | 401, 404 |
| `GET` | `/documents/{document_id}/download` | 200 | 401, 404 |
| `GET` | `/documents/{document_id}/extraction` | 200 | 401 |
| `GET` | `/documents/{document_id}/processing-runs` | 200 | 401, 404 |
| `GET` | `/financial/counterparties` | 200 | 401 |
| `GET` | `/financial/entries` | 200 | 401 |
| `GET` | `/financial/entries/{entry_id}` | 200 | 401, 404 |
| `GET` | `/financial/recurring-expenses` | 200 | 401 |
| `GET` | `/financial/settlements` | 200 | 401 |
| `GET` | `/financial/summary` | 200 | 401 |
| `GET` | `/financial/upcoming` | 200 | 401 |
| `GET` | `/fiscal/documents` | 200 | 401 |
| `GET` | `/fiscal/documents/{fiscal_document_id}` | 200 | 401, 404 |
| `GET` | `/fiscal/findings` | 200 | 401, 402, 403 |
| `GET` | `/fiscal/reconciliations` | 200 | 401 |
| `GET` | `/health` | 200 | — |
| `GET` | `/health/ready` | 200 | 503 |
| `GET` | `/integrations` | 200 | 401 |
| `GET` | `/integrations/providers` | 200 | 401 |
| `GET` | `/integrations/{integration_id}` | 200 | 401, 404 |
| `GET` | `/integrations/{integration_id}/logs` | 200 | 401 |
| `GET` | `/legal/terms` | 200 | — |
| `GET` | `/reconciliations/` | 200 | 401, 422 |
| `GET` | `/reconciliations/open-items` | 200 | 401 |
| `GET` | `/reconciliations/{reconciliation_id}` | 200 | 401, 404 |
| `GET` | `/reconciliations/{reconciliation_id}/matches` | 200 | 401, 404 |
| `GET` | `/reports` | 200 | 401 |
| `GET` | `/reports/{report_key}` | 200 | 401, 403, 404, 422 |
| `GET` | `/tax/cbs/summary` | 200 | 401, 403 |
| `GET` | `/tax/records` | 200 | 401 |
| `GET` | `/tenants/{tenant_id}/audit-logs` | 200 | 401, 403, 404, 422 |
| `GET` | `/tenants/{tenant_id}/invitations` | 200 | 401 |
| `GET` | `/tenants/{tenant_id}/members` | 200 | 401, 403, 404 |
| `GET` | `/transactions/` | 200 | 401, 404, 422 |
| `GET` | `/transactions/summary` | 200 | 401 |
| `PATCH` | `/bank-accounts/{bank_account_id}` | 200 | 401, 422 |
| `PATCH` | `/bank-accounts/{bank_account_id}/deactivate` | 200 | 401, 404, 409 |
| `PATCH` | `/companies/{company_id}` | 200 | 401, 403, 404, 409, 422 |
| `PATCH` | `/companies/{company_id}/deactivate` | 200 | 401, 403, 409 |
| `PATCH` | `/financial/counterparties/{counterparty_id}` | 200 | 401, 404, 422 |
| `PATCH` | `/financial/entries/{entry_id}` | 200 | 401, 422 |
| `PATCH` | `/integrations/{integration_id}` | 200 | 401, 403 |
| `PATCH` | `/tenants/{tenant_id}/members/{membership_id}` | 200 | 401, 403, 404, 409, 422 |
| `POST` | `/ai-agent/ask` | 200 | 401, 404 |
| `POST` | `/auth/change-password` | 200 | 400, 401 |
| `POST` | `/auth/invitations/accept` | 200 | 400, 401, 403, 422 |
| `POST` | `/auth/login` | 200 | 401, 403, 429, 500 |
| `POST` | `/auth/logout` | 204 | — |
| `POST` | `/auth/logout-all` | 204 | 401 |
| `POST` | `/auth/password-reset/confirm` | 204 | 400 |
| `POST` | `/auth/password-reset/request` | 202 | — |
| `POST` | `/auth/refresh` | 200 | 401 |
| `POST` | `/auth/register` | 201 | 409, 422, 429, 503 |
| `POST` | `/bank-accounts/` | 201 | 401, 409, 422 |
| `POST` | `/billing/stripe/webhook` | 200 | 400, 409 |
| `POST` | `/billing/tenants/{tenant_id}/subscription/cancel` | 200 | 401, 409 |
| `POST` | `/billing/tenants/{tenant_id}/subscription/change-plan` | 200 | 401, 403, 404, 409, 422 |
| `POST` | `/billing/tenants/{tenant_id}/subscription/payment-method` | 200 | 401, 403 |
| `POST` | `/billing/tenants/{tenant_id}/subscription/resume` | 200 | 401 |
| `POST` | `/billing/webhook` | 200 | 400, 503 |
| `POST` | `/companies/` | 201 | 401, 403, 404, 409, 422 |
| `POST` | `/documents/upload` | 201 | 400, 401, 402, 404, 409, 413, 422 |
| `POST` | `/documents/{document_id}/confirm` | 200 | 401 |
| `POST` | `/documents/{document_id}/discard-extraction` | 200 | 401 |
| `POST` | `/documents/{document_id}/process` | 200 | 401, 403, 404, 409, 422 |
| `POST` | `/financial/counterparties` | 201 | 401 |
| `POST` | `/financial/entries` | 201 | 401, 403 |
| `POST` | `/financial/entries/from-document/{document_id}` | 201 | 401 |
| `POST` | `/financial/entries/from-fiscal-document/{fiscal_document_id}` | 201 | 401, 409 |
| `POST` | `/financial/entries/{entry_id}/cancel` | 200 | 401 |
| `POST` | `/financial/entries/{entry_id}/settle` | 201 | 401, 422 |
| `POST` | `/financial/settlements/suggest` | 200 | 401 |
| `POST` | `/financial/settlements/{settlement_id}/confirm` | 200 | 401 |
| `POST` | `/financial/settlements/{settlement_id}/reject` | 200 | 401 |
| `POST` | `/financial/settlements/{settlement_id}/reverse` | 200 | 401 |
| `POST` | `/fiscal/findings/{finding_id}/dismiss` | 200 | 401, 422 |
| `POST` | `/fiscal/findings/{finding_id}/reopen` | 200 | 401 |
| `POST` | `/fiscal/findings/{finding_id}/resolve` | 200 | 401, 404 |
| `POST` | `/fiscal/reconciliations` | 201 | 401, 403, 422 |
| `POST` | `/integrations` | 201 | 401, 403, 422 |
| `POST` | `/integrations/{integration_id}/deactivate` | 200 | 401 |
| `POST` | `/integrations/{integration_id}/sync` | 200 | 401, 409, 502 |
| `POST` | `/integrations/{integration_id}/test` | 200 | 401, 502 |
| `POST` | `/reconciliations/` | 201 | 401, 403, 404, 409, 422, 500 |
| `POST` | `/reconciliations/{reconciliation_id}/manual-match` | 201 | 401, 422 |
| `POST` | `/reconciliations/{reconciliation_id}/matches/{match_id}/approve` | 200 | 401, 404, 422 |
| `POST` | `/reconciliations/{reconciliation_id}/matches/{match_id}/reject` | 200 | 401, 409 |
| `POST` | `/reconciliations/{reconciliation_id}/matches/{match_id}/undo` | 200 | 401, 409 |
| `POST` | `/tax/guides` | 201 | 401, 409 |
| `POST` | `/tenants/{tenant_id}/invitations` | 201 | 401, 403, 409 |
| `POST` | `/tenants/{tenant_id}/invitations/{invitation_id}/revoke` | 200 | 401 |

## Usabilidade — fluxo ampliado

| Cenário | Ações verificadas | Resultado | Tempo |
|---:|---|---|---:|
| 1 | Cadastro B2B: checkbox desmarcado, validação nativa, diálogo, Esc, foco, download e aceite | Aprovado | 8.2 s |
| 2 | Documentos: upload PDF, conferência pré-preenchida, descartar, reprocessar, confirmar e baixar | Aprovado | 9.5 s |
| 3 | Conciliação: divergência/provável, abas, aprovar, rejeitar e histórico | Aprovado | 4.1 s |
| 4 | Financeiro: sugestão de baixa, confirmação, estorno e filtros | Aprovado | 2.5 s |
| 5 | Fiscal: executar, resolver e descartar pendências | Aprovado | 1.5 s |
| 6 | Integrações e CBS: conectar sandbox, testar, sincronizar, atualizar e gerar guia simulada | Aprovado | 5.4 s |
| 7 | Assistente: seis sugestões, mensagem livre e nova conversa | Aprovado | 2.7 s |
| 8 | Relatórios: exportação PDF e Excel de todos os tipos disponíveis | Aprovado | 5.8 s |
| 9 | Usuários: convite, aceite legal do convidado, leitura restrita, mudança de perfil e remoção | Aprovado | 6.2 s |
| 10 | Plano local: troca, cancelamento, retomada e atualização | Aprovado | 3.5 s |
| 11 | Segurança: encerrar sessão, alterar senha, sair e recuperação | Aprovado | 7.7 s |

A execução final do fluxo ampliado registrou 0 erros de página JavaScript e 0 HTTP 5xx inesperados. O teste do diálogo usou larguras de 320, 375, 768 e 1440 px. Na validação iterativa, o roteiro inicial falhou por esperar confirmação nativa em um botão sem prompt, por não possuir movimentos fiscais com CNPJ e por consultar lista de convites desatualizada; os roteiros foram ajustados para o comportamento real e todos os 11 cenários passaram. Falhas de roteiro não foram contabilizadas como defeitos do produto.

Capturas de tela com dados fictícios: [cadastro](../imagens/cadastro-termos.webp) · [diálogo](../imagens/dialogo-termos.webp).

## Outros roteiros de regressão

| Roteiro | Resultado observado |
|---|---|
| `ux.cjs` | Aprovado — cadastro, conciliação, financeiro e 30 verificações de layout |
| `identity.cjs` | Aprovado — empresa e escritório, 4 larguras, navegação e movimento reduzido |
| `dashboard-metrics.cjs` | Aprovado — 50% com divergência, 100% após aprovação, divergência histórica fora do gráfico e 4 larguras sem overflow |
| `developers-engine.cjs` | 16/16 aprovados — cálculo em centavos, MDR, data, duplicação, códigos simulados, webhooks, snippets e transporte sem chamadas reais |

[Log de execução dos cinco roteiros](navegador.log), sem dados de clientes ou credenciais.

## Reproduzir

```bash
python -m pytest -p tests.http_audit --http-audit-output /tmp/http-audit.json
# API descartável e banco próprio na porta 8011, conforme README:
node tests/browser/audit.cjs
node tests/browser/ux.cjs
node tests/browser/identity.cjs
node tests/browser/dashboard-metrics.cjs
node tests/browser/developers-engine.cjs
```

Defina `UX_AUDIT_OUTPUT=/tmp/ux-audit.json` para gerar o JSON dos cenários de usabilidade. A CI passa a guardar histórico HTTP em artefato por execução. A supressão de CVE anteriormente configurada foi removida; a auditoria de dependências deverá reportar todos os alertas. O resultado da CI remota, inclusive pip-audit e build Docker, ainda não foi verificado nesta auditoria local. Não rodar em produção.

## Limites / próximos passos

- Esta é auditoria automatizada funcional e de regressão. Não afirma todos os estados condicionais, todas as combinações de dados, todos os navegadores/dispositivos, testes de carga contínua ou certificação WCAG/pentest independente.
- Provedores reais de Stripe, Receita, Open Finance, NF-e, SMTP, IA, S3 e ERP exigem homologação própria e credenciais de teste. Os dados de sandbox não são apurações oficiais.
- A minuta jurídica B2B não assegura ausência de processos. É necessária identidade do fornecedor, revisão jurídica e práticas LGPD efetivas; veja [termos e privacidade](../termos-e-privacidade.md).
