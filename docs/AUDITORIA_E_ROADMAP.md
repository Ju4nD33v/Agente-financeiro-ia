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
- **P2.** A mesma transação pode entrar em matches de várias execuções: `uq_reconciliation_transaction` vale só dentro de uma conciliação (`app/models.py:451`). Rodar duas vezes duplica todas as conciliações.
- **P3.** Execução com falha é apagada: o `rollback` em `reconciliation_engine.py:679` remove o próprio registro `Reconciliation`; o status `failed` nunca persiste. *(corrigido em `d1d0026`)*
- **P4.** Documento com erro de parse continua `received`; nenhum registro do erro. *(corrigido em `d872651`)*
- **P5.** Upload duplicado simultâneo passa: `ix_documents_company_hash` não é `UNIQUE`. *(corrigido em `bfd39b0`)*
- **P20.** *(encontrado na etapa 2)* As migrations não criavam a tabela `documents` nem o tipo `document_status` — tinham sido criados fora do Alembic. Um banco novo (produção, CI) falhava na revisão `737f9b3976e8`. *(corrigido em `72a0767`; o teste `test_migrations.py` agora garante que o banco criado só pelas migrations bate com os modelos)*

### Lacunas de regra de negócio
- **P6.** Revisão só para `suggested` (`reconciliations.py:184`). Os casos que mais precisam de humano (`probable`, `divergent`, ambíguos) não podem ser decididos. Rejeitar não devolve as transações para nova tentativa.
- **P7.** Matches não guardam `reviewed_by`, `reviewed_at`, motivo — não há trilha de auditoria. *(corrigido em `1c9f651`)*
- **P8.** Regra “provável” exige similaridade ≥ 0,80 e ≤ 1 dia. Descrições reais ficam abaixo: `"PIX ENVIADO JOAO DA SILVA"` × `"Pagamento fornecedor Joao da Silva"` = **0,64**; `"TED 341 0001 ACME LTDA"` × `"NF 1234 ACME LTDA"` = **0,67**. Compensação em fim de semana passa de 1 dia.
- **P9.** Ambiguidade é salva como `duplicate`; duplicidade dentro do mesmo documento não é detectada; dois pagamentos legítimos idênticos em cada lado são bloqueados em vez de pareados.
- **P10.** Confiança: “exato” recebe 100 mesmo com descrições sem relação; demais casos usam só similaridade textual.
- **P11.** Sem conceito de conta bancária nem período; sempre 1 documento × 1 documento. *(conta e período: etapa 6; a conciliação continua 1 extrato × 1 documento contábil)*
- **P12.** Convenção de sinais indefinida entre extrato e arquivo contábil — afeta a regra de “exato”.

