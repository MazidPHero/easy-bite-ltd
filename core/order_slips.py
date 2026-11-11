"""Customer-facing sales order amounts, saved item groups, and private QR links."""

from collections import defaultdict
from urllib.parse import urlsplit

from django.conf import settings
from django.urls import reverse

from .models import ZERO
from .permissions import label


UI = {
    "sales": label("বিক্রয় অর্ডার", "Sales Orders"),
    "new": label("নতুন বিক্রয় অর্ডার", "New Sales Order"),
    "type": label("অর্ডারের ধরন", "Order type"),
    "normal": label("সাধারণ অর্ডার", "Normal Order"),
    "combo": label("কম্বো অর্ডার", "Combo Order"),
    "mixed": label("কম্বো ও অতিরিক্ত পণ্য", "Combo + Extra Items"),
    "slip": label("কাস্টমার অর্ডার স্লিপ", "Customer Order Slip"),
    "open_slip": label("অর্ডার স্লিপ প্রিন্ট", "Print Order Slip"),
    "print": label("প্রিন্ট / PDF", "Print / PDF"),
    "back": label("অর্ডারে ফিরুন", "Back to order"),
    "order_no": label("অর্ডার নম্বর", "Order number"),
    "customer": label("গ্রাহকের তথ্য", "Customer details"),
    "phone": label("ফোন", "Phone"),
    "address": label("ডেলিভারি ঠিকানা", "Delivery address"),
    "courier": label("কুরিয়ার", "Courier"),
    "tracking": label("ট্র্যাকিং নম্বর", "Tracking number"),
    "qr": label("অর্ডারের QR কোড", "Order QR code"),
    "items": label("পণ্য", "Items"),
    "extras": label("অতিরিক্ত পণ্য", "Extra items"),
    "combo_items": label("কম্বোর ভেতরে", "Included items"),
    "quantity": label("পরিমাণ", "Qty"),
    "rate": label("দর", "Unit price"),
    "line_total": label("মোট", "Amount"),
    "gift": label("ফ্রি গিফট", "Free gift"),
    "subtotal": label("পণ্যের সাবটোটাল", "Items subtotal"),
    "discount": label("মোট ছাড়", "Total discount"),
    "delivery": label("ডেলিভারি চার্জ", "Delivery charge"),
    "free": label("ফ্রি ডেলিভারি", "Free delivery"),
    "total": label("মোট পার্সেল মূল্য", "Total parcel amount"),
    "paid": label("জমা টাকা", "Payments recorded"),
    "payment_method": label("পেমেন্টের মাধ্যম", "Payment method"),
    "cod_method": label("ক্যাশ অন ডেলিভারি (COD)", "Cash on delivery (COD)"),
    "customer_and_delivery": label("গ্রাহক ও ডেলিভারি", "Customer and delivery"),
    "products": label("পণ্য", "Products"),
    "item_options": label("ছাড়, গিফট বা বাদ দিন", "Discount, gift or remove"),
    "order_options": label("অতিরিক্ত অপশন", "More options"),
    "choose_product": label("পণ্য বেছে নিন", "Select a product"),
    "empty_products": label("অর্ডারের জন্য কোনো পণ্য চালু নেই।", "No products are enabled for orders."),
    "empty_combos": label("বিক্রির জন্য এখন কোনো কম্বো নেই। কম্বো চালু আছে কি না ও অফারের মেয়াদ দেখুন।", "No combos are available. Check the active status and offer dates."),
    "add_extra": label("অতিরিক্ত পণ্য যোগ করুন", "Add extra product"),
    "combo_price": label("প্রতি কম্বোর বিক্রয়দর", "Selling price per combo"),
    "combo_subtotal": label("কম্বোর মোট মূল্য", "Combo subtotal"),
    "delivery_applies": label("ডেলিভারি চার্জ প্রযোজ্য", "Delivery charge applies"),
    "free_applied": label("অতিরিক্ত পণ্যসহ পুরো অর্ডারে ফ্রি ডেলিভারি।", "Free delivery applies to the whole order, including extra items."),
    "combo_unavailable_items": label("কম্বোর কোনো পণ্য বা গিফট এখন বিক্রির জন্য প্রস্তুত নেই। পণ্য ও কম্বো সেটিংস দেখুন।", "A combo item or gift is unavailable. Check Products & Combos."),
    "estimate": label("অর্ডারের হিসাব", "Order summary"),
    "extras_subtotal": label("আলাদা পণ্যের মোট মূল্য", "Individual products subtotal"),
    "manage_catalogue": label("পণ্য ও কম্বো দেখুন", "Open Products & Combos"),
    "save_order": label("অর্ডার সেভ করুন", "Save order"),
    "return_credit": label("ফেরতের সমন্বয়", "Return adjustment"),
    "cod": label("COD-এ আদায় করতে হবে", "COD to collect"),
    "due": label("বাকি টাকা", "Balance due"),
    "refund": label("ফেরত দিতে হবে", "Refund due"),
    "cod_delivered": label("COD ডেলিভারি সম্পন্ন", "COD delivery completed"),
    "draft": label("খসড়া · যাচাইয়ের জন্য", "Draft · for review"),
    "staff_qr": label("স্টাফের জন্য স্ক্যান", "Scan for staff access"),
}


