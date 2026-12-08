# Auditoria técnica completa — Agente de Conciliação Bancária IA

Data: 30/11/2026 · Commit auditado: `8e6b755` (branch `master`) · Escopo: todo o repositório (≈5.250 linhas)

Legenda de status: ✅ pronto · 🟡 parcial · ❌ não existe

---

## 1. Como a auditoria foi feita

| Item | Resultado |
|---|---|
| Estrutura | `app/` (main, database, models, schemas, security, storage, validators), `app/routes/` (auth, companies, documents, transactions, reconciliations), `app/services/` (transaction_parser, reconciliation_rules, reconciliation_engine, ai_reconciliation), `migrations/` (7 revisões), `tests/` (5 arquivos) |
| Migrations | Cadeia linear `7dd723d2c07b → … → 21eec073e708`. Banco em `21eec073e708 (head)`. `alembic check`: **No new upgrade operations detected** (modelos e banco sincronizados) |
| Testes | `python -m unittest discover -s tests -t .` → **Ran 50 tests — OK**. `pytest` não está instalado |
| Natureza dos testes | Todos usam `MagicMock` no lugar da sessão do banco e sobrescrevem a dependência de acesso à empresa. **Nenhum teste toca o PostgreSQL**, nenhum testa auth, empresas, upload, parser CSV ou isolamento real entre tenants |
| Verificações executadas | Bug do id no cadastro (confirmado), similaridade de descrições reais (confirmado abaixo do limiar), SQL cru (nenhum), `.env` no histórico git (nunca commitado), tamanho do segredo JWT (64 caracteres, adequado) |

---

## 2. O que já está pronto

| Funcionalidade | Onde | Observação |
|---|---|---|
| API FastAPI estruturada em rotas e serviços | `app/main.py` | — |
| PostgreSQL 16 em Docker, SQLAlchemy, Alembic | `compose.yaml`, `migrations/` | Sincronizado |
| Cadastro de organização + usuário owner (+ empresa para `direct_company`) | `app/routes/auth.py` | Com bug no retorno (ver P1) |
| Login JWT HS256 com expiração, `/auth/me` | `app/security.py` | Hash de senha com Argon2 (pwdlib) |
| CRUD de empresas com validação de CNPJ (inclui CNPJ alfanumérico) e desativação | `app/routes/companies.py`, `app/schemas.py` | Só owner/admin gerenciam |
| Upload com limite de 10 MB, verificação de assinatura binária, hash SHA-256, detecção de reenvio | `app/routes/documents.py`, `app/validators.py` | XML lido com `defusedxml` (seguro contra XXE) |
| Armazenamento local com proteção contra path traversal | `app/storage.py` | — |
| Download e listagem restritos à empresa | `app/routes/documents.py` | `Content-Disposition: attachment` + `nosniff` |
| Parser CSV com validação financeira (Decimal, 2 casas, limites) | `app/services/transaction_parser.py` | Formato rígido |
| Consulta de transações com filtro por documento/período e paginação | `app/routes/transactions.py` | — |
| Motor: exato, provável, divergente, ambíguo, sem correspondência | `app/services/reconciliation_engine.py` | Com limitações (ver P8–P14) |
| Cliente da OpenAI Responses API com JSON Schema estrito, validação de IDs, confiança, sinais e valores, defesa básica contra prompt injection | `app/services/ai_reconciliation.py` | Síncrono, sem controle de custo |
| Aprovar/rejeitar sugestões da IA com lock de linha (`FOR UPDATE`) | `app/routes/reconciliations.py` | Só para `suggested`, sem auditoria |

## 3. O que está parcialmente implementado

| Funcionalidade | O que existe | O que falta |
|---|---|---|
| Processamento de documentos | CSV `data,descricao,valor` com data ISO | OFX, PDF, XML, JPG, PNG retornam 415; CSV de bancos reais (`dd/mm/aaaa`, `1.234,56`, `;`) falha |
| Status de documento | Enum com `error`, `review_required`, `processing` | Nunca usados; falha não é registrada |
| Multi-tenancy | Tenants, memberships, filtros por empresa nas rotas | Sem vínculo usuário↔empresa, sem `tenant_id` nas tabelas de dados, sem RLS, sem testes reais |
| Permissões | Centralizadas em `app/permissions.py`, perfis validados no banco, acesso por empresa (etapa 3) | Perfil somente leitura; auditoria de decisões |
| Motor de conciliação | Regras e agrupamento | Bloqueio entre execuções, duplicidade intra-documento, 1:N/N:1, janela de datas, confiança composta |
| Revisão humana | Aprovar/rejeitar `suggested` | Revisar `probable`/`divergent`/ambíguos, conciliação manual, desfazer, motivo, autor, histórico |
| IA | Chamada real e validação | Fila, lotes, tokens/custo, limites, validação parcial, prompts de extração de documentos |
| Histórico de conciliações | Tabela `reconciliations` com início/fim | Execução com falha é apagada no rollback; sem listagem de execuções |
| Testes | 50 testes unitários | Integração, E2E, segurança |

