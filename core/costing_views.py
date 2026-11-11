
"""Authenticated views for the costing worksheet and its reports."""
import json
import logging
import re
import subprocess
import uuid
from datetime import date
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import F, Q
from django.http import FileResponse, Http404, JsonResponse
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.static import static
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from . import costing as c
from .forms import ShipmentProductForm
from .costing_reports import excel_report, pdf_report, report_context
from .models import Company, CostingSheet, DEFAULT_COMPANY_NAME, Product
from .permissions import allows
from .services import audit, create_purchase, save_product_form
from .views import access, forbidden

logger = logging.getLogger(__name__)


class ShipmentDetails(forms.Form):
    shipment_date = forms.DateField(required=False, input_formats=["%Y-%m-%d"])
    supplier = forms.CharField(required=False, max_length=150)
    reference = forms.CharField(required=False, max_length=100)


def stock_products():
    return Product.objects.filter(unit="pack")


def product_choice(product):
    size = re.fullmatch(r'\s*([0-9]+(?:\.[0-9]+)?)\s*(g|gm|gram|গ্রাম|kg|কেজি)\s*',
                        product.pack_size.translate(c.BN_DIGITS), re.IGNORECASE)
    weight = ""
    if size:
        grams = Decimal(size[1]) * (1000 if size[2].lower() in {"kg", "কেজি"} else 1)
        if grams > 0 and grams < 10**9 and grams.normalize().as_tuple().exponent >= -4:
            weight = format(grams.normalize(), "f")
    return {
        "id": str(product.pk), "label": str(product), "name": product.name[:120],
        "sku": product.sku, "size": product.pack_size, "weight": weight,
        "photo": reverse("media", args=[product.photo.name]) if product.photo else "",
        "sell": str(product.selling_price) if product.selling_price is not None else "",
    }


def shipment_product_form(labels, *args):
    form = ShipmentProductForm(*args)
    for field, key in {"name": "name", "sku": "sku", "pack_size": "pack_size",
                       "selling_price": "product_price", "photo": "photo", "active": "orderable"}.items():
        form.fields[field].label = labels[key]
    form.fields["sku"].help_text = labels["sku_hint"]
    form.fields["photo"].widget.attrs["accept"] = "image/*"
    return form


@require_POST
@access(write=True, area="costing")
@transaction.atomic
def costing_product_new(request, pk):
    if not allows(request.user, "products", write=True):
        return forbidden(request)
    sheet = get_object_or_404(CostingSheet.objects.select_for_update(), pk=pk)
    labels = c.labels_for(request.LANGUAGE_CODE)
    if sheet.purchase_id:
        return JsonResponse({"errors": [labels["received_readonly"]]}, status=409)
    form = shipment_product_form(labels, request.POST, request.FILES)
    product = save_product_form(request.user, form)
    if product is None:
        return JsonResponse({"errors": [f"{form.fields[key].label}: {error}"
                                       for key in form.fields for error in form.errors.get(key, [])]}, status=400)
    return JsonResponse({"product": product_choice(product)}, status=201)


def shipment_metadata(sheet, labels):
    return [
        (labels["number"], sheet.number),
        (labels["shipment_date"], sheet.shipment_date.isoformat() if sheet.shipment_date else "—"),
        (labels["supplier"], sheet.supplier or "—"),
        (labels["reference"], sheet.reference or "—"),
        (labels["status"], labels["received" if sheet.purchase_id else "draft"]),
    ]


