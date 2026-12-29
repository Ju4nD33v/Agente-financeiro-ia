# Correção da CI do PR #8 — CVE-2026-137940

Na [execução 22](https://github.com/Ju4nD33v/Agente-financeiro-ia/actions/runs/52565770685), migrations, 631 testes Python, artefato HTTP e build Docker passaram. O único job que falhou foi `pip-audit`: Pillow 13.0.0, CVE-2026-137940, sem versão de correção publicada no índice consultado naquela execução.

O [aviso do mantenedor](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9) informa a correção planejada para 13.1.0. Em 29/12/2026, [PyPI](https://pypi.org/project/pillow/) ainda apresentava 13.0.0 como release mais recente. Não foi reintroduzido `--ignore-vuln`, não foi desativado o job e não foi usada uma versão fictícia.

## Alteração

- Removidas Pillow, fpdf2 (que depende de Pillow) e fonttools (dependência transitiva do fpdf2) do lock.
- Validação integral de JPEG e PNG por ImageMagick em processo separado, com detecção por assinatura, formato explícito, resolução máxima de 40 MP, limite de 32.000 px por lado, tempo, memória e sem cache em disco. Delegates, filtros e arquivos indiretos são vedados pela política dedicada.
- PDF textual com pypdf, já presente no projeto: cabeçalhos, resumo, tabelas paginadas, notas e rodapé, com dados escapados. A apresentação é levemente diferente; o conteúdo e os formatos de exportação JSON/PDF/XLSX permanecem.
- ImageMagick fornecido pela distribuição na CI e na imagem Docker; no ambiente Python nativo, precisa estar instalado e atualizado. O pip-audit continua avaliando as dependências Python, não os pacotes do sistema operacional.
- Testes de regressão para PNG/JPEG válidos, corrompidos, formatos não suportados, resolução excedida, ausência do validador e PDF com 150 linhas, acentos, valores e paginação.

Agradecimento à auditoria: o alerta foi corrigido por remoção real das dependências, não por alteração do critério de sucesso.