## 4. O que ainda não foi desenvolvido

- Gestão de usuários (convite, perfis, remoção), troca e recuperação de senha, refresh token, logout/revogação.
- Endpoint para o usuário descobrir suas organizações (`POST /companies` exige `tenant_id`, mas nada o informa depois do login).
- Contas bancárias e períodos de conciliação.
- OCR e extração de PDF/imagem; parsers OFX e XML (NF-e).
- Processamento assíncrono (fila + worker).
- Listagem de conciliações, consulta de divergências e não identificadas.
- Dashboard, relatórios e exportação (PDF/CSV/Excel).
- Log de auditoria.
- Integrações: e-mail, WhatsApp, Open Finance, sistemas contábeis.
- Planos, assinaturas, gateway, webhooks, limites de uso, inadimplência, painel do administrador da plataforma.
- Frontend (nenhum arquivo).
- Rate limiting, CORS, cabeçalhos de segurança, logs estruturados, monitoramento.
- Docker da aplicação, ambiente de produção, CI, backups, HTTPS, domínio.
- Política de retenção/exclusão e documentação LGPD.

---

## 5. Problemas técnicos encontrados

### Bugs confirmados
- **P1.** Cadastro `direct_company` retorna `"company": {"id": "None"}` — o id é lido antes do `flush` (`app/routes/auth.py:107`). Confirmado executando `Company(...).id` → `None`.
- **P2.** A mesma transação pode entrar em matches de várias execuções: `uq_reconciliation_transaction` vale só dentro de uma conciliação (`app/models.py:451`). Rodar duas vezes duplica todas as conciliações. *(corrigido em `0403a6e`: transações conciliadas ficam bloqueadas; repetir dá 409 e `rerun` trata só as pendências)*
- **P3.** Execução com falha é apagada: o `rollback` em `reconciliation_engine.py:679` remove o próprio registro `Reconciliation`; o status `failed` nunca persiste. *(corrigido em `d1d0026`)*
- **P4.** Documento com erro de parse continua `received`; nenhum registro do erro. *(corrigido em `d872651`)*
- **P5.** Upload duplicado simultâneo passa: `ix_documents_company_hash` não é `UNIQUE`. *(corrigido em `bfd39b0`)*
- **P20.** *(encontrado na etapa 2)* As migrations não criavam a tabela `documents` nem o tipo `document_status` — tinham sido criados fora do Alembic. Um banco novo (produção, CI) falhava na revisão `737f9b3976e8`. *(corrigido em `72a0767`; o teste `test_migrations.py` agora garante que o banco criado só pelas migrations bate com os modelos)*

### Lacunas de regra de negócio
- **P6.** Revisão só para `suggested` (`reconciliations.py:184`). Os casos que mais precisam de humano (`probable`, `divergent`, ambíguos) não podem ser decididos. Rejeitar não devolve as transações para nova tentativa. *(corrigido em `0403a6e`)*
- **P7.** Matches não guardam `reviewed_by`, `reviewed_at`, motivo — não há trilha de auditoria. *(corrigido em `1c9f651`)*
- **P8.** Regra “provável” exige similaridade ≥ 0,80 e ≤ 1 dia. Descrições reais ficam abaixo: `"PIX ENVIADO JOAO DA SILVA"` × `"Pagamento fornecedor Joao da Silva"` = **0,64**; `"TED 341 0001 ACME LTDA"` × `"NF 1234 ACME LTDA"` = **0,67**. Compensação em fim de semana passa de 1 dia. *(corrigido em `0403a6e`: similaridade por tokens, CPF/CNPJ e janela de 3 dias)*
- **P9.** Ambiguidade é salva como `duplicate`; duplicidade dentro do mesmo documento não é detectada; dois pagamentos legítimos idênticos em cada lado são bloqueados em vez de pareados. *(corrigido em `0403a6e`)*
- **P10.** Confiança: “exato” recebe 100 mesmo com descrições sem relação; demais casos usam só similaridade textual. *(corrigido em `0403a6e`)*
- **P11.** Sem conceito de conta bancária nem período; sempre 1 documento × 1 documento. *(conta e período: etapa 6; a conciliação continua 1 extrato × 1 documento contábil)*
- **P12.** Convenção de sinais indefinida entre extrato e arquivo contábil — afeta a regra de “exato”. *(corrigido em `0403a6e`: `accounting_sign` auto/same/inverted)*

