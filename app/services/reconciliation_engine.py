import logging
import httpx
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.audit import record_event
from app.config import get_settings
from app.models import (
    Document,
    DocumentSource,
    DocumentStatus,
    Transaction,
    Reconciliation,
    ReconciliationStatus,
    ReconciliationMatch,
    ReconciliationMatchItem,
    MatchStatus,
)

from app.services.ai_reconciliation import (
    AIReconciliationError,
    build_ai_reconciliation_payload,
    request_ai_suggestions,
)

from app.services.reconciliation_rules import (
    classify_transaction_pair,
    description_similarity,
)


logger = logging.getLogger(__name__)
def _classify_exact_group(bank_count: int, accounting_count: int):
    """Classifica grupos com mesma data e valor."""

    if bank_count == 1 and accounting_count == 1:
        return "exact"

    if bank_count > 0 and accounting_count > 0:
        if bank_count > 1 or accounting_count > 1:
            return "duplicate"

    return None


def _save_match(
    db: Session,
    reconciliation_id: UUID,
    status: MatchStatus,
    bank_items: list[Transaction],
    accounting_items: list[Transaction],
    rule: str,
    explanation: str,
    confidence: Decimal | None = None,
):
    """Salva um resultado e vincula suas transações."""

    match = ReconciliationMatch(
        reconciliation_id=reconciliation_id,
        status=status,
        confidence=confidence,
        rule=rule,
        explanation=explanation,
    )

    db.add(match)
    db.flush()

    for transaction in bank_items + accounting_items:
        db.add(
            ReconciliationMatchItem(
                reconciliation_id=reconciliation_id,
                match_id=match.id,
                transaction_id=transaction.id,
            )
        )

    return match


def _candidate_components(
    bank_items: list[Transaction],
    accounting_items: list[Transaction],
    expected_status: str,
):
    """
    Cria grupos de transações candidatas.

    Cada grupo representa um conjunto de possíveis associações.
    A função permite identificar quando existe mais de uma
    associação possível para a mesma transação.
    """

    bank_by_id = {item.id: item for item in bank_items}
    accounting_by_id = {item.id: item for item in accounting_items}

    bank_edges = defaultdict(set)
    accounting_edges = defaultdict(set)

    for bank in bank_items:
        for accounting in accounting_items:

            result = classify_transaction_pair(
                first_date=bank.transaction_date,
                first_description=bank.description,
                first_amount=bank.amount,
                second_date=accounting.transaction_date,
                second_description=accounting.description,
                second_amount=accounting.amount,
            )

            if result == expected_status:
                bank_edges[bank.id].add(accounting.id)
                accounting_edges[accounting.id].add(bank.id)

    components = []
    visited_bank = set()
    visited_accounting = set()

    for bank in bank_items:

        if bank.id in visited_bank or not bank_edges[bank.id]:
            continue

        component_bank = set()
        component_accounting = set()

        stack = [("bank", bank.id)]

        while stack:

            side, transaction_id = stack.pop()

            if side == "bank":

                if transaction_id in visited_bank:
                    continue

                visited_bank.add(transaction_id)
                component_bank.add(transaction_id)

                for accounting_id in bank_edges[transaction_id]:
                    stack.append(("accounting", accounting_id))

            else:

                if transaction_id in visited_accounting:
                    continue

                visited_accounting.add(transaction_id)
                component_accounting.add(transaction_id)

                for bank_id in accounting_edges[transaction_id]:
                    stack.append(("bank", bank_id))

        components.append(
            {
                "bank": [
                    bank_by_id[item_id]
                    for item_id in component_bank
                ],
                "accounting": [
                    accounting_by_id[item_id]
                    for item_id in component_accounting
                ],
                "ambiguous": (
                    any(
                        len(bank_edges[item_id]) > 1
                        for item_id in component_bank
                    )
                    or any(
                        len(accounting_edges[item_id]) > 1
                        for item_id in component_accounting
                    )
                ),
            }
        )

    return components, bank_edges, accounting_edges