@require_safe
@access(area="costing")
@never_cache
def costing(request):
    labels = c.labels_for(request.LANGUAGE_CODE)
    search = request.GET.get("q", "").strip()[:150]
    shipments = CostingSheet.objects.order_by(F("shipment_date").desc(nulls_last=True), "-pk")
    if search:
        match = Q(supplier__icontains=search) | Q(reference__icontains=search)
        number = search.upper().removeprefix("SH-")
        if number.isascii() and number.isdecimal() and len(number) <= 18:
            match |= Q(pk=int(number))
        shipments = shipments.filter(match)
    page = Paginator(shipments, 25).get_page(request.GET.get("page"))
    rows = []
    for sheet in page:
        summary = c.calculate(c.validate(sheet.data))["summary"]
        rows.append({
            "sheet": sheet,
            "packets": c.display(summary["packets"], "count", labels),
            "total": c.display(summary["landed"], "money", labels),
        })
    return render(request, "costing_shipments.html", {
        "active": "costing", "title": labels["title"], "subtitle": labels["history_help"],
        "labels": labels, "editable": allows(request.user, "costing", write=True),
        "page": page, "rows": rows, "search": search,
    })


@require_POST
@access(write=True, area="costing")
def costing_new(request):
    sheet = CostingSheet.objects.create(data=c.empty_shipment())
    return redirect("costing_detail", pk=sheet.pk)


@require_safe
@access(area="costing")
@never_cache
def costing_detail(request, pk):
    sheet = get_object_or_404(CostingSheet, pk=pk)
    data = c.validate(sheet.data)
    labels = c.labels_for(request.LANGUAGE_CODE)
    editable = not sheet.purchase_id and allows(request.user, "costing", write=True)
    products = stock_products()
    if not editable:
        products = products.filter(pk__in=[row.get("product_id") for row in data["products"] if row.get("product_id")])
    return render(request, "costing.html", {
        "active": "costing", "title": sheet.number, "subtitle": labels["title"], "sheet": sheet,
        "labels": labels, "editable": editable,
        "product_form": shipment_product_form(labels) if editable and allows(request.user, "products", write=True) else None,
        "can_receive": editable and allows(request.user, "purchases", write=True),
        "can_view_purchase": sheet.purchase_id and allows(request.user, "purchases"),
        "columns": c.PRODUCT_FIELDS,
        "input_units": {
            "quantity": labels["packet_unit"], "weight": labels["gram_unit"],
            "buy": labels["currency"], "sell": labels["currency"],
        },
        "metrics": c.SUMMARY_METRICS, "shipping_metrics": c.SHIPPING_METRICS,
        "profit_amounts": (("sales", "sales"), ("landed", "profit_cost")),
        "state": {"data": data, "revision": sheet.revision, "default": c.default_data() if sheet.legacy else None,
                  "catalogue": [product_choice(product) for product in products],
                  "limit": c.MAX_PRODUCTS, "labels": labels, "result": c.present(c.calculate(data), labels)},
    })


@require_POST
@access(write=True, area="costing")
@never_cache
def save_costing(request, pk=1):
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

    details = {}
    if "details" in payload:
        submitted = payload["details"]
        if not isinstance(submitted, dict) or any(not isinstance(value, str) for value in submitted.values()):
            return JsonResponse({"message": labels["details_error"]}, status=400)
        form = ShipmentDetails(submitted)
        if not form.is_valid():
            return JsonResponse({"message": labels["details_error"], "field": next(iter(form.errors))}, status=400)
        details = form.cleaned_data

    result = c.present(c.calculate(data), labels)
    if result["warning"] == "negative":
        return JsonResponse({"result": result, "field": "gross_kg", "message": labels["negative"]}, status=400)

    with transaction.atomic():
        sheet = get_object_or_404(CostingSheet.objects.select_for_update(), pk=pk)
        if sheet.purchase_id or sheet.revision != payload["revision"]:
            return JsonResponse({"message": labels["conflict"]}, status=409)
        changed = [field for field, value in details.items() if getattr(sheet, field) != value]
        if sheet.data != data or changed:
            sheet.data = data
            for field in changed:
                setattr(sheet, field, details[field])
            sheet.revision += 1
            sheet.save(update_fields=["data", "revision", "updated_at", *changed])
            audit(request.user, "save_costing", sheet, {"revision": sheet.revision})
    return JsonResponse({"revision": sheet.revision, "result": result})