### Arquitetura e desempenho
- **P13.** Chamada HTTP à IA dentro da transação do banco, até 30 s, com todas as transações restantes num único prompt (estoura contexto em extratos grandes).
- **P14.** Validação da IA tudo-ou-nada: uma sugestão inválida descarta todas.
- **P15.** Comparação O(n×m) com `SequenceMatcher`: 5.000 × 5.000 linhas = 25 milhões de comparações por etapa. *(corrigido em `0403a6e`: candidatos indexados por valor e data)*
- **P16.** Verificação de acesso à empresa copiada em 4 lugares; mistura de `db.query` (legado) e `select()` (2.0). *(cópias removidas na etapa 3; a mistura de estilos de consulta continua)*
- **P17.** `ON DELETE CASCADE` empresa → documentos → transações → conciliações apaga histórico auditável. *(mitigado: `audit_logs` não tem chaves estrangeiras e sobrevive às exclusões; a API só desativa empresas)*
- **P18.** `.gitignore` contém por engano um comando `cat >> .gitignore <<'EOF'`; arquivos `teste_*.csv` soltos na raiz.
- **P19.** `requirements.txt` sem `pytest`; pacotes sem uso (`psycopg2-binary` junto com `psycopg`, `fastapi-cloud-cli`, OpenTelemetry); sem separação dev/prod. *(corrigido em `15bea42`)*

---

## 6. Riscos de segurança (Fase 9)

| # | Risco | Gravidade | Situação atual |
|---|---|---|---|
| S1 | Senha do PostgreSQL versionada em `compose.yaml` (commit `626ef73`) e porta 5432 publicada em todas as interfaces | **Crítica** | Trocar a senha, mover para `.env`, publicar só em `127.0.0.1` |
| S2 | Isolamento multi-tenant só por filtros manuais; `transactions`, `reconciliation_matches` e `reconciliation_match_items` não têm `tenant_id`/`company_id` | **Crítica** | **Corrigido na etapa 4** (`tenant_id`, RLS, usuário restrito, chaves compostas) |
| S3 | Aprovação/rejeição sem checagem de papel e sem log de quem decidiu | **Alta** | **Corrigido nas etapas 3 e 4** (acesso por empresa; autor, data e observação registrados) |
| S4 | Accountant acessa todas as empresas do tenant | **Alta** | **Corrigido na etapa 3** (`membership_companies`) |
| S5 | Sem rate limiting em login e cadastro | **Alta** | **Corrigido na etapa 5** (por IP; com vários processos exige Redis) |
| S6 | Sem revogação de token (logout, troca de senha, usuário removido continua válido até expirar — mitigado por checar `is_active`) | Média | **Corrigido na etapa 14** (refresh rotativo, `token_version`, logout global) |
| S7 | Documentos financeiros gravados sem criptografia em disco local; diretório com permissão `775` | **Alta** | Usar storage com criptografia (S3 SSE/KMS) e permissão `700` |
| S8 | Upload valida só a assinatura binária; sem antivírus, sem limite de páginas/pixels (PDF/imagem “bomba” quando OCR existir) | Média | — |
| S9 | Cadastro revela se o e-mail já existe (409) | Baixa | Enumeração de usuários |
| S10 | `/docs` e `/openapi.json` públicos; sem CORS, sem cabeçalhos de segurança, sem HTTPS | Média | **Corrigido na etapa 5**, exceto HTTPS (proxy reverso, Fase 11) |
| S11 | Sem log de auditoria, sem logs estruturados, sem monitoramento | **Alta** | Log de auditoria **corrigido na etapa 4**; logs estruturados e monitoramento ficam para a etapa 5 |
| S12 | Sem backup automatizado nem teste de restauração | **Alta** | **Corrigido na etapa 16** (`scripts/backup.sh`/`restore.sh`, restauração testada; falta agendar no servidor) |
| S13 | Sem política de retenção/exclusão, sem registro de tratamento, sem termos — LGPD | **Alta** (antes de clientes) | Documentos contêm dados pessoais de terceiros (favorecidos, CPFs) |
| S14 | Dados enviados à OpenAI sem minimização e sem registro | Média | Uso registrado em `ai_usage_logs` e `store: false` (etapas 7 e 12); base legal e DPA continuam pendentes |
| S15 | Política de senha mínima (8 caracteres, sem checagem de senhas vazadas) | Baixa | — |

