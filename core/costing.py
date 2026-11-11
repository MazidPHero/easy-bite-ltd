
"""Validation and exact landed-cost calculations for individual shipments."""
import re
from datetime import date
from decimal import Decimal
from fractions import Fraction


MAX_PRODUCTS = 100
BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
LABELS = {
    "title": ("পণ্য কস্টিং ও শিপিং", "Product Costing & Shipping"),
    "subtitle": ("ক্রয়, শিপিং ও বিক্রয়দর থেকে সম্ভাব্য লাভের হিসাব।",
                 "Plan landed costs and profit using your buying, shipping and selling prices."),
    "history": ("চালানের তালিকা", "Shipment history"),
    "history_help": ("চালান খুলে পণ্য, কস্ট ও স্টকে গ্রহণের তথ্য দেখুন।",
                     "Open a shipment to review its items, costs and stock receipt."),
    "new": ("নতুন চালান", "New shipment"),
    "number": ("চালান নম্বর", "Shipment no."),
    "shipment_date": ("চালানের তারিখ", "Shipment date"),
    "supplier": ("সরবরাহকারী", "Supplier"),
    "reference": ("ইনভয়েস / রেফারেন্স", "Invoice / reference"),
    "status": ("স্টকে গ্রহণের অবস্থা", "Receipt Status"),
    "draft": ("স্টকে গ্রহণ বাকি", "Awaiting Stock Receipt"),
    "received": ("স্টকে গৃহীত", "Stock Received"),
    "no_shipments": ("এখনো কোনো চালান নেই।", "No shipments yet."),
    "no_matches": ("এই খোঁজে কোনো চালান পাওয়া যায়নি।", "No shipments match your search."),
    "search": ("চালান নম্বর, সরবরাহকারী বা রেফারেন্স", "Shipment no., supplier or reference"),
    "filter": ("খুঁজুন", "Search"),
    "clear_filter": ("সব দেখুন", "Show all"),
    "previous": ("আগের পৃষ্ঠা", "Previous"),
    "next": ("পরের পৃষ্ঠা", "Next"),
    "receive": ("স্টকে গ্রহণ করুন", "Receive into stock"),
    "receive_review": ("স্টকে গ্রহণের আগে যাচাই করুন", "Review stock receipt"),
    "confirm_receive": ("স্টক ও ক্রয় রেকর্ড করুন", "Record stock and purchase"),
    "receive_check": ("আমি পণ্য ও পরিমাণ মিলিয়েছি। এই চালান আগে স্টকে যোগ করা হয়নি।",
                      "I verified the items and quantities, and this shipment has not already been added to stock."),
    "receive_help": ("ক্রয়ের বিল তৈরি হবে। টাকা পরিশোধের এন্ট্রি ওই বিল থেকে দিতে পারবেন।",
                     "A purchase bill will be created. Record payments from that bill."),
    "receive_required": ("স্টকে গ্রহণের আগে চালানের তারিখ, সরবরাহকারী ও অন্তত একটি পণ্য দিন।",
                         "Enter the shipment date, supplier and at least one product before receiving stock."),
    "receive_match": ("স্টকে গ্রহণের জন্য প্রতিটি সারিতে প্যাক/পিস এককের স্টক পণ্য বেছে নিন।",
                      "Choose a stock product measured in packs/pieces for each row before receiving."),
    "receive_cost": ("স্টকে গ্রহণের জন্য মোট কস্ট শূন্যের বেশি এবং অনুমোদিত সীমার মধ্যে দিন।",
                     "The total cost must be positive and within the supported range."),
    "receive_success": ("চালান, স্টক এবং ক্রয়ের হিসাব সংরক্ষিত হয়েছে।",
                        "Shipment, stock and purchase were recorded."),
    "purchase_link": ("ক্রয়ের রেকর্ড দেখুন", "View purchase record"),
    "stock_product": ("স্টকের পণ্য", "Stock product"),
    "select_product": ("স্টকের পণ্য বেছে নিন", "Select stock product"),
    "product_search": ("নাম বা SKU দিয়ে খুঁজুন", "Search by name or SKU"),
    "new_product": ("নতুন পণ্য সেটআপ", "Set up new product"),
    "product_setup_failed": ("পণ্য সংরক্ষণ করা যায়নি। তথ্য যাচাই করে আবার চেষ্টা করুন।", "Product could not be saved. Check the details and try again."),
    "close": ("বন্ধ করুন", "Close"),
    "save_product": ("পণ্য সংরক্ষণ করুন", "Save product"),
    "expiry": ("মেয়াদ শেষ", "Expiry date"),
    "expiry_error": ("মেয়াদ শেষ হওয়ার সঠিক তারিখ দিন।", "Enter a valid expiry date."),
    "sku": ("পণ্যের কোড (SKU)", "Product code (SKU)"),
    "sku_hint": ("খালি রাখলে কোড তৈরি হবে।", "Leave blank to generate a code."),
    "pack_size": ("প্যাক সাইজ", "Pack size"),
    "product_price": ("বিক্রয়দর", "Selling price"),
    "photo": ("পণ্যের ছবি", "Product photo"),
    "orderable": ("অর্ডারের জন্য চালু", "Available for orders"),
    "unknown_product": ("পণ্যটি আর পাওয়া যাচ্ছে না", "Product no longer available"),
    "draft_details": ("চালানের তথ্য", "Shipment details"),
    "details_error": ("চালানের তারিখ বা লেখা ঠিক করুন।", "Correct the shipment date or text."),
    "received_readonly": ("চালানটি স্টকে গৃহীত হয়েছে। এখান থেকে হিসাব ও রিপোর্ট দেখুন।",
                          "This shipment was received into stock. View its costing and reports here."),
    "confirm_required": ("স্টকে গ্রহণের আগে নিশ্চিতকরণের ঘরটি টিক দিন।",
                         "Tick the confirmation box before receiving stock."),
    "receive_changed": ("চালানটি বদলেছে। তথ্য আবার যাচাই করে স্টকে গ্রহণ করুন।",
                        "The shipment changed. Review the latest details before receiving it."),
    "back_shipment": ("চালানে ফিরুন", "Back to shipment"),
    "summary": ("হিসাবের সারাংশ", "Costing summary"),
    "product_count": ("মোট পণ্য", "Total products"),
    "packets": ("মোট প্যাকেট", "Total packets"),
    "net_kg": ("পণ্যের নিট ওজন", "Product net weight"),
    "packaging_kg": ("কার্টন ও প্যাকেজিং ওজন", "Carton & packaging weight"),
    "gross_kg": ("পণ্যসহ মোট ওজন", "Total gross weight"),
    "purchase": ("মোট ক্রয়মূল্য", "Total purchase cost"),
    "shipping": ("মোট শিপিং খরচ", "Total shipping cost"),
    "landed": ("সর্বমোট কস্ট", "Grand total cost"),
    "average": ("প্যাকেটপ্রতি গড় কস্ট", "Average cost per packet"),
    "shipment": ("শিপমেন্টের তথ্য", "Shipment inputs"),
    "cartons": ("কার্টনের সংখ্যা", "Number of cartons"),
    "rate": ("শিপিং রেট (৳/কেজি)", "Shipping rate (Tk/kg)"),
    "currency": ("৳", "Tk"),
    "packet_unit": ("প্যাকেট", "pkts"),
    "gram_unit": ("গ্রাম", "g"),
    "breakdown": ("শিপিং খরচের হিসাব", "Shipping cost breakdown"),
    "net_shipping": ("পণ্যের ওজনের শিপিং", "Product weight shipping"),
    "packaging_shipping": ("প্যাকেজিংয়ের শিপিং", "Packaging shipping"),
    "share": ("প্যাকেটপ্রতি প্যাকেজিং শিপিং", "Packaging shipping per packet"),
    "profits": ("সম্ভাব্য লাভ", "Projected profit"),
    "profit_cost": ("মোট খরচ", "Total cost"),
    "profit_comparison": ("বিক্রয় ও খরচের তুলনা", "Sales and cost comparison"),
    "sales": ("মোট বিক্রয়মূল্য", "Total sales revenue"),
    "profit": ("মোট লাভ", "Total profit"),
    "margin": ("লাভের মার্জিন", "Profit margin"),
    "profit_hint": ("সারাংশে মোট লাভ দেখতে সব পণ্যের বিক্রয়দর দিন।",
                    "Enter a selling price for each product to see overall profit."),
    "products": ("পণ্যভিত্তিক কস্টিং", "Product costing breakdown"),
    "name": ("পণ্যের নাম", "Product name"),
    "quantity": ("পরিমাণ (প্যাকেট)", "Quantity (packets)"),
    "weight": ("নিট ওজন (গ্রাম/প্যাকেট)", "Net weight (g/packet)"),
    "buy": ("ক্রয়দর / প্যাকেট", "Buying price / packet"),
    "product_ship": ("পণ্যের শিপিং / প্যাকেট", "Product shipping / packet"),
    "pack_ship": ("প্যাকেজিং শিপিং / প্যাকেট", "Packaging shipping / packet"),
    "unit_cost": ("চূড়ান্ত কস্ট / প্যাকেট", "Landed cost / packet"),
    "total_cost": ("পণ্যের মোট কস্ট", "Total product cost"),
    "sell": ("বিক্রয়দর / প্যাকেট", "Selling price / packet"),
    "unit_profit": ("লাভ / প্যাকেট", "Profit / packet"),
    "total_profit": ("মোট লাভ", "Total profit"),
    "add": ("পণ্য যোগ করুন", "Add product"),
    "save": ("খসড়া সংরক্ষণ", "Save draft"),
    "edit": ("এডিট করুন", "Edit"),
    "delete": ("ডিলিট করুন", "Delete"),
    "delete_prompt": ("কস্টিং শিট থেকে এই পণ্যটি ডিলিট করবেন?",
                      "Delete this product from the costing sheet?"),
    "excel": ("Excel ডাউনলোড", "Download Excel"),
    "pdf": ("PDF ডাউনলোড", "Download PDF"),
    "print": ("প্রিন্ট রিপোর্ট", "Print report"),
    "reset": ("ডিফল্ট ডেটা ফেরান", "Reset to defaults"),
    "reset_prompt": ("চারটি প্রাথমিক পণ্য ও শিপিং তথ্য ফেরত আনবেন?",
                     "Restore the four default products and shipment values?"),
    "retry": ("আবার সংরক্ষণ করুন", "Retry save"),
    "refresh": ("রিফ্রেশ করুন", "Reload page"),
    "saved": ("সংরক্ষিত", "Saved"),
    "saving": ("হিসাব হচ্ছে ও সংরক্ষণ চলছে…", "Calculating and saving…"),
    "invalid": ("সঠিক মান দিলে হিসাব সংরক্ষিত হবে।", "Correct the inputs to save your changes."),
    "negative": ("পণ্যসহ মোট ওজন পণ্যের নিট ওজনের চেয়ে কম। মোট ওজন বা পণ্যের তথ্য ঠিক করুন।",
                 "Gross weight is below the product net weight. Correct the gross weight or product inputs."),
    "empty": ("শিপমেন্টের হিসাব করতে অন্তত একটি পণ্য যোগ করুন।",
              "Add at least one product to calculate shipment costs."),
    "conflict": ("অন্য ট্যাবে বা অ্যাডমিনের কাছে হিসাব বদলেছে। নতুন হিসাব দেখতে পেজ রিফ্রেশ করুন।",
                 "Another tab or admin changed the sheet. Reload to see the latest saved values."),
    "failed": ("সংরক্ষণ করা যায়নি। সংযোগ পরীক্ষা করে আবার চেষ্টা করুন।",
               "Changes could not be saved. Check your connection and try again."),
    "no_pdf": ("PDF তৈরি করা যায়নি। প্রিন্ট রিপোর্ট থেকে Save as PDF বেছে নিন।",
               "PDF could not be generated. Open the print report and choose Save as PDF."),
    "name_error": ("পণ্যের নাম দিন (সর্বোচ্চ ১২০ অক্ষর)।", "Enter a product name (up to 120 characters)."),
    "number_error": ("ঘরটিতে সঠিক ধনাত্মক বা শূন্য মান দিন।", "Enter a valid non-negative value for this field."),
    "quantity_error": ("প্যাকেটের পরিমাণ ১ থেকে ৯৯৯৯৯৯-এর মধ্যে পূর্ণসংখ্যা দিন।",
                       "Enter a whole packet quantity between 1 and 999,999."),
    "precision_hint": ("ওজন ও টাকার ঘরে সর্বোচ্চ ৪ দশমিক ঘর লিখতে পারবেন।",
                       "Weight and money fields support up to 4 decimal places."),
    "autosave": ("সঠিক মান দিলে পরিবর্তন নিজে থেকেই সংরক্ষিত হয়।",
                 "Valid changes save automatically."),
    "readonly": ("আপনার অনুমতিতে হিসাব দেখা ও রিপোর্ট নেওয়া যাবে।",
                 "Your role can view the calculation and export reports."),
    "equal_share": ("প্যাকেজিংয়ের শিপিং খরচ সব প্যাকেটে সমানভাবে ভাগ হয়।",
                    "Packaging shipping is shared equally across all packets."),
    "kg": ("কেজি", "kg"),
}
SUMMARY_METRICS = (
    ("product_count", "count"), ("packets", "count"), ("net_kg", "weight"),
    ("packaging_kg", "weight"), ("gross_kg", "weight"), ("purchase", "money"),
    ("shipping", "money"), ("landed", "money"), ("average", "money"),
)
SHIPPING_METRICS = (("net_shipping", "money"), ("packaging_shipping", "money"), ("share", "money"))
PROFIT_METRICS = (("sales", "money"), ("profit", "money"), ("margin", "percent"))
PRODUCT_FIELDS = (
    ("name", "name"), ("quantity", "count"), ("weight", "number"),
    ("buy", "money"), ("product_ship", "money"), ("pack_ship", "money"), ("unit_cost", "money"),
    ("total_cost", "money"), ("sell", "money"), ("unit_profit", "money"), ("total_profit", "money"),
    ("margin", "percent"),
)


