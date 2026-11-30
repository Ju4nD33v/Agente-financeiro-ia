# Auditoria técnica e roadmap — Agente de Conciliação Bancária IA

Data da auditoria: 30/11/2026 · Commit auditado: `8e6b755` (branch `master`)

## 1. Estado real (verificado)

| Área | Situação | Como foi verificado |
|---|---|---|
| Banco / Alembic | 7 migrations lineares, banco em `21eec073e708 (head)`, `alembic check` sem diferenças | `alembic current`, `alembic check` |
| Testes | **50 testes passando** (não 13) — mas todos usam `MagicMock` no lugar do banco; nenhum teste de integração | `python -m unittest discover` |
| Autenticação | Registro, login, `/auth/me`, JWT HS256 com expiração | leitura de código |
| Empresas | CRUD + desativação, checagem owner/admin | leitura de código |
| Documentos | Upload com validação de assinatura (PDF/JPG/PNG/XML/OFX/CSV), hash SHA-256, download, listagem | leitura de código |
| Processamento | **Somente CSV** com colunas fixas `data,descricao,valor` e data ISO. OFX, PDF, XML, JPG e PNG são aceitos no upload, mas o processamento retorna 415 | `app/routes/documents.py:315` |
| Motor | Exato (data+valor), provável, divergente, ambíguo, sem correspondência, sugestão por IA | leitura + testes |
| IA | Chamada real à Responses API via `httpx` (com JSON schema estrito), validação de IDs, confiança e valores | leitura + testes simulados |
| Revisão humana | Aprovar/rejeitar **apenas** matches `suggested` | `app/routes/reconciliations.py:184` |
| Dashboard, relatórios, usuários, assinaturas, integrações, frontend | **Não existem** | — |

## 2. Achados — por gravidade

### Críticos (corrigir antes de qualquer cliente)

1. **Aprovação/rejeição sem controle de perfil nem auditoria.** Os endpoints usam `get_company_for_read` (`app/routes/reconciliations.py:205`), que só verifica vínculo. Não há registro de *quem* decidiu, *quando* e *por quê* — o modelo `ReconciliationMatch` não tem `reviewed_by`, `reviewed_at` nem motivo. O requisito de auditoria da Etapa 4 não é atendido.
2. **A mesma transação pode ser conciliada em várias execuções.** A restrição `uq_reconciliation_transaction` vale só dentro de uma conciliação (`app/models.py:451`). Rodar `POST /reconciliations` duas vezes com os mesmos documentos cria dois conjuntos de matches “exatos” para as mesmas transações.
3. **Isolamento multi-tenant depende só de filtros manuais em cada rota.** Hoje os filtros estão corretos, mas `Transaction`, `ReconciliationMatch` e `ReconciliationMatchItem` não têm `company_id`/`tenant_id` próprios; qualquer consulta nova que esqueça o `join` em `Document` vaza dados. Recomenda-se coluna `tenant_id` + Row-Level Security no PostgreSQL ou um repositório que aplique o filtro obrigatoriamente.
4. **Senha do PostgreSQL versionada no git** (`compose.yaml`) e porta `5432` exposta em todas as interfaces. Mover para `.env`, trocar a senha e publicar só em `127.0.0.1`.
5. **Accountant enxerga todas as empresas do tenant.** O vínculo é tenant↔usuário; não existe vínculo usuário↔empresa. Para escritórios de contabilidade com vários contadores isso costuma ser inaceitável.

### Altos (bugs e lacunas funcionais)