Pontos positivos verificados: nenhum SQL montado com strings (só ORM); XML com `defusedxml`; storage com proteção contra path traversal; Argon2; JWT com algoritmo fixo, `exp`/`sub`/`type` obrigatórios; `.env` nunca commitado e com permissão `600`; segredo JWT com 64 caracteres; IA com dados delimitados e saída validada contra IDs e valores reais.

---

## 7. Dependências necessárias

### Bibliotecas (a adicionar conforme cada fase)
| Finalidade | Sugestão |
|---|---|
| Testes | `pytest`, `pytest-cov`, `httpx` (já existe), PostgreSQL de teste em Docker |
| Qualidade | `ruff`, `mypy`, `pip-audit` |
| Fila / worker | `celery` ou `dramatiq` + **Redis** |
| OFX | `ofxparse` (ou `ofxtools`) |
| PDF com texto | `pdfplumber` / `pypdf` |
| OCR | `pytesseract` + pacote `tesseract-ocr` + `tesseract-ocr-por` (Debian), ou serviço gerenciado |
| Imagens | `Pillow` (com limite de pixels) |
| NF-e XML | `defusedxml` (já existe) + mapeamento do leiaute |
| Relatórios | `openpyxl` (Excel), `weasyprint` (PDF) |
| Rate limiting | `slowapi` (com Redis) |
| Criptografia | `cryptography` (Fernet/KMS para credenciais de integrações) |
| Storage | `boto3` (S3 compatível) |
| Configuração | `pydantic-settings` (já instalado, não usado) |
| Monitoramento | `sentry-sdk` (já instalado, não configurado) |
| Servidor | `gunicorn` + `uvicorn` workers |

### Serviços externos (exigem decisão e contrato)
OpenAI (chave e DPA) · gateway de pagamento (Asaas, Pagar.me, Iugu ou Stripe) · e-mail transacional e de entrada (SES, Postmark, Mailgun) · WhatsApp Business Cloud API (Meta) · agregador de Open Finance (Pluggy, Belvo) · storage S3 · hospedagem, domínio e certificado.

### Decisões pendentes do responsável pelo produto
1. Gateway de pagamento.
2. OCR local (Tesseract) × serviço gerenciado × modelo multimodal.
3. Agregador de Open Finance e se entra no MVP.
4. Fila (Celery × Dramatiq) e hospedagem (VPS, AWS, GCP, Render, Fly…).
5. Stack do frontend (sugestão: React + TypeScript + Vite ou Next.js).
6. Convenção de sinais do arquivo contábil.

---

## 8. Ordem recomendada de implementação

A ordem prioriza segurança e modelo de dados, porque todo o resto depende deles. Cada item vira uma entrega pequena, testada e commitada.

1. **Correções rápidas** — P1, P5, P18, P19, S1, `GET /me` com organizações e empresas, `pytest` configurado.
2. **Base de testes de integração** — PostgreSQL de teste, fixtures de tenants/usuários/empresas, testes de auth, empresas, upload e isolamento. Rede de segurança para todo o resto.
3. **Controle de acesso único** — dependência `require_company_access(min_role)`, vínculo usuário↔empresa, papéis validados no banco (S3, S4, P16).
4. **Isolamento reforçado e auditoria** — `tenant_id` nas tabelas de dados + RLS, tabela `audit_log`, campos de revisão nos matches (S2, S11, P7).
5. **Infra mínima de produção cedo** — Dockerfile da API, configuração por ambiente (`pydantic-settings`), logs estruturados, handler global de erros, rate limit, CORS, Sentry, CI.
6. **Contas bancárias, períodos e histórico de processamento** — P4, P11, status de documento real.
7. **Fila e worker** — processamento e IA fora da requisição (P13).
8. **Parsers determinísticos** — CSV configurável, OFX, XML NF-e, PDF com texto.
9. **OCR + extração por IA** — PDF escaneado, JPG, PNG, com validação e confiança por campo.
10. **Motor v2** — P2, P3, P6, P8–P10, P12, P14, P15, 1:N/N:1, revisão completa.
11. **IA em produção** — custos, tokens, limites, prompts versionados, conjunto de avaliação.
12. **APIs operacionais** — usuários, senha, listagens, divergências, dashboard, relatórios e exportação.
13. **Frontend** — login → empresas → documentos → conciliação → dashboard → relatórios → configurações → assinatura → landing page.
14. **Assinaturas e cobrança** — planos, gateway, webhooks, limites, inadimplência, painel do administrador.
15. **Integrações** — e-mail, WhatsApp, Open Finance (após contratos).
16. **Produção completa e LGPD** — storage criptografado, backups testados, HTTPS, domínio, monitoramento de disponibilidade, política de retenção, termos, testes E2E.