def payment_method_label(order):
    if order.cod:
        return UI["cod_method"]
    return order.get_payment_method_display()


def order_type(lines):
    bundled = [bool(line.order_combo_id or line.combo_name) for line in lines]
    return UI["mixed" if any(bundled) and not all(bundled) else "combo" if any(bundled) else "normal"]


def slip_details(order):
    lines = list(order.items.all())
    entries = {entry.pk: entry for entry in order.combos.all()}
    linked = {line.order_combo_id for line in lines if line.order_combo_id}
    legacy = defaultdict(list)
    for entry in entries.values():
        if entry.pk not in linked:
            legacy[entry.combo.name].append(entry)

    groups, singles = {}, []
    for line in lines:
        if line.order_combo_id or line.combo_name:
            key = ("entry", line.order_combo_id) if line.order_combo_id else ("legacy", line.combo_name)
            groups.setdefault(key, []).append(line)
        else:
            singles.append(line)

    combos = []
    for (kind, key), members in groups.items():
        if kind == "entry":
            quantity = entries[key].quantity
        else:
            candidates = legacy[key]
            quantity = sum(entry.quantity for entry in candidates) if len({entry.combo_id for entry in candidates}) == 1 else None
        net = sum((line.net for line in members), ZERO)
        base = net + sum((line.discount for line in members if not line.gift), ZERO)
        combos.append({"name": members[0].combo_name, "lines": members, "quantity": quantity,
                       "unit_price": base / quantity if quantity else None, "total": net})

    discount = sum((line.discount for line in lines if not line.gift), ZERO)
    due = order.outstanding
    cod_delivered = order.cod and order.delivered_on is not None
    if due < 0:
        collection = {"label": UI["refund"], "amount": -due}
    elif cod_delivered:
        collection = {"label": UI["cod_delivered"], "amount": None}
    else:
        collection = {"label": UI["cod"] if order.cod and order.state in {"draft", "confirmed", "shipped"} else UI["due"],
                      "amount": due}
    return {
        "ui": UI, "order_kind": order_type(lines), "combos": combos, "singles": singles,
        "discount": discount, "subtotal": order.goods_total + discount, "collection": collection,
        "payment_method": payment_method_label(order),
    }


def qr_destination(request, order, private_origin):
    path = reverse("order_detail", args=[order.pk])
    if private_origin in settings.CSRF_TRUSTED_ORIGINS:
        origin = urlsplit(private_origin)
        if origin.scheme == "https" and origin.hostname and not (origin.username or origin.password or origin.query or origin.fragment) and origin.path in {"", "/"}:
            return private_origin.rstrip("/") + path
    return request.build_absolute_uri(path)