### Arquitetura e desempenho
- **P13.** Chamada HTTP à IA dentro da transação do banco, até 30 s, com todas as transações restantes num único prompt (estoura contexto em extratos grandes).
- **P14.** Validação da IA tudo-ou-nada: uma sugestão inválida descarta todas.
- **P15.** Comparação O(n×m) com `SequenceMatcher`: 5.000 × 5.000 linhas = 25 milhões de comparações por etapa.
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
| S6 | Sem revogação de token (logout, troca de senha, usuário removido continua válido até expirar — mitigado por checar `is_active`) | Média | Token de 30 min, sem refresh |
| S7 | Documentos financeiros gravados sem criptografia em disco local; diretório com permissão `775` | **Alta** | Usar storage com criptografia (S3 SSE/KMS) e permissão `700` |
| S8 | Upload valida só a assinatura binária; sem antivírus, sem limite de páginas/pixels (PDF/imagem “bomba” quando OCR existir) | Média | — |
| S9 | Cadastro revela se o e-mail já existe (409) | Baixa | Enumeração de usuários |
| S10 | `/docs` e `/openapi.json` públicos; sem CORS, sem cabeçalhos de segurança, sem HTTPS | Média | **Corrigido na etapa 5**, exceto HTTPS (proxy reverso, Fase 11) |
| S11 | Sem log de auditoria, sem logs estruturados, sem monitoramento | **Alta** | Log de auditoria **corrigido na etapa 4**; logs estruturados e monitoramento ficam para a etapa 5 |
| S12 | Sem backup automatizado nem teste de restauração | **Alta** | Volume Docker único |
| S13 | Sem política de retenção/exclusão, sem registro de tratamento, sem termos — LGPD | **Alta** (antes de clientes) | Documentos contêm dados pessoais de terceiros (favorecidos, CPFs) |
| S14 | Dados enviados à OpenAI sem minimização e sem registro | Média | Definir base legal, contrato (DPA) e o que pode ser enviado |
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
| Upload, validação de arquivo, limite de tamanho | ✅ |
| Detecção de arquivo reenviado | ✅ (índice único, `bfd39b0`) |
| CSV | 🟡 (só formato fixo) |
| OFX | ❌ |
| XML (NF-e) | ❌ |
| PDF com texto | ❌ |
| PDF escaneado / JPG / PNG (OCR) | ❌ |
| Interpretação por IA de documentos | ❌ |
| Normalização (débito/crédito, contraparte, identificadores) | ❌ |
| Processamento assíncrono | ❌ |
| Registro de erros e histórico de processamento | ✅ (`document_processing_runs`, status `error`, reprocessamento) |
| Conta bancária e período | ✅ (etapa 6) |

### Fase 3 — Motor de conciliação
| Item | Status |
|---|---|
| Correspondência exata | ✅ (só data + valor) |
| Correspondência provável | 🟡 (limiar alto demais) |
| Divergências | 🟡 |
| Duplicidades | 🟡 (confunde com ambiguidade; não detecta intra-documento) |
| Tratamento de ambiguidade | 🟡 (bloqueia em vez de resolver) |
| Justificativas | 🟡 (texto fixo, sem evidências) |
| Confiança consistente | 🟡 |
| Impedir conciliação repetida da mesma transação | ❌ |
| 1:N e N:1 | ❌ |
| Histórico completo e execuções com falha | ✅ (execuções, decisões e falhas registradas; listagem com filtros) |
| Aprovação/rejeição humana | 🟡 (só sugestões da IA; registra autor, data e observação) |
| Conciliação manual e desfazer | ❌ |

### Fase 4 — Integração com IA
| Item | Status |
|---|---|
| Chamada real à OpenAI | ✅ (síncrona) |
| Prompt de conciliação | ✅ |
| Prompts de extração de documentos | ❌ |
| Validação das respostas | ✅ (tudo-ou-nada) |
| Proteção contra prompt injection | 🟡 (delimitação + validação; falta separar `instructions`) |
| Falhas e timeouts | 🟡 (timeout sem retentativa) |
| Registro de tokens e custo | ❌ |
| Limites de uso por tenant/plano | ❌ |
| Execução em fila e em lotes | ❌ |

### Fase 5 — APIs operacionais
| Item | Status |
|---|---|
| Usuários (convite, perfis, remoção) | ❌ |
| Recuperação e troca de senha | ❌ |
| Empresas | ✅ |
| Documentos | ✅ (detalhe e histórico de processamento) |
| Transações | ✅ |
| Execução de conciliação | ✅ |
| Listagem de conciliações | ✅ (`GET /reconciliations/`) |
| Consulta de matches | ✅ |
| Aprovação/rejeição | 🟡 |
| Divergências e não identificadas | ❌ |
| Histórico de operações | ✅ (`GET /tenants/{id}/audit-logs`) |
| Dashboard | ❌ |
| Relatórios e exportação | ❌ |

### Fase 6 — Integrações externas
| Item | Status |
|---|---|
| E-mail | ❌ |
| WhatsApp Business | ❌ |
| Open Finance | ❌ |
| OCR externo | ❌ |
| Sistemas contábeis | ❌ |
| Credenciais cifradas e auditoria de integrações | ❌ |