---

## 9. Checklist geral por fase

### Fase 1 — Auditoria e consolidação do backend
| Item | Status |
|---|---|
| Estrutura inspecionada, rotas/serviços/modelos/schemas revisados | ✅ (esta auditoria) |
| Migrations e sincronização modelo × banco | ✅ (banco do zero corrigido em `72a0767`) |
| Cadastro, login, JWT | ✅ (P1 corrigido em `70ef60d`) |
| Cadastro e gestão de empresas | ✅ |
| Descoberta de organizações do usuário | ✅ (`/auth/me`, `e22d9e4`) |
| Controle de permissões centralizado | ✅ (`app/permissions.py`, etapa 3) |
| Isolamento multi-tenant garantido por banco | ✅ (RLS + chaves compostas, etapa 4) |
| Tratamento global de erros e logs | ✅ (etapa 5) |
| Testes de integração dos endpoints | ✅ (etapa 2) |

### Fase 2 — Processamento de documentos
| Item | Status |
|---|---|
| Upload, validação de arquivo, limite de tamanho | ✅ (inclui XLSX/XLS por assinatura do arquivo) |
| Detecção de arquivo reenviado | ✅ |
| CSV | ✅ (delimitador e cabeçalhos detectados, formatos BR e internacional, D/C) |
| OFX | ✅ (FITID, conta, saldo; avisa FITID duplicado e conta diferente) |
| XLSX / XLS | ✅ (limites contra zip bomb) |
| XML (NF-e, NFC-e, NFS-e nacional e ABRASF) | ✅ (inclui IBS/CBS da reforma) |
| PDF com texto (extrato, boleto, comprovante, DANFE) | ✅ (boleto pela linha digitável; extrato e DANFE com conferência) |
| PDF escaneado / JPG / PNG | ✅ com IA multimodal opcional; sem IA vai para conferência manual |
| Normalização (débito/crédito, contraparte, CPF/CNPJ, identificadores) | ✅ |
| Conferência humana de extrações incertas | ✅ (`/extraction`, `/confirm`, `/discard-extraction`) |
| Processamento assíncrono | 🟡 (síncrono na requisição; sincronizações rodam no worker) |
| Registro de erros e histórico de processamento | ✅ |
| Conta bancária e período | ✅ |

### Fase 3 — Motor de conciliação
| Item | Status |
|---|---|
| Correspondência exata | ✅ |
| Correspondência provável | ✅ (descrição por tokens, CPF/CNPJ da contraparte, data ±3 dias) |
| Divergências | ✅ |
| Duplicidades | ✅ (inclusive dentro do mesmo documento) |
| Tratamento de ambiguidade | ✅ (grupos do mesmo tamanho pareados) |
| Justificativas e confiança | ✅ (explicação com evidências; confiança calculada) |
| Impedir conciliação repetida da mesma transação | ✅ (409; `rerun` reprocessa só pendências) |
| 1:N e N:1 | ✅ (conciliação manual) |
| Histórico completo e execuções com falha | ✅ |
| Aprovação/rejeição humana | ✅ (prováveis, divergentes e sugestões da IA) |
| Conciliação manual e desfazer | ✅ |
| Transações em aberto | ✅ (`/reconciliations/open-items`) |

### Fase 4 — Integração com IA
| Item | Status |
|---|---|
| Chamada real à OpenAI (Responses API) | ✅ (cliente compartilhado, `store: false`) |
| Prompt de conciliação | ✅ |
| Extração de documentos por IA | ✅ (saída estruturada validada; sempre com conferência) |
| Agente conversacional | ✅ (ferramentas de consulta; motor de regras sem IA) |
| Validação das respostas | ✅ |
| Proteção contra prompt injection | ✅ (`instructions` separadas; dados tratados como dados; respostas só com ferramentas) |
| Falhas e timeouts | ✅ (retentativa em 408/429/5xx; agente cai para o motor de regras) |
| Registro de tokens e custo | ✅ (`ai_usage_logs`) |
| Limites de uso por tenant/plano | ✅ (`ai_requests_per_month`) |
| Execução em fila e em lotes | ❌ |

