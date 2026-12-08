"""
Processamento universal de documentos (Modulo 1).

Fluxo: arquivo -> extrator pelo formato (CSV, XLS/XLSX, OFX, XML fiscal,
PDF com texto, imagem/PDF digitalizado via IA) -> resultado padronizado
(`ExtractionResult`) -> validacoes (periodo, duplicidades, empresa) ->
gravacao (transacoes / documentos fiscais) ou revisao humana.
"""
