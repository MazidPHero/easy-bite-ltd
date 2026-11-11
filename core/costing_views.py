
"""Authenticated views for the costing worksheet and its reports."""
import json
import logging
import subprocess

from django.http import FileResponse, Http404, JsonResponse
from django.db import transaction
from django.shortcuts import render
from django.templatetags.static import static
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_safe

from . import costing as c
from .costing_reports import excel_report, pdf_report, report_context
from .models import Company, CostingSheet, DEFAULT_COMPANY_NAME
from .permissions import allows
from .services import audit
from .views import access

logger = logging.getLogger(__name__)


def worksheet():
    sheet = CostingSheet.objects.filter(pk=1).first()
    return (c.validate(sheet.data), sheet.revision) if sheet else (c.default_data(), 0)


@require_safe
@access(area="costing")
@never_cache
def costing(request):
    data, revision = worksheet()
    labels = c.labels_for(request.LANGUAGE_CODE)
    return render(request, "costing.html", {
        "active": "costing", "title": labels["title"], "subtitle": labels["subtitle"],
        "labels": labels, "editable": allows(request.user, "costing", write=True),
        "columns": c.PRODUCT_FIELDS,
        "input_units": {
            "quantity": labels["packet_unit"], "weight": labels["gram_unit"],
            "buy": labels["currency"], "sell": labels["currency"],
        },
        "metrics": c.SUMMARY_METRICS, "shipping_metrics": c.SHIPPING_METRICS,
        "profit_amounts": (("landed", "profit_cost"), ("sales", "sales"), ("profit", "profit")),
        "state": {"data": data, "revision": revision, "default": c.default_data(),
                  "limit": c.MAX_PRODUCTS, "labels": labels, "result": c.present(c.calculate(data), labels)},
    })


@require_POST
@access(write=True, area="costing")
@never_cache
def save_costing(request):
    labels = c.labels_for(request.LANGUAGE_CODE)
    if len(request.body) > 150_000:
        return JsonResponse({"message": labels["invalid"]}, status=400)
    try:
        payload = json.loads(request.body)
        if not isinstance(payload, dict) or type(payload.get("revision")) is not int:
            raise ValueError
        data = c.validate(payload.get("data"))
    except c.InvalidInputs as error:
        return JsonResponse({"field": error.field, "message": labels[error.label]}, status=400)
    except (ValueError, UnicodeError, RecursionError):
        return JsonResponse({"message": labels["invalid"]}, status=400)

    result = c.present(c.calculate(data), labels)
    if result["warning"] == "negative":
        return JsonResponse({"result": result, "field": "gross_kg", "message": labels["negative"]}, status=400)

    with transaction.atomic():
        sheet, _ = CostingSheet.objects.select_for_update().get_or_create(pk=1)
        if sheet.revision != payload["revision"]:
            return JsonResponse({"message": labels["conflict"]}, status=409)
        if sheet.data != data:
            sheet.data = data
            sheet.revision += 1
            sheet.save(update_fields=["data", "revision", "updated_at"])
            audit(request.user, "save_costing", sheet, {"revision": sheet.revision})
    return JsonResponse({"revision": sheet.revision, "result": result})


@require_safe
@access(area="costing")
@never_cache
def costing_report(request, kind):
    if kind not in {"excel", "pdf", "print"}:
        raise Http404
    data, _ = worksheet()
    language = request.LANGUAGE_CODE
    labels = c.labels_for(language)
    company = Company.objects.first()
    company_name = company.name if company else DEFAULT_COMPANY_NAME
    context = report_context(data, labels, language, company_name)
    filename = f"easy-bite-costing-{timezone.localdate()}"
    if kind == "excel":
        return FileResponse(excel_report(context), as_attachment=True, filename=f"{filename}.xlsx")
    context["font_url"] = static("vendor/NotoSansBengali.ttf")
    if kind == "pdf":
        try:
            return FileResponse(pdf_report(context), as_attachment=True, filename=f"{filename}.pdf")
        except (OSError, subprocess.SubprocessError):
            logger.exception("Costing PDF generation failed")
            context["notice"] = labels["no_pdf"]
    return render(request, "costing_report.html", context)