### Fase 5 — APIs operacionais
| Item | Status |
|---|---|
| Usuários (convite, perfis, remoção, saída) | ✅ |
| Recuperação e troca de senha | ✅ |
| Empresas, documentos, transações | ✅ |
| Execução e listagem de conciliações, matches | ✅ |
| Aprovação/rejeição/desfazer | ✅ |
| Divergências e não identificadas | ✅ (`open-items`, filtros por situação) |
| Contas a pagar e receber | ✅ |
| Conciliação fiscal | ✅ |
| Histórico de operações | ✅ |
| Dashboard | ✅ (`/dashboard`) |
| Relatórios e exportação | ✅ (7 relatórios em JSON, PDF e Excel) |

### Fase 6 — Integrações externas
| Item | Status |
|---|---|
| E-mail (SMTP) | ✅ (convites, redefinição de senha, alertas) |
| Receita Federal — Apuração Assistida da CBS | 🟡 (conector completo e sandbox; rotas a conferir com a documentação oficial e homologar com credenciais reais) |
| Open Finance | 🟡 (agregador compatível com Pluggy; falta homologar com conta real) |
| NF-e / NFS-e | 🟡 (provedor de XML genérico e ADN da NFS-e nacional; falta homologar) |
| ERP / sistemas contábeis | 🟡 (conector REST genérico com mapeamento de campos) |
| WhatsApp Business | ❌ |
| Credenciais cifradas e log de chamadas | ✅ |

### Fase 7 — Frontend
| Item | Status |
|---|---|
| Cadastro, login, recuperação de senha, aceite de convite | ✅ (`/app`) |
| Painel, empresas, equipe | ✅ |
| Documentos e conferência de extração | ✅ |
| Conciliação, aprovação, divergências | ✅ |
| Financeiro, fiscal, tributos, integrações, assistente | ✅ |
| Relatórios e assinatura | ✅ |
| Landing page comercial | ❌ |

### Fase 8 — SaaS, assinaturas e pagamentos
| Item | Status |
|---|---|
| Planos | ✅ (starter, professional, office, enterprise) |
| Teste grátis | ✅ (novas organizações) |
| Gateway e webhooks de pagamento | 🟡 (webhook assinado e idempotente; falta escolher o gateway e o checkout) |
| Inadimplência e bloqueio | ✅ (402 após teste expirado, cancelamento ou 7 dias de atraso) |
| Limites de uso e consumo de IA | ✅ |
| Alteração e cancelamento de plano | ✅ |
| Painel do administrador da plataforma | ❌ |

### Fase 9 — Segurança e LGPD
| Item | Status |
|---|---|
| Proteção de credenciais | ✅ (Fernet; falta cofre de segredos em produção) |
| Proteção de tokens | ✅ (refresh rotativo, detecção de reuso, logout global) |
| Controle de acesso | ✅ (inclui perfil somente leitura) |
| Isolamento multi-tenant | ✅ (RLS em todas as tabelas de dados) |
| Validação de uploads | ✅ (falta antivírus) |
| SQL Injection | ✅ |
| Ataques comuns em APIs | 🟡 (cadastro ainda revela e-mail existente — S9) |
| Rate limiting | ✅ (login, cadastro, refresh, senha, convites, agente) |
| Logs de auditoria, de IA e de APIs | ✅ |
| Backup e recuperação | ✅ (scripts testados com restauração real) |
| Retenção e exclusão de dados / LGPD | ❌ |
| Criptografia de documentos em repouso | ❌ |

### Fase 10 — Testes e qualidade
| Item | Status |
|---|---|
| Regras, motor, parsers (unitários) | ✅ |
| IA e integrações (HTTP simulado) | ✅ |
| Permissões e isolamento com banco real | ✅ |
| Upload e processamento de todos os formatos | ✅ |
| Assinaturas, sessões, worker | ✅ |
| Interface (verificação no navegador) | 🟡 (verificada manualmente com Playwright; sem testes automatizados de ponta a ponta) |
| CI | 🟡 (workflow pronto; falta executar no GitHub) |

### Fase 11 — Infraestrutura e publicação
| Item | Status |
|---|---|
| Docker Compose de desenvolvimento (banco) | ✅ |
| Dockerfile da aplicação | 🟡 (build real pendente) |
| Worker de automações | ✅ (`python -m app.worker`) |
| Configuração por ambiente | ✅ |
| Banco de produção, HTTPS, domínio, deploy | ❌ |
| Armazenamento de documentos em objeto (S3) | ❌ |
| Monitoramento e disponibilidade | 🟡 |
| Backups automáticos | 🟡 (script pronto; falta agendar no servidor) |

---

## 10. Andamento