6. **Bug no registro:** `company_data["id"]` é calculado antes do `flush`, então a resposta retorna `"id": "None"` (`app/routes/auth.py:107`). Confirmado: `Company(...).id` é `None` até o flush.
7. **Usuário não consegue descobrir seu `tenant_id` depois do login.** `/auth/me` não retorna vínculos e não existe `GET /tenants`, mas `POST /companies` exige `tenant_id`.
8. **Não há gestão de usuários:** convite, troca de perfil, remoção, recuperação de senha, troca de senha.
9. **Falha de processamento não é registrada.** Em erro de parse o documento continua `received`; o status `error` nunca é usado e não há mensagem de erro nem histórico.
10. **Execução com falha some.** Se o motor lança exceção, o `rollback` apaga o registro de `Reconciliation` — o status `failed` nunca é persistido.
11. **Chamada à IA síncrona dentro da transação do banco** (`reconciliation_engine.py:324`): a requisição HTTP segura uma transação aberta por até 30 s e todas as transações restantes vão num único prompt (estoura contexto em extratos grandes). Precisa ir para uma fila (worker) com lotes.
12. **Regra “provável” quase nunca dispara com dados reais.** Exige mesmo valor, ≤1 dia e similaridade ≥ 0,80. Descrições reais de banco × contabilidade ficam bem abaixo: `"PIX ENVIADO JOAO DA SILVA"` × `"Pagamento fornecedor Joao da Silva"` = 0,64. Além disso, compensações de boleto/TED em fim de semana passam de 1 dia.
13. **Duplicidade confundida com ambiguidade.** Grupos ambíguos são salvos como `duplicate`. Duplicidades dentro de um mesmo documento (2 lançamentos idênticos no extrato sem par contábil) não são detectadas (`_classify_exact_group` retorna `None`). Dois pagamentos legítimos e idênticos em cada lado são bloqueados em vez de pareados.
14. **Confiança “exata” = 100 mesmo com descrições totalmente diferentes**, e a confiança dos demais é só a similaridade textual. Falta um cálculo composto (valor, data, texto, identificadores).
15. **Revisão só funciona para `suggested`.** Matches `probable`, `divergent` e ambíguos — justamente os que precisam de humano — não podem ser aprovados, rejeitados ou resolvidos manualmente. Rejeitar uma sugestão não devolve as transações para uma nova tentativa.
16. **Validação da IA é tudo-ou-nada:** uma sugestão inválida descarta todas as outras. Sem registro de tokens, custo, modelo ou latência.
17. **Upload duplicado com condição de corrida:** o índice `ix_documents_company_hash` não é `UNIQUE`; dois uploads simultâneos do mesmo arquivo passam.
18. **Desempenho do motor:** comparação O(n×m) com `SequenceMatcher` em cada par; com 5.000 × 5.000 linhas são 25 milhões de comparações por etapa.

### Médios / higiene

19. Sem conceito de **conta bancária** e de **período** — a conciliação é sempre 1 documento bancário × 1 documento contábil. Dashboard e filtros da Etapa 5 dependem disso.
20. Sem rate limit no login, sem CORS configurado, sem logs estruturados, sem tratamento global de exceções, sem `/health` checando o banco.
21. Papéis são strings livres sem `CHECK`/enum no banco; comentário em `documents.py:75` cita perfil “somente consulta” que não existe.
22. `requirements.txt` não tem `pytest`; inclui pacotes sem uso (`psycopg2-binary` e `psycopg` juntos, `fastapi-cloud-cli`, OpenTelemetry). Sem separação dev/prod.
23. `.gitignore` contém por engano um comando `cat >> .gitignore <<'EOF'` colado; arquivos `teste_*.csv` soltos na raiz.
24. Rotas misturam `db.query` (legado) e `select()` (2.0); verificação de acesso a empresa duplicada em 4 lugares (`companies.py`, `documents.py` ×2, `transactions.py`).
25. `ON DELETE CASCADE` de `companies → documents → transactions` apaga histórico de auditoria se uma empresa for excluída; prefira apenas desativação.

## 3. Roadmap

Ordem pensada para reduzir retrabalho: primeiro fundação e modelo de dados (que todo o resto usa), depois processamento e motor, depois produto.

### Fase 1 — Consolidação do backend (≈1–2 semanas)
- [ ] Corrigir #6 (id da empresa), #23, #4 (credenciais), #17 (índice único).
- [ ] `GET /me` com vínculos e empresas; `GET /tenants`.
- [ ] Dependência única `require_company_access(min_role)` substituindo as 4 cópias; matriz de permissões por endpoint.
- [ ] Vínculo usuário↔empresa opcional (para accountants restritos).
- [ ] `tenant_id` nas tabelas de dados + RLS (ou repositório com filtro obrigatório) — #3.
- [ ] Tabela `audit_log` (ator, ação, entidade, antes/depois, IP, data).
- [ ] Handler global de erros, logs estruturados, `/health` com banco.
- [ ] Suite de integração com PostgreSQL real (banco de teste via Docker) cobrindo isolamento entre tenants.

### Fase 2 — Processamento de documentos (≈2–3 semanas)
- [ ] Modelo `BankAccount` (banco, agência, conta) e vínculo do documento com conta e período.
- [ ] `DocumentProcessingRun` (status, erro, tentativas, duração) e uso real do status `error`.
- [ ] Fila de processamento (ex.: Celery/RQ/Dramatiq + Redis) e worker.
- [ ] Parsers: **OFX** (ofxparse), **CSV** com mapeamento de colunas configurável, data `dd/mm/aaaa` e decimal `1.234,56`; **XML** de NF-e (chave, emitente, valor, vencimentos); **PDF** com texto (pdfplumber); **PDF escaneado / JPG / PNG** com OCR (Tesseract local ou serviço) + extração assistida por IA.
- [ ] Novos campos em `Transaction`: tipo (débito/crédito), documento/identificador (NSU, nº boleto, chave PIX, nº NF), contraparte, CNPJ/CPF, origem da extração (determinística/OCR/IA) e confiança da extração.
- [ ] Deduplicação de transações entre documentos sobrepostos (extratos com períodos que se cruzam).

