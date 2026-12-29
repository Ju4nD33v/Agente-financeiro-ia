"""Painel de indicadores e relatorios em JSON, PDF e Excel (Modulo 7)."""

from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.audit import record_event
from app.database import get_db
from app.permissions import CompanyAccess, company_viewer
from app.services.billing import feature_available, require_subscription
from app.services.financial import service as financial
from app.services.reports import builders, export


router = APIRouter(tags=["Painel e relatórios"])

MEDIA_TYPES = {
    "pdf": "application/pdf",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
REPORT_FEATURES = {"fiscal_documents": "conciliacao_fiscal", "tax": "receita_federal_cbs"}


def _period(period_start: date | None, period_end: date | None) -> tuple[date, date]:
    today = financial.today()
    start = period_start or today.replace(day=1)
    end = period_end or today
    if end < start:
        raise HTTPException(status_code=422, detail="period_end deve ser posterior a period_start.")
    if (end - start) > timedelta(days=366):
        raise HTTPException(status_code=422, detail="O período máximo é de um ano.")
    return start, end


@router.get("/dashboard")
def get_dashboard(
    period_start: date | None = None,
    period_end: date | None = None,
    access: CompanyAccess = Depends(company_viewer),
    db: Session = Depends(get_db),
):
    start, end = _period(period_start, period_end)
    tenant = access.company.tenant_id
    return builders.dashboard(
        db, access.company, start, end,
        include_fiscal=feature_available(db, tenant, "conciliacao_fiscal"),
        include_tax=feature_available(db, tenant, "receita_federal_cbs"),
    )


@router.get("/reports")
def list_reports(access: CompanyAccess = Depends(company_viewer), db: Session = Depends(get_db)):
    return [{"key": key, "formats": ["json", "pdf", "xlsx"]} for key in builders.REPORTS
            if key not in REPORT_FEATURES or feature_available(db, access.company.tenant_id, REPORT_FEATURES[key])]


@router.get("/reports/{report_key}")
def get_report(
    report_key: str,
    period_start: date | None = None,
    period_end: date | None = None,
    format: str = Query("json", pattern="^(json|pdf|xlsx)$"),
    access: CompanyAccess = Depends(company_viewer),
    db: Session = Depends(get_db),
):
    builder = builders.REPORTS.get(report_key)
    if builder is None:
        raise HTTPException(status_code=404, detail="Relatório não encontrado.")
    start, end = _period(period_start, period_end)
    tenant = access.company.tenant_id
    if report_key in REPORT_FEATURES:
        require_subscription(db, tenant, REPORT_FEATURES[report_key])
    options = {}
    if report_key in {"divergences", "monthly"}:
        options["include_fiscal"] = feature_available(db, tenant, "conciliacao_fiscal")
    if report_key == "monthly":
        options["include_tax"] = feature_available(db, tenant, "receita_federal_cbs")
    report = builder(db, access.company, start, end, **options)

    if format == "json":
        return report.as_dict()

    content = export.to_pdf(report) if format == "pdf" else export.to_xlsx(report)
    record_event(
        db, action="report.exported", actor_user_id=access.user.id, tenant_id=access.company.tenant_id,
        company_id=access.company_id, entity_type="report", entity_id=None,
        details={"report": report_key, "format": format, "period_start": start.isoformat(),
                 "period_end": end.isoformat()},
    )
    db.commit()
    filename = f"{report_key}_{start:%Y%m%d}_{end:%Y%m%d}.{format}"
    return Response(
        content=content, media_type=MEDIA_TYPES[format],
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
