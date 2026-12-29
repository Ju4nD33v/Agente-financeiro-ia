# Termos de Uso e Aviso de Privacidade (B2B)

**Situação: minuta técnica, ainda não aprovada para publicação comercial.** Público definido: empresas e escritórios de contabilidade. O conteúdo está centralizado em [app/services/legal.py](../app/services/legal.py).

## Como funciona

- `GET /legal/terms` é público e devolve as seções completas, a identificação do fornecedor, versão, SHA-256, estado de minuta e disponibilidade do cadastro. A resposta tem `Cache-Control: no-store`.
- O cadastro e o aceite de convite têm uma caixa obrigatória, desmarcada inicialmente. O diálogo é acessível por teclado, pode ser fechado com Esc e permite salvar o texto em arquivo.
- Clientes de API enviam `accept_terms: true` e `terms_version` obtida do GET na mesma requisição de cadastro ou aceitação do convite. Uma versão antiga recebe 409 e exige novo aceite; ausência/recusa recebe 422. Em produção, documento não liberado recebe 503.
- O evento `legal.terms_accepted` guarda versão, digest, snapshot do documento, origem do aceite (cadastro/convite), identificação, horário do servidor e contexto técnico (IP e agente de usuário). É gravado na mesma transação, sem senha nem token. A prova é um registro de manifestação afirmativa, não prova de leitura integral nem assinatura certificada ICP-Brasil.
- Logins de contas existentes não são bloqueados por essa mudança. A política de revisão e novo aceite para contas existentes ainda precisa ser implementada antes de alterarem termos vigentes.

## Configuração e bloqueio de produção

Em ambiente de desenvolvimento/teste, a minuta pode ser usada com dados fictícios. Em produção, novos cadastros e aceites de convite ficam indisponíveis enquanto `LEGAL_TERMS_APPROVED=false`. Preencha no ambiente seguro de implantação (não publique dados privados no Git):

```dotenv
LEGAL_PROVIDER_NAME=
LEGAL_PROVIDER_CNPJ=
LEGAL_PROVIDER_ADDRESS=
LEGAL_SUPPORT_EMAIL=
LEGAL_PRIVACY_EMAIL=
LEGAL_TERMS_APPROVED=false
```

Após completar o processo abaixo, revise o texto efetivo e somente então mude a flag para `true`. A API valida identificação, CNPJ e formato dos e-mails na inicialização. A flag e a validação não são certificação jurídica.

## Checklist para lançamento

- [ ] Identificar razão social, CNPJ, endereço e canais reais do fornecedor.
- [ ] Advogado revisar a minuta e o contrato comercial: preços, renovação, cancelamento, responsabilidades, suporte, SLAs e direitos aplicáveis.
- [ ] Mapear controlador/operador por finalidade; documentar bases legais, fluxos, instruções e acordo de tratamento de dados (DPA) com organizações.
- [ ] Identificar fornecedores e suboperadores efetivos, incluindo armazenamento, cobrança, IA e integrações; revisar contratos e transferências internacionais.
- [ ] Estabelecer cronograma de retenção, descarte seguro, exportação, backup e acesso restrito aos logs de aceite; definir canal e procedimento de atendimento a titulares.
- [ ] Definir processo de incidentes, escalonamento e notificações conforme LGPD e ANPD; testar restauração e respostas.
- [ ] Validar o fluxo de aceite, arquivamento e evidência; definir comunicação e reaceite de alterações contratuais para clientes vigentes.

Aceitar termos não equivale a consentimento amplo para tratamento de dados. Um contrato não impede ajuizamento de ações, não exclui deveres legais e não substitui práticas efetivas de segurança e privacidade. Mesmo B2B, a aplicação do CDC depende da relação concreta; direitos obrigatórios ficam preservados.

## Referências oficiais

- [LGPD — Lei 13.709/2018](https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2018/lei/l13709.htm).
- [Código de Defesa do Consumidor — Lei 8.078/1990](https://www.planalto.gov.br/ccivil_03/leis/l8078compilado.htm).
- [MP 2.200-2/2001 — documentos eletrônicos, art. 10](https://www.planalto.gov.br/ccivil_03/mpv/antigas_2001/2200-2.htm).
- [ANPD — portal institucional, direitos dos titulares, guias e regulamentação de incidentes](https://www.gov.br/anpd/pt-br).