def labels_for(language):
    return {key: values[language == "en"] for key, values in LABELS.items()}


def default_data():
    return {
        "cartons": 3, "gross_kg": "11.5", "rate": "1200",
        "products": [
            {"name": name, "quantity": count, "weight": weight, "buy": "86", "sell": None}
            for name, count, weight in [
                ("মিক্স ফ্রুটস", 60, "50"),
                ("মিক্স ফ্রুটস ও ভেজিটেবলস", 30, "60"),
                ("ঢেঁড়স চিপস", 30, "30"),
                ("স্ট্রবেরি", 40, "25"),
            ]
        ],
    }


def empty_shipment():
    return {"cartons": 0, "gross_kg": "0", "rate": "0", "products": []}


class InvalidInputs(ValueError):
    def __init__(self, field, label="number_error"):
        self.field = field
        self.label = label


def parse_number(value, field, *, whole=False, optional=False, minimum=0):
    if optional and value in (None, ""):
        return None
    label = "quantity_error" if field.endswith(".quantity") else "number_error"
    if type(value) not in (int, str):
        raise InvalidInputs(field, label)
    value = str(value).strip().translate(BN_DIGITS)
    if optional and not value:
        return None
    pattern = r"[0-9]{1,6}" if whole else r"(?:[0-9]{1,9}(?:\.[0-9]{0,4})?|\.[0-9]{1,4})"
    if not re.fullmatch(pattern, value) or Decimal(value) < minimum:
        raise InvalidInputs(field, label)
    if whole:
        return int(value)
    normalized = format(Decimal(value), "f")
    return normalized.rstrip("0").rstrip(".") if "." in normalized else normalized


