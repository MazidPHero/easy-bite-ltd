
"""Build Excel and printable reports from the worksheet's exact figures."""
import io
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Lock

from django.conf import settings
from django.template.loader import render_to_string
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import costing as c


PDF_LOCK = Lock()
FORMATS = {"weight": "#,##0.00", "number": "#,##0.####",
           "count": "#,##0", "percent": "0.00%"}


def report_context(data, labels, language, company_name, products):
    result = c.calculate(data)
    metrics = [*c.SUMMARY_METRICS, ("cartons", "count"), ("rate", "money"),
               *c.SHIPPING_METRICS, *c.PROFIT_METRICS]
    summary = {**result["summary"], "cartons": data["cartons"], "rate": data["rate"]}
    columns = [(labels[key], kind) for key, kind in c.PRODUCT_FIELDS]
    columns.extend((labels[key], "name") for key in ("sku", "pack_size", "expiry"))
    rows = []
    for source, calculated in zip(data["products"], result["rows"]):
        product = products.get(source.get("product_id"))
        rows.append([*(source.get(key, calculated.get(key)) for key, _ in c.PRODUCT_FIELDS),
                     product.sku if product else "", product.pack_size if product else "", source.get("expiry", "")])
    return {
        "language": language, "labels": labels, "company_name": company_name,
        "columns": columns,
        "metrics": [(labels[key], kind, summary[key]) for key, kind in metrics],
        "rows": rows,
        "display_metrics": [(labels[key], c.display(summary[key], kind, labels)) for key, kind in metrics],
        "display_rows": [[c.display(value, kind, labels) for value, (_, kind) in zip(row, columns)]
                         for row in rows],
        "show_profit_hint": bool(rows) and not result["prices_complete"],
        "warning": labels.get(result["warning"], ""),
    }


def header(sheet, values):
    sheet.append(values)
    for cell in sheet[1]:
        cell.fill = PatternFill("solid", fgColor="155B44")
        cell.font = Font(color="FFFFFF", bold=True)
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    sheet.row_dimensions[1].height = 34
    sheet.freeze_panes = "A2"


def number(cell, value, kind, currency_format):
    if value is not None:
        cell.value = int(value) if kind == "count" else float(value)
    cell.number_format = currency_format if kind == "money" else FORMATS[kind]


def excel_report(context):
    book = Workbook()
    summary = book.active
    english = context["language"] == "en"
    prefix = "Tk " if english else "৳"
    currency_format = f'"{prefix}"#,##0.00;-"{prefix}"#,##0.00'
    summary.title = "Summary" if english else "সারাংশ"
    header(summary, (context["labels"]["summary"], "BDT / kg"))
    summary.column_dimensions["A"].width = 36
    summary.column_dimensions["B"].width = 22
    for index, (label, kind, value) in enumerate(context["metrics"], start=2):
        summary.cell(index, 1, label)
        number(summary.cell(index, 2), value, kind, currency_format)
    for note in (context["warning"], context["labels"]["profit_hint"] if context["show_profit_hint"] else ""):
        if note:
            summary.append([note])
            summary.merge_cells(start_row=summary.max_row, end_row=summary.max_row, start_column=1, end_column=2)
            summary.cell(summary.max_row, 1).alignment = Alignment(wrap_text=True)
            summary.row_dimensions[summary.max_row].height = 30
    if context.get("shipment_metadata"):
        shipment = book.create_sheet("Shipment" if english else "চালান")
        header(shipment, (context["labels"]["draft_details"], context["labels"]["number"]))
        shipment.column_dimensions["A"].width = 30
        shipment.column_dimensions["B"].width = 38
        for label, value in context["shipment_metadata"]:
            shipment.append([label, value])
            shipment.cell(shipment.max_row, 2).data_type = "s"

    products = book.create_sheet("Products" if english else "পণ্য")
    columns = context["columns"]
    header(products, [label for label, _ in columns])
    for index, (_, kind) in enumerate(columns, start=1):
        products.column_dimensions[get_column_letter(index)].width = 30 if kind == "name" else 21
    for row_index, row in enumerate(context["rows"], start=2):
        for col_index, (value, (_, kind)) in enumerate(zip(row, columns), start=1):
            cell = products.cell(row_index, col_index)
            if kind == "name":
                cell.value = value
                cell.data_type = "s"  # Treat even names beginning with "=" as literal text.
            else:
                number(cell, value, kind, currency_format)
    products.auto_filter.ref = products.dimensions
    output = io.BytesIO()
    book.save(output)
    output.seek(0)
    return output


def browser_binary():
    roots = [os.environ.get(key) for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
    for folder in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe"):
        for root in filter(None, roots):
            path = Path(root) / folder
            if path.is_file():
                return str(path)
    for command in ("chromium", "google-chrome"):
        if path := shutil.which(command):
            return path
    raise FileNotFoundError("No installed Chromium browser for PDF rendering")


def pdf_report(context):
    # One isolated renderer at a time keeps PDF exports from consuming the server.
    if not PDF_LOCK.acquire(blocking=False):
        raise OSError("The PDF renderer is busy")
    try:
        with TemporaryDirectory(prefix="easy-bite-costing-", ignore_cleanup_errors=True) as directory:
            work = Path(directory)
            page, pdf = work / "costing.html", work / "costing.pdf"
            font = settings.BASE_DIR / "static/vendor/NotoSansBengali.ttf"
            shutil.copyfile(font, work / "font.ttf")
            page.write_text(render_to_string("costing_report.html", {
                **context, "font_url": "font.ttf", "pdf_render": True,
            }), encoding="utf-8")
            subprocess.run([
                browser_binary(), "--headless", "--no-first-run", "--disable-background-networking",
                "--disable-component-update", f"--user-data-dir={work / 'profile'}",
                "--no-pdf-header-footer", f"--print-to-pdf={pdf}", page.as_uri(),
            ], cwd=work, check=True, timeout=20, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return io.BytesIO(pdf.read_bytes())
    finally:
        PDF_LOCK.release()