### Fase 3 — Motor de conciliação (≈2 semanas)
- [ ] Bloqueio global: transação só pode estar em um match **ativo** (aprovado/exato); tabela ou coluna de estado de conciliação por transação.
- [ ] Separar `ambiguous` de `duplicate`; detectar duplicidade intra-documento.
- [ ] Pareamento ótimo (algoritmo de atribuição) dentro de grupos ambíguos em vez de bloquear tudo.
- [ ] Janela de datas configurável (dias úteis), uso de identificadores (nº documento, CNPJ) como evidência forte.
- [ ] Correspondência 1:N e N:1 (um pagamento quitando várias NFs, tarifas agrupadas).
- [ ] Confiança composta e explicação estruturada (lista de evidências que somaram/subtraíram).
- [ ] Revisão para todos os status, conciliação manual, desfazer aprovação, histórico de decisões com motivo.
- [ ] Indexação por valor antes de comparar texto (resolve #18).

### Fase 4 — IA em produção (≈1–2 semanas)
- [ ] Chamada assíncrona via worker, em lotes, com retentativas e backoff.
- [ ] Tabela `ai_usage` (tenant, modelo, tokens de entrada/saída, custo, latência, resultado).
- [ ] Orçamento por tenant/plano; bloqueio ao exceder.
- [ ] Validação por sugestão (descartar só a inválida e registrar o motivo).
- [ ] Separar `instructions` de `input` na Responses API; prompts versionados; prompts específicos para extração de comprovante, boleto e NF.
- [ ] Conjunto de avaliação (documentos reais anonimizados) para medir precisão antes de trocar prompt/modelo.

### Fase 5 — APIs operacionais (≈2 semanas)
- [ ] Usuários: convite por e-mail, perfis, remoção, troca e recuperação de senha, refresh token.
- [ ] Listagens paginadas e filtráveis de conciliações, divergências, não identificadas.
- [ ] Dashboard: endpoints agregados (por empresa, conta, período e status).
- [ ] Relatórios: geração em background, exportação CSV / XLSX (openpyxl) / PDF (WeasyPrint).

### Fase 6 — Integrações externas (depende de decisões comerciais)
- [ ] E-mail de entrada (caixa por empresa via IMAP ou webhook de inbound — SES/Postmark/Mailgun).
- [ ] WhatsApp Business Cloud API (Meta) — exige conta verificada e número dedicado.
- [ ] Open Finance — para operar sem ser instituição autorizada é necessário um agregador (ex.: Pluggy, Belvo); requer contrato.
- [ ] Credenciais por tenant cifradas (KMS ou `cryptography`/Fernet), webhooks com assinatura verificada.

### Fase 7 — Frontend (≈4–6 semanas)
- [ ] Stack sugerida: React + TypeScript + Vite (ou Next.js), TanStack Query, componentes acessíveis.
- [ ] Ordem: login/cadastro → seleção de empresa → upload/lista de documentos → painel de conciliação com revisão lado a lado → dashboard → relatórios → configurações/usuários → assinatura → landing page.

### Fase 8 — SaaS e cobrança (≈2–3 semanas)
- [ ] Modelos `Plan`, `Subscription`, `Invoice`, `UsageCounter`.
- [ ] Gateway com recorrência e PIX/boleto (ex.: Asaas, Pagar.me, Iugu, Stripe) — webhooks idempotentes.
- [ ] Middleware de limites (empresas, documentos/mês, usuários, tokens de IA) e bloqueio por inadimplência.
- [ ] Painel do administrador da plataforma (super admin separado dos tenants).

### Transversal (antes do primeiro cliente)
- LGPD: política de retenção, exclusão a pedido, registro de tratamento, termos de uso.
- Armazenamento de arquivos em S3 compatível com criptografia; backups do PostgreSQL testados.
- CI (lint, testes, `alembic check`), deploy em contêiner, HTTPS, monitoramento de erros (Sentry já está nas dependências).

## 4. Decisões pendentes do responsável pelo produto

1. Gateway de pagamento (Asaas, Pagar.me, Iugu, Stripe…).
2. OCR: Tesseract local (grátis, menos preciso) × serviço gerenciado (Google Document AI, AWS Textract, Azure) × apenas modelo multimodal.
3. Agregador de Open Finance e se ele entra no MVP.
4. Fila/worker (Celery, RQ, Dramatiq) e hospedagem.
5. Stack do frontend.
6. Convenção de sinais: no extrato, débito é negativo; no arquivo contábil, como vem? Isso muda a regra de “exato”.

## 5. Próximo passo recomendado

Começar pela Fase 1 em três entregas pequenas:
1. **Correções rápidas:** #6, #23, #4, #17, `GET /me` com vínculos, `pytest` no requirements.
2. **Permissões e auditoria:** dependência única de acesso por perfil, `reviewed_by/at/motivo` nos matches, `audit_log`, bloqueio de transação já conciliada (#1, #2).
3. **Testes de integração** com PostgreSQL real cobrindo isolamento entre tenants.