@require_http_methods(["GET", "HEAD", "POST"])
@access(write=True, area="costing")
@never_cache
@transaction.atomic
def costing_receive(request, pk):
    if not allows(request.user, "purchases", write=True):
        return forbidden(request)
    sheets = CostingSheet.objects.select_for_update() if request.method == "POST" else CostingSheet.objects.all()
    sheet = get_object_or_404(sheets, pk=pk)
    if sheet.purchase_id:
        return redirect("costing_detail", pk=sheet.pk)
    labels = c.labels_for(request.LANGUAGE_CODE)
    data = c.validate(sheet.data)
    result = c.calculate(data)
    summary = result["summary"]
    products = stock_products()
    if request.method == "POST":
        products = products.select_for_update()
    product_ids = {row.get("product_id") for row in data["products"] if row.get("product_id")}
    products = {product.pk: product for product in products.filter(pk__in=product_ids).order_by("pk")}
    lines = [
        {"product": products.get(row.get("product_id")), "quantity": row["quantity"],
         "rate": row["buy"], "batch": f"{sheet.number}-{index}",
         "expiry": date.fromisoformat(row["expiry"]) if row.get("expiry") else None}
        for index, row in enumerate(data["products"], start=1)
    ]
    errors = []
    if not sheet.shipment_date or not sheet.supplier or not lines:
        errors.append(labels["receive_required"])
    if any(line["product"] is None for line in lines):
        errors.append(labels["receive_match"])
    if result["warning"] == "negative":
        errors.append(labels["negative"])
    if summary["landed"] is not None and (
        not 0 < c.rounded_units(summary["landed"], 2) < 10**18
        or c.rounded_units(summary["shipping"], 2) >= 10**16
    ):
        errors.append(labels["receive_cost"])

    ready = not errors
    line_costs = c.booked_costs(result) if summary["landed"] is not None else [None] * len(lines)
    if ready and request.method == "POST":
        if request.POST.get("revision") != str(sheet.revision):
            errors.append(labels["receive_changed"])
        elif request.POST.get("confirmed") != "yes":
            errors.append(labels["confirm_required"])
        else:
            try:
                purchase = create_purchase(
                    request.user,
                    {"date": sheet.shipment_date, "supplier": sheet.supplier,
                     "reference": sheet.reference or sheet.number,
                     "shipping": Decimal(c.rounded_units(summary["shipping"], 2)).scaleb(-2),
                     "notes": sheet.number},
                    lines,
                    uuid.uuid4(),
                    landed_values=line_costs,
                )
            except ValidationError as error:
                errors.extend(error.messages)
            else:
                sheet.purchase = purchase
                sheet.revision += 1
                sheet.save(update_fields=["purchase", "revision", "updated_at"])
                audit(request.user, "receive_costing", sheet, {"purchase": purchase.pk})
                messages.success(request, labels["receive_success"])
                return redirect("costing_detail", pk=sheet.pk)

    return render(request, "costing_receive.html", {
        "active": "costing", "title": labels["receive_review"], "subtitle": sheet.number,
        "sheet": sheet, "labels": labels, "errors": errors, "ready": ready,
        "metadata": shipment_metadata(sheet, labels)[:-1],
        "lines": zip(lines, data["products"], [c.display(cost, "money", labels) for cost in line_costs]),
        "total": c.display(summary["landed"], "money", labels),
    })


@require_safe
@access(area="costing")
@never_cache
def costing_report(request, kind, pk=1):
    if kind not in {"excel", "pdf", "print"}:
        raise Http404
    sheet = get_object_or_404(CostingSheet, pk=pk)
    data = c.validate(sheet.data)
    language = request.LANGUAGE_CODE
    labels = c.labels_for(language)
    company = Company.objects.first()
    company_name = company.name if company else DEFAULT_COMPANY_NAME
    products = Product.objects.in_bulk([row["product_id"] for row in data["products"] if row.get("product_id")])
    context = report_context(data, labels, language, company_name, products)
    context["shipment_metadata"] = shipment_metadata(sheet, labels)
    filename = f"easy-bite-{sheet.number.lower()}"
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