def _process_candidate_stage(
    db: Session,
    reconciliation_id: UUID,
    bank_remaining: dict,
    accounting_remaining: dict,
    expected_status: str,
):
    """Processa correspondências prováveis ou divergentes."""

    bank_items = list(bank_remaining.values())
    accounting_items = list(accounting_remaining.values())

    components, bank_edges, accounting_edges = _candidate_components(
        bank_items,
        accounting_items,
        expected_status,
    )

    matched_count = 0
    duplicate_count = 0

    for component in components:

        component_bank = component["bank"]
        component_accounting = component["accounting"]

        if component["ambiguous"]:

            _save_match(
                db=db,
                reconciliation_id=reconciliation_id,
                status=MatchStatus.duplicate,
                bank_items=component_bank,
                accounting_items=component_accounting,
                rule=f"ambiguous_{expected_status}_candidates",
                explanation=(
                    "Existem múltiplas associações possíveis. "
                    "A conciliação automática foi evitada."
                ),
            )

            duplicate_count += 1

        else:

            bank = component_bank[0]
            accounting = component_accounting[0]

            similarity = description_similarity(
                bank.description,
                accounting.description,
            )

            confidence_value = similarity * 100

            if expected_status == "probable":

                date_difference = abs(
                    (bank.transaction_date - accounting.transaction_date).days
                )

                confidence_value -= date_difference * 5

            confidence = Decimal(
                str(round(confidence_value, 2))
            ).quantize(Decimal("0.01"))

            if expected_status == "probable":

                _save_match(
                    db=db,
                    reconciliation_id=reconciliation_id,
                    status=MatchStatus.probable,
                    bank_items=[bank],
                    accounting_items=[accounting],
                    rule="similar_description_nearby_date",
                    explanation=(
                        "Valor coincidente, data próxima e "
                        "descrições semelhantes."
                    ),
                    confidence=confidence,
                )

            else:

                _save_match(
                    db=db,
                    reconciliation_id=reconciliation_id,
                    status=MatchStatus.divergent,
                    bank_items=[bank],
                    accounting_items=[accounting],
                    rule="similar_description_different_amount",
                    explanation=(
                        "Data e descrição semelhantes, "
                        "mas os valores financeiros são diferentes."
                    ),
                    confidence=confidence,
                )

            matched_count += 1

        for transaction in component_bank:
            bank_remaining.pop(transaction.id, None)

        for transaction in component_accounting:
            accounting_remaining.pop(transaction.id, None)

    return matched_count, duplicate_count


def _apply_ai_suggestions(
    db: Session,
    reconciliation_id: UUID,
    bank_remaining: dict,
    accounting_remaining: dict,
) -> int:
    """Analisa transações restantes e salva sugestões da IA."""

    settings = get_settings()

    if (
        not settings.ai_reconciliation_enabled
        or not bank_remaining
        or not accounting_remaining
    ):
        return 0

    api_key = (
        settings.openai_api_key.get_secret_value()
        if settings.openai_api_key
        else None
    )
    model = settings.openai_model

    bank_items = list(bank_remaining.values())
    accounting_items = list(accounting_remaining.values())

    try:
        payload = build_ai_reconciliation_payload(
            bank_items,
            accounting_items,
        )

        with httpx.Client(timeout=settings.ai_request_timeout_seconds) as client:
            suggestions = request_ai_suggestions(
                payload=payload,
                api_key=api_key,
                model=model,
                bank_transaction_ids=set(bank_remaining.keys()),
                accounting_transaction_ids=set(
                    accounting_remaining.keys()
                ),
                bank_transactions=bank_items,
                accounting_transactions=accounting_items,
                client=client,
            )

    except (AIReconciliationError, httpx.HTTPError) as error:
        logger.warning(
            "Análise por IA indisponível. "
            "A conciliação continuará sem sugestões: %s",
            error,
        )
        return 0

    suggested_count = 0

    for suggestion in suggestions:
        bank_id = suggestion["bank_transaction_id"]
        accounting_id = suggestion["accounting_transaction_id"]

        bank_transaction = bank_remaining.get(bank_id)
        accounting_transaction = accounting_remaining.get(accounting_id)

        if bank_transaction is None or accounting_transaction is None:
            continue

        _save_match(
            db=db,
            reconciliation_id=reconciliation_id,
            status=MatchStatus.suggested,
            bank_items=[bank_transaction],
            accounting_items=[accounting_transaction],
            rule="ai_suggestion",
            explanation=suggestion["explanation"],
            confidence=Decimal(str(suggestion["confidence"])),
        )

        bank_remaining.pop(bank_id)
        accounting_remaining.pop(accounting_id)

        suggested_count += 1

    return suggested_count


