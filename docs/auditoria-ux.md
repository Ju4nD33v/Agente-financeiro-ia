# Auditoria de interface e fluxos de negócio do Concilia IA

Revisão da branch `feat/auditoria-ux` sobre `4455008`. A validação usou dados fictícios, PostgreSQL isolado e Chrome em larguras de 360 e 1366 pixels. Os testes de uso simulam tarefas de um proprietário de escritório. Não houve entrevistas com usuários ou operações financeiras reais.

## Achados e alterações

| Prioridade | Problema observado | Correção e critério de aceite |
|---|---|---|
| Alta | O saldo aberto aparecia como traço no painel e no financeiro. Um cancelamento continuava exibindo valor em aberto. | O resumo lê open_amount e o lançamento cancelado mantém o valor original com saldo aberto zero. |
| Alta | A contraparte digitada não era vinculada. A recorrência gerava uma única parcela. | Seleção por identificador, cadastro de contraparte, quantidade entre 2 e 60, periodicidade semanal, mensal ou anual e valores em formato brasileiro. |
| Alta | Cancelar o pedido de justificativa podia rejeitar um vínculo. O histórico manual deixava uma pendência vazia. | Cancelamento interrompe a decisão. Resultados sem transações ficam fora do resumo e da lista, preservando o histórico no banco. |
| Alta | Os arquivos começavam a ser processados logo após a seleção. Faltavam revisão e retirada. | Seleção local com retirada individual, confirmação do envio, revisão dos nomes e confirmação do processamento. Cancelar após o envio mantém o documento recebido. |
| Alta | Faltava uma forma segura de retirar importações incorretas. | DELETE /documents/{document_id} exige administrador ou proprietário. Bloqueia vínculos financeiros, fiscais, de conciliação, arquivos de integrações e processamento em andamento. A exclusão confirmada é permanente e auditada. |
| Alta | Conta bancária podia acompanhar uma origem incompatível. | Apenas extrato permite vincular conta. Falhas de upload e processamento têm mensagens separadas. |
| Média | Cadastro não explicava organização e não validava campos específicos da empresa. | Exemplos, ajuda associada ao campo, campos condicionais e edição de empresas por administradores e proprietários. |
| Média | A interface não oferecia manutenção de contas bancárias. | Criar no envio, editar nome e tipo, consultar e desativar nas configurações. |
| Média | Conciliação sem arquivos abria um formulário sem saída. Faltava vínculo manual. | Lista de origens faltantes com atalho. Seleção manual com totais por lado e justificativa para diferença. |
| Média | Baixas sugeridas sem decisão visível. Faltavam edição, estorno e cancelamento. | Ações por lançamento, confirmação de decisões e filtros de parcelas, vencidas e canceladas. |
| Média | Busca apagada persistia e a origem contábil ainda exibia resumo bancário. | Limpar filtros, validação de datas, paginação e origem correta. Ao listar ambas as origens o resumo usa o extrato para evitar contagem dupla. |
| Média | Menu móvel sem saída clara, rótulos sem associação e modais sem controle de foco. | Botão de fechamento, Escape, diálogo nativo, rótulos, foco visível, alertas, indicadores compactos e tabelas empilhadas no celular. |
| Média | Requisições paralelas podiam tentar renovar a sessão simultaneamente. | Uma única renovação em andamento. Atualizações assíncronas do plano e avisos verificam o contexto. |
| Média | Cancelamento de assinatura sem confirmação e retorno do checkout sem ação para atualizar. | Confirmação de cancelamento ou retomada e botão para consultar a situação após o pagamento. |

## Arquitetura e integridade

A aplicação mantém as permissões e regras de negócio na API. A interface oculta ações incompatíveis em documentos, conciliação e financeiro. A retirada bloqueia o documento e as transações antes da verificação dos vínculos. O banco confirma a exclusão antes da remoção do arquivo privado. A cota mensal considera a união dos documentos e dos eventos de envio da organização.

O código 204 indica retirada concluída. Se o registro for removido e o armazenamento falhar, a API retorna 202 e registra o erro para limpeza operacional. Não há fila automática para esta limpeza. O código 409 preserva documentos vinculados. Nenhuma migração de esquema foi necessária.

## Testes reproduzíveis

1. Use um servidor de desenvolvimento descartável em 127.0.0.1 na porta 8011 com banco próprio, migrações aplicadas, usuário restrito e armazenamento separado. Não use dados reais. O teste cria uma conta, envia arquivos e exclui um rascunho fictício.
2. Execute `python -m pytest -q` com o PostgreSQL de teste configurado conforme o README. Resultado da revisão de API com 422 aprovações e um aviso de descontinuação do OpenTelemetry.
3. Com Node e Chrome instalados, disponibilize Playwright 1.66.1 no caminho de módulos de teste e execute `node tests/browser/ux.cjs`. A variável opcional UX_SCREENSHOTS indica a pasta para as capturas. Os arquivos de teste não precisam entrar no pacote de produção.
4. O roteiro cadastra a organização e a empresa, edita, cria a conta bancária, retira um arquivo antes do envio, cancela o processamento e testa cancelar e confirmar a retirada. Importa extrato e razão, concilia, desfaz e refaz manualmente. Verifica três resultados, busca, contraparte, duas parcelas de R$ 1.500,25, baixa parcial, estorno, cancelamento, saldo restante, recarga, menu e desativação de conta.
5. O roteiro percorre 15 destinos em duas larguras e verifica erros e largura da página. Inclui painel, documentos, movimentações, conciliação, financeiro, fiscal, tributos, assistente, relatórios, empresas e as cinco abas de configurações. Houve inspeção visual adicional em documentos, conciliação, financeiro e contas bancárias.

## Limites e próximas revisões

- A navegação pelas 15 telas não certifica cada combinação de botões, perfil e navegador. Restam testes com leitores de tela, dispositivos físicos, Safari e Firefox e sessões observadas com usuários.
- Conectores externos, cobranças reais, limites de carga e recuperação de desastres não foram exercitados nesta revisão. A exceção de auditoria anterior do Pillow permanece.
- O financeiro consulta até 500 contrapartes e 500 baixas recentes. Grandes volumes exigem busca e paginação específicas. Priorizar separação gradual do JavaScript por área, com testes de contrato de respostas para os indicadores.
- Os dados usados na demonstração local são separados dos testes automatizados. Atualizar a página para receber os novos arquivos estáticos.
