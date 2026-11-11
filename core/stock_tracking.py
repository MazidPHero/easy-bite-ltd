"""Shared catalogue balances and links from stock records to their source."""

from django.db.models import F, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce, Greatest, Least
from django.urls import reverse

from .models import CostingSheet, StockLot, StockMovement, ZERO
from .permissions import allows, label


UI = {
    "product": label("পণ্য", "Product"),
    "pack": label("প্যাক সাইজ", "Pack size"),
    "unit": label("একক", "Unit"),
    "pieces": label("পিস", "pcs"),
    "on_hand": label("গুদামে আছে", "On hand"),
    "reserved": label("রিজার্ভ", "Reserved"),
    "available": label("বিক্রির জন্য আছে", "Available"),
    "transit": label("কুরিয়ারের পথে", "In transit"),
    "cost": label("গড় ইউনিট কস্ট", "Average unit cost"),
    "value": label("স্টকের মূল্য", "Inventory value"),
    "search": label("পণ্যের নাম বা SKU", "Product name or SKU"),
    "filter": label("খুঁজুন", "Search"),
    "none": label("এই তালিকায় কোনো পণ্য নেই।", "No products in this list."),
    "opening": label("শুরুর স্টক", "Opening stock"),
    "purchase": label("ক্রয়", "Purchase"),
    "production": label("উৎপাদন / রিপ্যাক", "Production / repacking"),
    "order": label("অর্ডার", "Order"),
    "deliver": label("ডেলিভারি", "Delivery"),
    "return": label("রিটার্ন", "Return"),
    "damage": label("ড্যামেজ", "Damage"),
    "movement": label("স্টক চলাচল", "Stock movements"),
    "warehouse": label("গুদাম", "Warehouse"),
    "batches": label("ব্যাচ ও চালান", "Batches & shipments"),
    "batch": label("ব্যাচ", "Batch"),
    "date": label("তারিখ", "Date"),
    "source": label("চালান / উৎস", "Shipment / source"),
    "received": label("ব্যাচে এসেছিল", "Received"),
    "remaining": label("ব্যাচে বাকি", "Remaining"),
    "expiry": label("মেয়াদ শেষ", "Expiry"),
    "location": label("অবস্থান", "Location"),
    "quantity": label("পরিমাণ", "Quantity"),
    "no_batches": label("এই পণ্যের কোনো ব্যাচ নেই।", "This product has no batches."),
    "no_movements": label("এই পণ্যের কোনো স্টক চলাচল নেই।", "This product has no stock movements."),
    "back": label("স্টক তালিকা", "Stock list"),
    "previous": label("আগের পৃষ্ঠা", "Previous"),
    "next": label("পরের পৃষ্ঠা", "Next"),
}


def with_stock(products, day, *, transit=False):
    usable = (StockLot.objects.filter(product_id=OuterRef("pk"), remaining__gt=0)
              .filter(Q(expiry__isnull=True) | Q(expiry__gte=day)).order_by()
              .values("product_id").annotate(total=Sum("remaining")).values("total"))
    zero = Value(ZERO)
    products = products.select_related("inventory").annotate(
        available_to_sell=Greatest(
            zero, Least(Coalesce(F("inventory__quantity"), zero), Coalesce(Subquery(usable), zero))
            - Coalesce(F("inventory__reserved"), zero),
        ),
    )
    if transit:
        in_transit = (StockMovement.objects.filter(product_id=OuterRef("pk"), location="transit")
                      .order_by().values("product_id").annotate(total=Sum("quantity")).values("total"))
        products = products.annotate(in_transit=Coalesce(Subquery(in_transit), zero))
    return products


def source_records(user, records):
    sources = {record.source for record in records}
    purchase_ids = [int(key) for source in sources for kind, _, key in [source.partition(":")]
                    if kind == "purchase" and key.isdecimal()]
    shipments = {
        shipment.purchase_id: shipment
        for shipment in CostingSheet.objects.filter(purchase_id__in=purchase_ids)
    } if allows(user, "costing") else {}
    can_buy = allows(user, "purchases")
    can_order = allows(user, "orders")
    references = {}
    for source in sources:
        kind, _, key = source.partition(":")
        caption = UI.get(kind, UI["movement"])
        url = ""
        if key.isdecimal():
            if kind == "purchase" and int(key) in shipments:
                shipment = shipments[int(key)]
                caption, url = shipment.number, reverse("costing_detail", args=[shipment.pk])
            elif kind == "purchase" and can_buy:
                caption, url = f"PUR-{key}", reverse("document_detail", args=["purchase", key])
            elif kind == "production":
                url = reverse("document_detail", args=["production", key])
            elif kind in {"order", "deliver"} and can_order:
                url = reverse("order_detail", args=[key])
        references[source] = {"caption": caption, "url": url}
    return references
