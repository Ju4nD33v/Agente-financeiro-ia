"""Estados compartilhados entre indicadores, revisão e bloqueio do motor."""

from sqlalchemy import select

from app.models import (
    MatchStatus,
    Reconciliation,
    ReconciliationMatch,
    ReconciliationMatchItem,
    ReconciliationStatus,
)

# Só estes estados encerram a conciliação para fins de indicadores.
CONFIRMED_STATUSES = (MatchStatus.exact, MatchStatus.approved, MatchStatus.manual)
REVIEW_STATUSES = (MatchStatus.probable, MatchStatus.divergent, MatchStatus.suggested)


def transaction_ids_by_status(company_id, statuses):
    """IDs vinculados a execuções concluídas da empresa, inclusive no histórico.

    Usar IN/NOT IN sobre esta consulta evita contar uma transação mais de
    uma vez quando existem várias execuções ou conciliações agrupadas.
    """
    return (
        select(ReconciliationMatchItem.transaction_id)
        .join(ReconciliationMatch, ReconciliationMatch.id == ReconciliationMatchItem.match_id)
        .join(Reconciliation, Reconciliation.id == ReconciliationMatchItem.reconciliation_id)
        .where(
            Reconciliation.company_id == company_id,
            Reconciliation.status == ReconciliationStatus.completed,
            ReconciliationMatch.status.in_(statuses),
        )
    )