def parse_name(value, field, *, optional=False):
    if not isinstance(value, str) or len(value) > 120 or re.search(r"[\x00-\x1f\x7f]", value):
        raise InvalidInputs(field, "name_error")
    name = value.strip()
    if not name and not optional:
        raise InvalidInputs(field, "name_error")
    return name


def product_name(item, prefix):
    if "name" in item:
        return parse_name(item["name"], prefix + "name")

    # Older saved sheets and tabs can still use the two original fields.
    bangla = parse_name(item.get("name_bn", ""), prefix + "name_bn", optional=True)
    english = parse_name(item.get("name_en", ""), prefix + "name_en", optional=True)
    return parse_name(bangla or english, prefix + "name_bn")


def validate(data):
    if not isinstance(data, dict):
        raise InvalidInputs("")
    items = data.get("products")
    if not isinstance(items, list) or len(items) > MAX_PRODUCTS:
        raise InvalidInputs("products")
    cleaned = {
        "cartons": parse_number(data.get("cartons"), "cartons", whole=True),
        "gross_kg": parse_number(data.get("gross_kg"), "gross_kg"),
        "rate": parse_number(data.get("rate"), "rate"),
        "products": [],
    }
    for index, item in enumerate(items):
        prefix = f"products.{index}."
        if not isinstance(item, dict):
            raise InvalidInputs("products")
        row = {
            "name": product_name(item, prefix),
            "quantity": parse_number(item.get("quantity"), prefix + "quantity", whole=True, minimum=1),
            "weight": parse_number(item.get("weight"), prefix + "weight"),
            "buy": parse_number(item.get("buy"), prefix + "buy"),
            "sell": parse_number(item.get("sell"), prefix + "sell", optional=True),
        }
        product_id = item.get("product_id")
        if product_id not in (None, ""):
            if type(product_id) not in (str, int) or not re.fullmatch(r"[1-9][0-9]{0,17}", str(product_id)):
                raise InvalidInputs(prefix + "product_id", "receive_match")
            row["product_id"] = int(product_id)
        expiry = item.get("expiry")
        if expiry not in (None, ""):
            try:
                parsed = date.fromisoformat(expiry)
                if parsed.isoformat() != expiry:
                    raise ValueError
            except (TypeError, ValueError):
                raise InvalidInputs(prefix + "expiry", "expiry_error") from None
            row["expiry"] = expiry
        cleaned["products"].append(row)
    return cleaned