def _record_failed_run(db: Session, run_info: dict, tenant_id, error) -> None:
    """
    Registra a execucao que falhou (o rollback apagaria tudo).
    Nao mascara o erro original: se o registro falhar, so e logado.
    """

    try:
        failed = Reconciliation(
            status=ReconciliationStatus.failed,
            finished_at=datetime.now(timezone.utc),
            **run_info,
        )
        db.add(failed)
        db.flush()

        record_event(
            db,
            action="reconciliation.failed",
            actor_user_id=run_info["created_by"],
            tenant_id=tenant_id,
            company_id=run_info["company_id"],
            entity_type="reconciliation",
            entity_id=failed.id,
            # So o tipo do erro: a mensagem pode conter detalhes internos.
            details={"error_type": type(error).__name__},
        )
        db.commit()

    except Exception:
        db.rollback()
        logger.exception("Nao foi possivel registrar a conciliacao com falha.")


def execute_reconciliation(
    db: Session,
    company_id: UUID,
    user_id: UUID,
    bank_document_id: UUID,
    accounting_document_id: UUID,
    tenant_id: UUID | None = None,
):
    # 1. Validar documentos diferentes.

    if bank_document_id == accounting_document_id:
        raise HTTPException(
            status_code=422,
            detail="Informe dois documentos diferentes.",
        )

    # 2. Buscar documentos dentro da empresa autenticada.

    documents = (
        db.query(Document)
        .filter(
            Document.id.in_([
                bank_document_id,
                accounting_document_id,
            ]),
            Document.company_id == company_id,
        )
        .all()
    )

    documents_by_id = {
        document.id: document
        for document in documents
    }

    bank_document = documents_by_id.get(bank_document_id)
    accounting_document = documents_by_id.get(
        accounting_document_id
    )

    if not bank_document or not accounting_document:
        raise HTTPException(
            status_code=404,
            detail="Um ou ambos os documentos não foram encontrados.",
        )

    # 3. Validar origem.

    if bank_document.source != DocumentSource.bank:
        raise HTTPException(
            status_code=422,
            detail="O primeiro documento deve ser bancário.",
        )

    if accounting_document.source != DocumentSource.accounting:
        raise HTTPException(
            status_code=422,
            detail="O segundo documento deve ser contábil.",
        )

    # 4. Validar processamento.

    if (
        bank_document.status != DocumentStatus.extracted
        or accounting_document.status != DocumentStatus.extracted
    ):
        raise HTTPException(
            status_code=409,
            detail="Os dois documentos precisam estar processados.",
        )

    # 5. Buscar transações.

    bank_transactions = (
        db.query(Transaction)
        .filter(
            Transaction.document_id == bank_document_id
        )
        .order_by(Transaction.row_number.asc())
        .all()
    )

    accounting_transactions = (
        db.query(Transaction)
        .filter(
            Transaction.document_id == accounting_document_id
        )
        .order_by(Transaction.row_number.asc())
        .all()
    )

    if not bank_transactions or not accounting_transactions:
        raise HTTPException(
            status_code=422,
            detail="Os dois documentos precisam possuir transações.",
        )

    all_dates = [
        item.transaction_date
        for item in bank_transactions + accounting_transactions
    ]

    started_at = datetime.now(timezone.utc)

    # Dados da execucao, usados tambem para registrar uma falha.
    run_info = dict(
        company_id=company_id,
        created_by=user_id,
        started_at=started_at,
        bank_document_id=bank_document_id,
        accounting_document_id=accounting_document_id,
        bank_account_id=bank_document.bank_account_id,
        period_start=min(all_dates),
        period_end=max(all_dates),
    )

    try:

        # 6. Criar execução.

        reconciliation = Reconciliation(
            status=ReconciliationStatus.processing,
            **run_info,
        )

        db.add(reconciliation)
        db.flush()

        bank_remaining = {
            item.id: item
            for item in bank_transactions
        }

        accounting_remaining = {
            item.id: item
            for item in accounting_transactions
        }

        exact_matches = 0
        probable_matches = 0
        divergent_matches = 0
        duplicate_matches = 0
        suggested_matches = 0
        unmatched_transactions = 0

        # 7. Prioridade: correspondências exatas.

        bank_groups = defaultdict(list)
        accounting_groups = defaultdict(list)

        for transaction in bank_transactions:
            key = (
                transaction.transaction_date,
                Decimal(transaction.amount),
            )
            bank_groups[key].append(transaction)

        for transaction in accounting_transactions:
            key = (
                transaction.transaction_date,
                Decimal(transaction.amount),
            )
            accounting_groups[key].append(transaction)

        all_keys = sorted(
            set(bank_groups) | set(accounting_groups),
            key=lambda item: (item[0], item[1]),
        )

        for key in all_keys:

            bank_items = bank_groups.get(key, [])
            accounting_items = accounting_groups.get(key, [])

            classification = _classify_exact_group(
                len(bank_items),
                len(accounting_items),
            )

            if classification == "exact":

                _save_match(
                    db=db,
                    reconciliation_id=reconciliation.id,
                    status=MatchStatus.exact,
                    bank_items=bank_items,
                    accounting_items=accounting_items,
                    rule="exact_date_amount",
                    explanation=(
                        "Data e valor coincidem entre "
                        "o documento bancário e o contábil."
                    ),
                    confidence=Decimal("100.00"),
                )

                exact_matches += 1

                bank_remaining.pop(bank_items[0].id, None)
                accounting_remaining.pop(accounting_items[0].id, None)

            elif classification == "duplicate":

                _save_match(
                    db=db,
                    reconciliation_id=reconciliation.id,
                    status=MatchStatus.duplicate,
                    bank_items=bank_items,
                    accounting_items=accounting_items,
                    rule="duplicate_date_amount",
                    explanation=(
                        "Existem lançamentos repetidos com "
                        "a mesma data e valor. "
                        "A associação automática foi evitada."
                    ),
                )

                duplicate_matches += 1

                for transaction in bank_items:
                    bank_remaining.pop(transaction.id, None)

                for transaction in accounting_items:
                    accounting_remaining.pop(transaction.id, None)

        # 8. Correspondências prováveis.

        probable_matches, probable_duplicates = (
            _process_candidate_stage(
                db=db,
                reconciliation_id=reconciliation.id,
                bank_remaining=bank_remaining,
                accounting_remaining=accounting_remaining,
                expected_status="probable",
            )
        )

        duplicate_matches += probable_duplicates

        # 9. Divergências.

        divergent_matches, divergent_duplicates = (
            _process_candidate_stage(
                db=db,
                reconciliation_id=reconciliation.id,
                bank_remaining=bank_remaining,
                accounting_remaining=accounting_remaining,
                expected_status="divergent",
            )
        )

        duplicate_matches += divergent_duplicates

                # 10. Sugestões de conciliação por IA.

        suggested_matches = _apply_ai_suggestions(
            db=db,
            reconciliation_id=reconciliation.id,
            bank_remaining=bank_remaining,
            accounting_remaining=accounting_remaining,
        )

        # 11. Transações sem correspondência.


        for transaction in bank_remaining.values():

            _save_match(
                db=db,
                reconciliation_id=reconciliation.id,
                status=MatchStatus.unmatched,
                bank_items=[transaction],
                accounting_items=[],
                rule="no_candidate_found",
                explanation=(
                    "Nenhuma correspondência foi encontrada "
                    "no documento contábil."
                ),
            )

            unmatched_transactions += 1

        for transaction in accounting_remaining.values():

            _save_match(
                db=db,
                reconciliation_id=reconciliation.id,
                status=MatchStatus.unmatched,
                bank_items=[],
                accounting_items=[transaction],
                rule="no_candidate_found",
                explanation=(
                    "Nenhuma correspondência foi encontrada "
                    "no documento bancário."
                ),
            )

            unmatched_transactions += 1

        # 12. Finalizar execução.

        reconciliation.status = ReconciliationStatus.completed
        reconciliation.finished_at = datetime.now(timezone.utc)

        record_event(
            db,
            action="reconciliation.executed",
            actor_user_id=user_id,
            tenant_id=tenant_id,
            company_id=company_id,
            entity_type="reconciliation",
            entity_id=reconciliation.id,
            details={
                "bank_document_id": bank_document_id,
                "accounting_document_id": accounting_document_id,
                "exact": exact_matches,
                "probable": probable_matches,
                "divergent": divergent_matches,
                "duplicate": duplicate_matches,
                "suggested": suggested_matches,
                "unmatched": unmatched_transactions,
            },
        )

        db.commit()
        db.refresh(reconciliation)

        return {
            "id": reconciliation.id,
            "company_id": reconciliation.company_id,
            "status": reconciliation.status.value,
            "bank_account_id": reconciliation.bank_account_id,
            "bank_document_id": reconciliation.bank_document_id,
            "accounting_document_id": reconciliation.accounting_document_id,
            "period_start": reconciliation.period_start,
            "period_end": reconciliation.period_end,
            "total_bank_transactions": len(bank_transactions),
            "total_accounting_transactions": len(accounting_transactions),
            "exact_matches": exact_matches,
            "probable_matches": probable_matches,
            "divergent_matches": divergent_matches,
            "unmatched_transactions": unmatched_transactions,
            "duplicate_matches": duplicate_matches,
            "suggested_matches": suggested_matches,
        }

    except Exception as error:
        db.rollback()
        _record_failed_run(db, run_info, tenant_id, error)
        raise