### Fase 7 — Frontend
| Item | Status |
|---|---|
| Landing, cadastro, login, recuperação de senha | ❌ |
| Dashboard, empresas, usuários | ❌ |
| Upload e lista de documentos, transações | ❌ |
| Painel de conciliação, aprovação, divergências | ❌ |
| Relatórios, configurações, assinatura | ❌ |

### Fase 8 — SaaS, assinaturas e pagamentos
| Item | Status |
|---|---|
| Planos | ❌ |
| Assinaturas recorrentes e gateway | ❌ |
| Webhooks de pagamento | ❌ |
| Inadimplência e bloqueio | ❌ |
| Limites de uso e consumo de IA | ❌ |
| Alteração e cancelamento de plano | ❌ |
| Painel do administrador da plataforma | ❌ |

### Fase 9 — Segurança e LGPD
| Item | Status |
|---|---|
| Proteção de credenciais | 🟡 (senha fora do compose e trocada; falta cofre de segredos em produção) |
| Criptografia de dados sensíveis | ❌ |
| Proteção de tokens | 🟡 (JWT correto; sem revogação/refresh) |
| Controle de acesso | ✅ (perfis validados, acesso por empresa; falta perfil somente leitura) |
| Isolamento multi-tenant | ✅ (RLS no PostgreSQL, usuário restrito, chaves compostas) |
| Validação de uploads | ✅ (falta antivírus e limites para OCR) |
| SQL Injection | ✅ (só ORM) |
| Ataques comuns em APIs (CORS, cabeçalhos, enumeração) | 🟡 (CORS restrito e cabeçalhos ✅; cadastro ainda revela e-mail existente — S9) |
| Rate limiting | ✅ (login e cadastro por IP) |
| Logs de auditoria | ✅ (somente inclusão; falta política de retenção) |
| Backup e recuperação | ❌ |
| Retenção e exclusão de dados | ❌ |
| Adequação à LGPD | ❌ |
| Proteção de documentos financeiros | 🟡 (acesso controlado; sem criptografia) |

### Fase 10 — Testes e qualidade
| Item | Status |
|---|---|
| Regras e motor (unitários) | ✅ |
| IA (simulada) | ✅ |
| Aprovação/rejeição (simulada) | ✅ |
| Autenticação | ✅ (16 testes de integração) |
| Permissões e isolamento com banco real | ✅ (empresas, documentos, transações, conciliações) |
| Upload e processamento de formatos | 🟡 (upload de todos os formatos; processamento só CSV, pois é o que existe) |
| Integrações, assinaturas | ❌ |
| Segurança | ❌ |
| Integração e ponta a ponta | 🟡 (integração ✅; ponta a ponta depende do frontend) |
| CI | 🟡 (workflow pronto e simulado localmente; falta repositório remoto para rodar) |

### Fase 11 — Infraestrutura e publicação
| Item | Status |
|---|---|
| Docker Compose de desenvolvimento (banco) | ✅ |
| Dockerfile da aplicação e Compose de produção | 🟡 (Dockerfile ✅ — build real pendente; Compose de produção ❌) |
| Configuração por ambiente | ✅ (`app/config.py`, validada na inicialização) |
| Banco de produção, migrações controladas no deploy | ❌ |
| HTTPS e domínio | ❌ |
| Deploy backend e frontend | ❌ |
| Armazenamento seguro de documentos | ❌ |
| Monitoramento, logs, disponibilidade | 🟡 (logs JSON, `/health/ready`, Sentry opcional; falta monitor externo de disponibilidade) |
| Backups automáticos e recuperação | ❌ |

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

## 11. Próximo passo

Etapa 7 da ordem recomendada: fila e worker para processamento e IA fora da requisição (P13). Exige decidir o sistema de fila (Celery, RQ ou Dramatiq + Redis).