def calculate(data):
    """Use exact fractions so dividing shipping among packets never rounds a unit cost."""
    items = data["products"]
    gross, rate = Fraction(data["gross_kg"]), Fraction(data["rate"])
    packets = sum(row["quantity"] for row in items)
    net = sum(Fraction(row["weight"]) * row["quantity"] for row in items) / Fraction(1000)
    packaging = gross - net
    purchase = sum(Fraction(row["buy"]) * row["quantity"] for row in items)
    allocated = packets > 0 and packaging >= 0
    packaging_shipping = packaging * rate if allocated else None
    share = packaging_shipping / packets if allocated else None
    shipping = gross * rate if allocated else None
    landed = purchase + shipping if allocated else None
    prices_complete = bool(items) and all(row["sell"] is not None for row in items)
    sales = sum(Fraction(row["sell"]) * row["quantity"] for row in items) if prices_complete else None
    profit = sales - landed if prices_complete and allocated else None
    rows = []
    for row in items:
        product_shipping = Fraction(row["weight"]) * rate / 1000
        unit_cost = Fraction(row["buy"]) + product_shipping + share if allocated else None
        sell = Fraction(row["sell"]) if row["sell"] is not None else None
        unit_profit = sell - unit_cost if sell is not None and allocated else None
        rows.append({
            "product_ship": product_shipping, "pack_ship": share, "unit_cost": unit_cost,
            "total_cost": unit_cost * row["quantity"] if allocated else None,
            "unit_profit": unit_profit,
            "total_profit": unit_profit * row["quantity"] if unit_profit is not None else None,
            "margin": unit_profit / sell if unit_profit is not None and sell else None,
        })
    return {
        "summary": {
            "product_count": len(items), "packets": packets, "net_kg": net, "packaging_kg": packaging,
            "gross_kg": gross, "purchase": purchase, "shipping": shipping, "landed": landed,
            "average": landed / packets if allocated else None, "net_shipping": net * rate,
            "packaging_shipping": packaging_shipping, "share": share,
            "sales": sales, "profit": profit, "margin": profit / sales if profit is not None and sales else None,
        },
        "rows": rows,
        "warning": "negative" if packaging < 0 else "empty" if not items else "",
        "prices_complete": prices_complete,
    }


