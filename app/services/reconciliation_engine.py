import logging
import httpx
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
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
    MAX_DATE_DIFFERENCE_DAYS,
    classify_transaction_pair,
    normalize_description,
    pair_confidence,
    party_similarity,
)


logger = logging.getLogger(__name__)

# Matches que "prendem" as transacoes: elas nao entram em novas execucoes
# (P2). Rejeitadas, sem par e ambiguas voltam a ser tentadas.
LOCKED_STATUSES = (
    MatchStatus.exact,
    MatchStatus.probable,
    MatchStatus.divergent,
    MatchStatus.suggested,
    MatchStatus.approved,
    MatchStatus.manual,
)


@dataclass
class Item:
    """
    Transacao vista pelo motor. `amount` ja esta na convencao de sinais
    do extrato (o arquivo contabil pode usar o sinal invertido — P12).
    """

    id: UUID
    transaction_date: object
    description: str
    amount: Decimal
    counterparty_document: str | None = None


def _item(transaction, factor: int = 1) -> Item:
    return Item(
        id=transaction.id,
        transaction_date=transaction.transaction_date,
        description=transaction.description,
        amount=Decimal(transaction.amount) * factor,
        counterparty_document=getattr(transaction, "counterparty_document", None),
    )


def detect_accounting_sign(bank_transactions, accounting_transactions) -> int:
    """
    1 = mesma convencao (saida negativa nos dois arquivos);
    -1 = arquivo contabil com sinal invertido (ex.: debito na conta Banco
    = entrada). Escolhe a convencao que gera mais pares de data e valor.
    """

    bank_keys = {(t.transaction_date, Decimal(t.amount)) for t in bank_transactions}
    same = sum((t.transaction_date, Decimal(t.amount)) in bank_keys for t in accounting_transactions)
    inverted = sum((t.transaction_date, -Decimal(t.amount)) in bank_keys for t in accounting_transactions)
    return -1 if inverted > same else 1