### Etapa 1 — Correções rápidas (concluída em 30/11/2026)
| Item | Commit |
|---|---|
| P1 — id real da empresa no cadastro | `70ef60d` |
| P18/P19 — `.gitignore` limpo, `pytest` + `requirements-dev.txt` + `pytest.ini` | `292c935` |
| S1 — senha do banco fora do `compose.yaml`, porta só em `127.0.0.1`, `.env.example` | `d24ebea` |
| P5 — índice único `uq_documents_company_hash` + 409 em upload concorrente (migration `5c1e9a0d2b47`) | `bfd39b0` |
| `/auth/me` com organizações, perfis e empresas | `e22d9e4` |

Senha do PostgreSQL trocada em 30/11/2026 (`ALTER ROLE`, `.env` atualizado; a senha antiga do histórico do git foi testada e é recusada). Contêiner recriado em 30/11/2026: PostgreSQL escutando somente em `127.0.0.1:5432`. Etapa 1 sem pendências. Limpeza de pacotes sem uso em `requirements.txt` adiada para a etapa de infraestrutura.

### Etapa 2 — Testes de integração com PostgreSQL (concluída em 30/11/2026)
| Item | Commit |
|---|---|
| P20 — migrations criam o banco do zero; `env.py` aceita conexão externa | `72a0767` |
| Infraestrutura (`tests/integration/conftest.py`, `helpers.py`), testes de auth e de migrations | `6c1fc59` |
| Empresas, perfis e isolamento entre tenants | `34c7845` |
| Upload, download, processamento e transações | `e8584c4` |
| Motor de conciliação e revisão humana | `f091ca6` |

Resultado: **138 testes passando e 6 `xfail`** (bugs conhecidos P2, P4, P6, P7, P8, P9, que passam a ser verificados automaticamente quando forem corrigidos). Antes: 50 testes, todos com banco simulado.

### Etapa 3 — Controle de acesso único (concluída em 30/11/2026)
| Item | Commit |
|---|---|
| Perfis validados no banco (`ck_memberships_role`), `memberships.all_companies` e tabela `membership_companies` (migration `9b3f6d1e4a20`) | `5bbb2d6` |
| `app/permissions.py` substitui as 4 cópias da verificação de acesso; listagens e `/auth/me` respeitam a restrição | `5b841a6` |
| `GET/PATCH /tenants/{id}/members` (perfil e empresas liberadas) | `d353b2a` |
| Testes de acesso restrito e hierarquia | `c915d17` |
| Matriz de permissões em [docs/PERMISSOES.md](PERMISSOES.md) | este commit |

Resultado: **168 testes passando e 6 `xfail`**. S4 e P16 corrigidos. S3 (quem pode aprovar): todos os perfis atuais podem revisar conciliações, o que é intencional para accountants; a falta de registro de quem decidiu (P7) segue para a etapa 4.

### Etapa 4 — Isolamento no banco e auditoria (concluída em 30/11/2026)
| Item | Commit |
|---|---|
| `audit_logs` somente inclusão (gatilho) e campos de revisão nos matches (migration `c4d2e8a71f05`) | `afe6f1c` |
| `app/audit.py`, eventos em todas as operações sensíveis, observação na revisão, `GET /tenants/{id}/audit-logs` — corrige P7 | `1c9f651` |
| `tenant_id` + chaves compostas em 5 tabelas, preenchido pela sessão; dados existentes migrados (migration `d7a1f3c95b62`) | `ee1804d` |
| Row-Level Security, papel `conciliacao_app_role`, `scripts/create_app_db_user.py`, migrations com usuário dono (migration `e5b9c2d48a13`) | `4316457` |
| Testes de isolamento por SQL direto | `9ad9eb8` |

No ambiente de desenvolvimento: criado o usuário `conciliacao_app`; `.env` passou a ter `DATABASE_URL` (aplicação, restrito) e `MIGRATION_DATABASE_URL` (dono). Verificado com o usuário restrito: sem organização, 0 linhas; cada organização vê só as suas.

Resultado: **196 testes passando e 5 `xfail`** (P7 saiu da lista). Fluxo completo também validado com uma sessão por requisição e commits reais (como em produção).

### Etapa 5 — Infraestrutura mínima de produção (concluída em 30/11/2026)
| Item | Commit |
|---|---|
| Dependências: `requirements.in` + lock limpo (66 → 46 pacotes), `slowapi`, `httpx2` nos testes; `pip-audit` sem vulnerabilidades | `15bea42` |
| `app/config.py` (pydantic-settings) validando tudo na inicialização | `32e3778` |
| Logs JSON, `X-Request-ID`, 500 genérico com `request_id` | `05cf8f4` |
| Correção: Alembic desativava os loggers da aplicação (o commit anterior entrou com 2 testes falhando) | `642394b` |
| Cabeçalhos de segurança, CORS restrito, docs desligadas em produção, `create_app()` | `6bc7b42` |
| Rate limiting por IP em login e cadastro (429 + `Retry-After`) | `1efc626` |
| `/health/ready` e Sentry opcional com dados sensíveis removidos | `fdc577c` |
| Dockerfile (multi-estágio, sem root, código somente leitura) | `88d3d15` |
| CI (GitHub Actions) + testes de configuração isolados do ambiente | `4d4ebf4` |