def rounded_units(value, places):
    scaled = abs(Fraction(value)) * 10 ** places
    return (2 * scaled.numerator + scaled.denominator) // (2 * scaled.denominator)


def booked_costs(result):
    """Round the shipment once, then distribute the remaining cents across its lines."""
    values = [row["total_cost"] * 100 for row in result["rows"]]
    cents = [int(value) for value in values]
    remaining = rounded_units(result["summary"]["landed"], 2) - sum(cents)
    priority = sorted(range(len(values)), key=lambda i: values[i] - cents[i], reverse=True)
    for index in priority[:remaining]:
        cents[index] += 1
    return [Decimal(amount).scaleb(-2) for amount in cents]


def display(value, kind, labels):
    if value is None:
        return "—"
    if kind == "name":
        return value or "—"
    value = Fraction(value)
    if kind == "count":
        return f"{int(value):,}"
    if kind == "percent":
        value *= 100
    places = 4 if kind == "number" else 2
    factor = 10 ** places
    rounded = rounded_units(value, places)
    sign = "−" if value < 0 and rounded else ""
    whole, cents = divmod(rounded, factor)
    amount = f"{whole:,}.{cents:0{places}d}"
    if kind == "number":
        return sign + amount.rstrip("0").rstrip(".")
    if kind == "money":
        currency = labels["currency"]
        separator = " " if currency == "Tk" else ""
        return f"{sign}{currency}{separator}{amount}"
    if kind == "weight":
        return f"{sign}{amount} {labels['kg']}"
    return f"{sign}{amount}%"


def present(result, labels):
    kinds = dict(SUMMARY_METRICS + SHIPPING_METRICS + PROFIT_METRICS)
    fields = dict(PRODUCT_FIELDS)
    summary = result["summary"]
    chart_values = {key: summary[key] for key in ("landed", "sales", "profit", "margin")}
    return {
        "summary": {key: display(value, kinds[key], labels) for key, value in summary.items()},
        "profit_chart": {key: float(value) if value is not None else None for key, value in chart_values.items()},
        "rows": [{key: display(value, fields[key], labels) for key, value in row.items()} for row in result["rows"]],
        "warning": result["warning"],
        "prices_complete": result["prices_complete"],
    }
