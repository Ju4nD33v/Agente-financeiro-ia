"""
Compatibilidade: o parser de CSV agora fica em
app/services/document_processor/csv_parser.py (formatos brasileiros,
delimitadores variados, colunas de debito/credito).
"""

from app.services.document_processor.common import ParsedTransaction
from app.services.document_processor.csv_parser import parse


__all__ = ["ParsedTransaction", "parse_csv_transactions"]


def parse_csv_transactions(content: bytes) -> list[ParsedTransaction]:
    return parse(content).transactions