Resultado: **233 testes passando e 5 `xfail`**.

Verificado: a suíte roda num ambiente Python limpo só com o lock; o `CMD` e o `HEALTHCHECK` do Dockerfile foram executados localmente em modo produção (docs 404, HSTS, logs JSON, `/health/ready` 200); o job de testes do CI foi reproduzido num banco vazio com as variáveis do workflow.

**Não verificado:** `docker build` real (sem acesso ao Docker nesta sessão), execução do CI no GitHub (o repositório não tem remoto) e envio real ao Sentry (não há DSN).

### Etapa 6 — Contas bancárias, períodos e histórico (concluída em 30/11/2026)
| Item | Commit |
|---|---|
| Modelo: `bank_accounts` e `document_processing_runs` (RLS), período/erro nos documentos, documentos/conta/período nas conciliações; dados existentes preenchidos (migration `f2c8a4e17d39`) | `92a49a5` |
| Auditoria ordenada com `clock_timestamp()` (encontrado pelos testes) | `3fe7a09` |
| API de contas bancárias | `581fc40` |
| Conta e período no envio; histórico e falhas de processamento; detalhe do documento — corrige P4 | `d872651` |
| Conciliação por conta/período, `GET /reconciliations/` e detalhe; falhas no histórico — corrige P3 | `d1d0026` |

Resultado: **261 testes passando e 4 `xfail`** (P2, P6, P8, P9 — todos do motor, etapa 10). O registro da execução com falha também foi validado com sessão real por requisição.

### Etapas 7 a 17 — Módulos do produto (concluídas em 08/12/2026, branch `desenvolvimento/modulos-saas`)
| Etapa | Item | Commit |
|---|---|---|
| 7 | Modelo de dados dos módulos fiscal, financeiro, integrações, IA e assinaturas; RLS nas 11 tabelas novas; planos e teste grátis (migration `b71d4e9a3c20`) | `527e060` |
| 7 | Processamento universal de documentos (módulo 1) | `a092d97` |
| 8 | Motor de conciliação v2, revisão completa, manual 1:N/N:1, desfazer — corrige P2, P6, P8, P9 | `0403a6e` |
| 9 | Contas a pagar e a receber (módulo 5) | `2f6476c` |
| 10 | Integrações: Receita Federal CBS, Open Finance, NF-e/NFS-e, ERP (módulos 3 e 8) | `f6fa1f2` |
| 11 | Conciliação fiscal e tributária com pendências (módulo 4) | `f4e7e2a` |
| 12 | Agente conversacional (módulo 6) | `0107837` |
| 13 | Painel e relatórios em PDF e Excel (módulo 7) | `55f896e` |
| 14 | Sessões com refresh token, senha, convites e remoção de membros (módulos 9 e 10) | `c1a1741` |
| 15 | Assinaturas, troca de plano, cancelamento e webhook de cobrança | `abf025b` |
| 16 | Worker de automações e scripts de backup/restauração | `096f2e8` |
| 17 | Interface web de gestão (`/app`) | `dbd9ac4` |

Resultado: **407 testes passando**, nenhum `xfail` (todos os bugs conhecidos do motor foram corrigidos). `alembic check` sem diferenças; worker executado contra o banco de desenvolvimento com o usuário restrito; backup restaurado num banco temporário; interface percorrida no navegador sem erros de console (inclusive CSP).

**Não verificado:** chamadas reais à Receita Federal, Open Finance, provedores de NF-e/NFS-e e ERP (sem credenciais; tudo testado com respostas simuladas), envio real de e-mail (sem SMTP) e chamadas reais à OpenAI.

## 11. Próximo passo

1. Conferir as rotas da API de Apuração Assistida da CBS com a documentação oficial e homologar com o certificado da empresa (ajustável por `config.endpoints`, sem mudar código).
2. Escolher o gateway de pagamento e ligar o checkout ao webhook `/billing/webhook`.
3. Publicação: banco gerenciado, HTTPS, armazenamento de documentos em objeto, agendamento do backup e do worker.
4. LGPD: retenção, exportação e exclusão de dados do titular.