def locked_transaction_ids(db: Session, company_id: UUID, transaction_ids) -> set[UUID]:
    """Transacoes ja conciliadas (ou em revisao) em execucoes concluidas."""

    if not transaction_ids:
        return set()

    return set(db.scalars(
        select(ReconciliationMatchItem.transaction_id)
        .join(ReconciliationMatch, ReconciliationMatch.id == ReconciliationMatchItem.match_id)
        .join(Reconciliation, Reconciliation.id == ReconciliationMatchItem.reconciliation_id)
        .where(
            Reconciliation.company_id == company_id,
            Reconciliation.status == ReconciliationStatus.completed,
            ReconciliationMatch.status.in_(LOCKED_STATUSES),
            ReconciliationMatchItem.transaction_id.in_(list(transaction_ids)),
        )
    ).all())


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

    # Indice para evitar comparar todos com todos (P15): provaveis exigem
    # o mesmo valor; divergencias, a mesma data.
    index = defaultdict(list)
    for accounting in accounting_items:
        key = (
            Decimal(accounting.amount)
            if expected_status == "probable"
            else accounting.transaction_date
        )
        index[key].append(accounting)

    for bank in bank_items:
        key = Decimal(bank.amount) if expected_status == "probable" else bank.transaction_date
        for accounting in index.get(key, []):

            result = classify_transaction_pair(
                first_date=bank.transaction_date,
                first_description=bank.description,
                first_amount=bank.amount,
                second_date=accounting.transaction_date,
                second_description=accounting.description,
                second_amount=accounting.amount,
                first_document=getattr(bank, "counterparty_document", None),
                second_document=getattr(accounting, "counterparty_document", None),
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

            similarity = party_similarity(
                bank.description,
                accounting.description,
                getattr(bank, "counterparty_document", None),
                getattr(accounting, "counterparty_document", None),
            )

            date_difference = abs(
                (bank.transaction_date - accounting.transaction_date).days
            )

            confidence = pair_confidence(
                expected_status,
                similarity,
                date_difference,
                amount_difference=Decimal(bank.amount) - Decimal(accounting.amount),
                reference_amount=Decimal(accounting.amount),
            )

            if expected_status == "probable":

                _save_match(
                    db=db,
                    reconciliation_id=reconciliation_id,
                    status=MatchStatus.probable,
                    bank_items=[bank],
                    accounting_items=[accounting],
                    rule="similar_description_nearby_date",
                    explanation=(
                        f"Valor coincidente, {date_difference} dia(s) de diferença "
                        f"(até {MAX_DATE_DIFFERENCE_DAYS}) e contraparte/descrição "
                        f"compatível ({similarity:.0%})."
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
                        "Data e descrição semelhantes, mas os valores são diferentes: "
                        f"extrato {Decimal(bank.amount):.2f} x contábil "
                        f"{Decimal(accounting.amount):.2f} "
                        f"(diferença {Decimal(bank.amount) - Decimal(accounting.amount):.2f})."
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


def _pair_by_similarity(bank_items: list, accounting_items: list) -> list[tuple]:
    """Pareia grupos do mesmo tamanho pela melhor descricao (gulosamente)."""

    candidates = sorted(
        (
            party_similarity(b.description, a.description,
                             b.counterparty_document, a.counterparty_document),
            bi, ai,
        )
        for bi, b in enumerate(bank_items)
        for ai, a in enumerate(accounting_items)
    )
    used_bank, used_accounting, pairs = set(), set(), []
    for similarity, bi, ai in reversed(candidates):
        if bi in used_bank or ai in used_accounting:
            continue
        used_bank.add(bi)
        used_accounting.add(ai)
        pairs.append((bank_items[bi], accounting_items[ai], similarity))
    return pairs


def _intra_document_duplicates(remaining: dict) -> list[list]:
    """Lancamentos repetidos (data, valor e descricao) no mesmo arquivo (P9)."""

    groups = defaultdict(list)
    for item in remaining.values():
        key = (item.transaction_date, Decimal(item.amount), normalize_description(item.description))
        groups[key].append(item)
    return [items for items in groups.values() if len(items) > 1]


def _load_documents(db, company_id, bank_document_id, accounting_document_id):
    # Trava os documentos: duas execucoes simultaneas sobre os mesmos
    # arquivos sao serializadas (a segunda ve os matches da primeira).
    documents = db.scalars(
        select(Document)
        .where(
            Document.id.in_([bank_document_id, accounting_document_id]),
            Document.company_id == company_id,
        )
        .order_by(Document.id)
        .with_for_update()
    ).all()
    return {document.id: document for document in documents}


def execute_reconciliation(
    db: Session,
    company_id: UUID,
    user_id: UUID,
    bank_document_id: UUID,
    accounting_document_id: UUID,
    tenant_id: UUID | None = None,
    rerun: bool = False,
    accounting_sign: str = "auto",
):
    """
    Concilia um extrato com um documento contabil.

    - Transacoes ja conciliadas em execucoes anteriores ficam de fora (P2).
    - Os mesmos documentos so sao conciliados de novo com `rerun=True`,
      que tenta apenas as pendencias.
    - accounting_sign: "same", "inverted" ou "auto" (P12).
    """

    if bank_document_id == accounting_document_id:
        raise HTTPException(
            status_code=422,
            detail="Informe dois documentos diferentes.",
        )

    documents_by_id = _load_documents(db, company_id, bank_document_id, accounting_document_id)

    bank_document = documents_by_id.get(bank_document_id)
    accounting_document = documents_by_id.get(accounting_document_id)

    if not bank_document or not accounting_document:
        raise HTTPException(
            status_code=404,
            detail="Um ou ambos os documentos não foram encontrados.",
        )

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

    if (
        bank_document.status != DocumentStatus.extracted
        or accounting_document.status != DocumentStatus.extracted
    ):
        raise HTTPException(
            status_code=409,
            detail="Os dois documentos precisam estar processados.",
        )

    previous = db.scalar(
        select(Reconciliation.id).where(
            Reconciliation.company_id == company_id,
            Reconciliation.bank_document_id == bank_document_id,
            Reconciliation.accounting_document_id == accounting_document_id,
            Reconciliation.status == ReconciliationStatus.completed,
        ).limit(1)
    )

    if previous and not rerun:
        raise HTTPException(
            status_code=409,
            detail={
                "message": (
                    "Estes documentos já foram conciliados. Para tentar novamente "
                    "somente as pendências, envie rerun=true."
                ),
                "reconciliation_id": str(previous),
            },
        )

    bank_transactions = db.scalars(
        select(Transaction)
        .where(Transaction.document_id == bank_document_id)
        .order_by(Transaction.row_number.asc())
    ).all()

    accounting_transactions = db.scalars(
        select(Transaction)
        .where(Transaction.document_id == accounting_document_id)
        .order_by(Transaction.row_number.asc())
    ).all()

    if not bank_transactions or not accounting_transactions:
        raise HTTPException(
            status_code=422,
            detail="Os dois documentos precisam possuir transações.",
        )

    locked = locked_transaction_ids(
        db, company_id, [t.id for t in bank_transactions + accounting_transactions]
    )

    bank_pending = [t for t in bank_transactions if t.id not in locked]
    accounting_pending = [t for t in accounting_transactions if t.id not in locked]

    if not bank_pending and not accounting_pending:
        raise HTTPException(
            status_code=409,
            detail="Todas as transações destes documentos já foram conciliadas.",
        )

    if accounting_sign == "inverted":
        factor = -1
    elif accounting_sign == "same":
        factor = 1
    else:
        factor = detect_accounting_sign(bank_pending, accounting_pending)

    bank_items_all = [_item(t) for t in bank_pending]
    accounting_items_all = [_item(t, factor) for t in accounting_pending]

    all_dates = [
        item.transaction_date
        for item in bank_transactions + accounting_transactions
    ]

    started_at = datetime.now(timezone.utc)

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

        reconciliation = Reconciliation(
            status=ReconciliationStatus.processing,
            **run_info,
        )

        db.add(reconciliation)
        db.flush()

        bank_remaining = {item.id: item for item in bank_items_all}
        accounting_remaining = {item.id: item for item in accounting_items_all}

        exact_matches = 0
        duplicate_matches = 0
        unmatched_transactions = 0

        # 1. Exatas: mesma data e mesmo valor.

        bank_groups = defaultdict(list)
        accounting_groups = defaultdict(list)

        for item in bank_items_all:
            bank_groups[(item.transaction_date, item.amount)].append(item)

        for item in accounting_items_all:
            accounting_groups[(item.transaction_date, item.amount)].append(item)

        for key in sorted(set(bank_groups) & set(accounting_groups)):

            bank_items = bank_groups[key]
            accounting_items = accounting_groups[key]

            classification = _classify_exact_group(len(bank_items), len(accounting_items))

            if classification == "exact" or len(bank_items) == len(accounting_items):
                # Grupos do mesmo tamanho: pagamentos legitimos repetidos
                # sao pareados pela descricao em vez de bloqueados (P9).
                paired = len(bank_items) > 1
                for bank, accounting, similarity in _pair_by_similarity(bank_items, accounting_items):
                    _save_match(
                        db=db,
                        reconciliation_id=reconciliation.id,
                        status=MatchStatus.exact,
                        bank_items=[bank],
                        accounting_items=[accounting],
                        rule="exact_date_amount_paired" if paired else "exact_date_amount",
                        explanation=(
                            "Data e valor coincidem entre o documento bancário e o contábil"
                            + (
                                f"; {len(bank_items)} lançamentos iguais em cada lado, "
                                "pareados pela descrição." if paired else "."
                            )
                            + ("" if similarity >= 0.5 else
                               " Descrições pouco semelhantes: confira a contraparte.")
                        ),
                        confidence=pair_confidence("exact", similarity, 0),
                    )
                    exact_matches += 1
                    bank_remaining.pop(bank.id, None)
                    accounting_remaining.pop(accounting.id, None)

            elif classification == "duplicate":

                _save_match(
                    db=db,
                    reconciliation_id=reconciliation.id,
                    status=MatchStatus.duplicate,
                    bank_items=bank_items,
                    accounting_items=accounting_items,
                    rule="duplicate_date_amount",
                    explanation=(
                        f"{len(bank_items)} lançamento(s) no extrato e {len(accounting_items)} "
                        "no contábil com a mesma data e valor. "
                        "A associação automática foi evitada: possível duplicidade."
                    ),
                )

                duplicate_matches += 1

                for transaction in bank_items:
                    bank_remaining.pop(transaction.id, None)

                for transaction in accounting_items:
                    accounting_remaining.pop(transaction.id, None)

        # 2. Provaveis e 3. divergencias.

        probable_matches, probable_duplicates = _process_candidate_stage(
            db=db,
            reconciliation_id=reconciliation.id,
            bank_remaining=bank_remaining,
            accounting_remaining=accounting_remaining,
            expected_status="probable",
        )

        divergent_matches, divergent_duplicates = _process_candidate_stage(
            db=db,
            reconciliation_id=reconciliation.id,
            bank_remaining=bank_remaining,
            accounting_remaining=accounting_remaining,
            expected_status="divergent",
        )

        duplicate_matches += probable_duplicates + divergent_duplicates

        # 4. Duplicidades dentro do mesmo arquivo (P9).

        for side, remaining in (("bank", bank_remaining), ("accounting", accounting_remaining)):
            for items in _intra_document_duplicates(remaining):
                _save_match(
                    db=db,
                    reconciliation_id=reconciliation.id,
                    status=MatchStatus.duplicate,
                    bank_items=items if side == "bank" else [],
                    accounting_items=items if side == "accounting" else [],
                    rule="duplicate_within_document",
                    explanation=(
                        f"{len(items)} lançamentos idênticos (data, valor e descrição) no "
                        + ("extrato" if side == "bank" else "documento contábil")
                        + " sem correspondência: possível lançamento em duplicidade."
                    ),
                )
                duplicate_matches += 1
                for item in items:
                    remaining.pop(item.id, None)

        # 5. Sugestoes da IA.

        suggested_matches = _apply_ai_suggestions(
            db=db,
            reconciliation_id=reconciliation.id,
            bank_remaining=bank_remaining,
            accounting_remaining=accounting_remaining,
        )

        # 6. Sem correspondencia.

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

        reconciliation.status = ReconciliationStatus.completed
        reconciliation.finished_at = datetime.now(timezone.utc)

        sign = "inverted" if factor == -1 else "same"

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
                "rerun": bool(previous),
                "accounting_sign": sign,
                "skipped_already_reconciled": len(locked),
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
            "accounting_sign": sign,
            "skipped_already_reconciled": len(locked),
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
