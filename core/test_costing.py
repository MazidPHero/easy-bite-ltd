
import io
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook
from PIL import Image

from . import costing as c
from .models import Account, Company, CostingSheet, Inventory, Journal, Product, Profile, Purchase, StockLot, StockMovement


class CalculationTests(SimpleTestCase):
    def test_default_shipment_and_unit_breakdown(self):
        result = c.calculate(c.validate(c.default_data()))
        expected = {
            "product_count": 4, "packets": 160, "net_kg": Fraction("6.7"),
            "packaging_kg": Fraction("4.8"), "gross_kg": Fraction("11.5"),
            "purchase": 13760, "net_shipping": 8040, "packaging_shipping": 5760,
            "shipping": 13800, "share": 36, "landed": 27560, "average": Fraction("172.25"),
            "sales": None, "profit": None, "margin": None,
        }
        self.assertEqual(result["summary"], expected)
        self.assertEqual(
            [(row["product_ship"], row["pack_ship"], row["unit_cost"], row["total_cost"])
             for row in result["rows"]],
            [(60, 36, 182, 10920), (72, 36, 194, 5820), (36, 36, 158, 4740), (30, 36, 152, 6080)],
        )

    def test_fractional_shipping_and_revenue_weighted_margin(self):
        data = c.default_data()
        data.update(gross_kg="0.004", rate="1000")
        data["products"] = [
            {**data["products"][0], "quantity": 1, "weight": "1", "buy": "1", "sell": "4"},
            {**data["products"][1], "quantity": 2, "weight": "1", "buy": "2", "sell": "6"},
        ]
        result = c.calculate(c.validate(data))
        summary = result["summary"]
        self.assertEqual(summary["share"], Fraction(1, 3))
        self.assertEqual(summary["landed"], 9)
        self.assertEqual(sum(row["total_cost"] for row in result["rows"]), 9)
        self.assertEqual(summary["sales"], 16)
        self.assertEqual(summary["profit"], 7)
        self.assertEqual(summary["margin"], Fraction(7, 16))
        self.assertEqual(result["rows"][1]["total_profit"], Fraction(16, 3))
        self.assertEqual(c.present(result, c.labels_for("en"))["summary"]["margin"], "43.75%")

    def test_blank_prices_zero_revenue_and_negative_packaging(self):
        data = c.default_data()
        data["products"][0]["sell"] = "230.25"
        result = c.calculate(c.validate(data))
        self.assertEqual(result["rows"][0]["unit_profit"], Fraction("48.25"))
        self.assertEqual(result["rows"][0]["total_profit"], 2895)
        self.assertIsNone(result["summary"]["profit"])
        for row in data["products"]:
            row["sell"] = "0"
        result = c.calculate(c.validate(data))
        self.assertEqual(result["summary"]["profit"], -27560)
        self.assertIsNone(result["summary"]["margin"])
        data["gross_kg"] = "6.6999"
        result = c.calculate(c.validate(data))
        self.assertEqual(result["warning"], "negative")
        self.assertEqual(result["summary"]["packaging_kg"], Fraction("-0.0001"))
        self.assertIsNone(result["summary"]["landed"])
        self.assertIsNone(result["rows"][0]["total_profit"])

    def test_validation_and_empty_sheet(self):
        data = c.default_data()
        data["products"][0]["sell"] = "২৩০.২৫"
        self.assertEqual(c.validate(data)["products"][0]["sell"], "230.25")
        for value in ("-1", "NaN", "1e2", "1.12345"):
            data["products"][0]["buy"] = value
            with self.assertRaises(c.InvalidInputs):
                c.validate(data)
        data["products"] = []
        result = c.calculate(c.validate(data))
        self.assertEqual(result["warning"], "empty")
        self.assertEqual(result["summary"]["packets"], 0)
        self.assertIsNone(result["summary"]["average"])

    def test_booking_rounds_the_shipment_total_once(self):
        data = c.default_data()
        data.update(gross_kg="0", rate="0")
        data["products"] = [
            {**data["products"][0], "quantity": 1, "weight": "0", "buy": "1.004"},
            {**data["products"][1], "quantity": 1, "weight": "0", "buy": "1.004"},
        ]
        result = c.calculate(c.validate(data))
        self.assertEqual(c.booked_costs(result), [Decimal("1.01"), Decimal("1.00")])


class CostingViewsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.owner = users.create_user("costing-owner", is_superuser=True)
        cls.viewer = users.create_user("costing-viewer")
        Company.objects.get_or_create(pk=1)

    def save(self, data, revision, pk=1, **extra):
        return self.client.post(reverse("costing_shipment_save", args=[pk]), {"revision": revision, "data": data, **extra},
                                content_type="application/json")

    def test_saved_edit_is_shared_and_cannot_overwrite_newer_revision(self):
        self.client.force_login(self.owner)
        CostingSheet.objects.create(pk=1, data=c.default_data(), legacy=True)
        self.assertContains(self.client.get(reverse("costing")), "৳27,560.00")
        original_products = Product.objects.count()
        data = c.default_data()
        data["products"][0]["sell"] = "230.25"
        saved = self.save(data, 0)
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["result"]["rows"][0]["total_profit"], "৳2,895.00")
        self.assertEqual(self.save(c.default_data(), 0).status_code, 409)
        data["gross_kg"] = "6"
        invalid = self.save(data, saved.json()["revision"])
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(invalid.json()["result"]["warning"], "negative")
        self.assertEqual(CostingSheet.objects.get().data["gross_kg"], "11.5")

        self.client.force_login(self.viewer)
        self.client.cookies["esay_language"] = "en"
        page = self.client.get(reverse("costing_detail", args=[1]))
        self.assertContains(page, "Product Costing &amp; Shipping")
        self.assertContains(page, '"sell": "230.25"')
        self.assertEqual(self.save(c.default_data(), saved.json()["revision"]).status_code, 403)
        self.assertEqual(Product.objects.count(), original_products)

    def test_legacy_and_single_name_sheets_keep_the_entered_script(self):
        data = c.default_data()
        bangla = data["products"][0].pop("name")
        data["products"][0].update(name_bn=bangla, name_en="Mix Fruits")
        data["products"][1].pop("name")
        data["products"][1].update(name_bn="", name_en="Mixed Vegetables")
        CostingSheet.objects.create(pk=1, data=data, revision=3)
        self.client.force_login(self.owner)

        for language in ("en", "bn"):
            self.client.cookies["esay_language"] = language
            page = self.client.get(reverse("costing_detail", args=[1]))
            self.assertContains(page, 'data-field="name"', count=1)
            self.assertNotContains(page, 'data-field="name_en"')
            products = page.context["state"]["data"]["products"]
            self.assertEqual([row["name"] for row in products[:2]], [bangla, "Mixed Vegetables"])

        data["products"][0] = {"name": "Mix Fruits মিক্স", "quantity": 60, "weight": "50", "buy": "86"}
        response = self.save(data, 3)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(CostingSheet.objects.get().data["products"][0]["name"], "Mix Fruits মিক্স")

    def test_exports_require_login_and_export_numeric_cells(self):
        excel = reverse("costing_report", args=["excel"])
        self.assertRedirects(self.client.get(excel), f"/login/?next={excel}", fetch_redirect_response=False)
        self.client.force_login(self.owner)
        CostingSheet.objects.create(pk=1, data=c.default_data(), legacy=True)
        self.client.cookies["esay_language"] = "en"
        data = c.default_data()
        data["products"][0]["name"] = "=1+1"
        self.assertEqual(self.save(data, 0).status_code, 200)
        response = self.client.get(excel)
        self.assertEqual(response.status_code, 200)
        book = load_workbook(io.BytesIO(b"".join(response.streaming_content)))
        self.assertEqual(book["Summary"]["B9"].value, 27560)
        self.assertEqual(book["Summary"]["B10"].value, 172.25)
        self.assertEqual(book["Products"]["H2"].value, 10920)
        self.assertEqual(book["Products"]["A2"].value, "=1+1")
        self.assertEqual(book["Products"]["A2"].data_type, "s")
        report = self.client.get(reverse("costing_report", args=["print"]))
        self.assertIn('"Tk "', book["Summary"]["B9"].number_format)
        self.assertContains(report, "Tk 27,560.00")
        self.assertContains(report, "Tk 10,920.00")
        self.assertContains(report, "Print report")
        self.assertEqual(book["Shipment"]["B2"].value, "SH-0001")

    def test_two_shipments_post_separate_batches_with_their_own_landed_cost(self):
        Account.objects.create(code="1200", name="Inventory", kind="asset")
        Account.objects.create(code="2000", name="Supplier balances", kind="liability")
        self.client.force_login(self.owner)
        self.client.cookies["esay_language"] = "en"
        self.assertContains(self.client.get(reverse("costing")), "New shipment")
        today = timezone.localdate()
        first_day = today - timedelta(days=18)
        data = c.default_data()
        for index, row in enumerate(data["products"], start=1):
            row["product_id"] = Product.objects.create(sku=f"SKU{index}", name=row["name"]).pk
        expiry = today + timedelta(days=30)
        data["products"][0]["expiry"] = expiry.isoformat()

        def new_shipment():
            response = self.client.post(reverse("costing_new"))
            self.assertEqual(response.status_code, 302)
            shipment = CostingSheet.objects.latest("pk")
            self.assertEqual(shipment.data["products"], [])
            self.assertEqual(response.url, reverse("costing_detail", args=[shipment.pk]))
            return shipment

        first = new_shipment()
        second = new_shipment()
        first_details = {"shipment_date": first_day.isoformat(), "supplier": "Supplier One", "reference": "INV-A"}
        second_details = {"shipment_date": today.isoformat(), "supplier": "Supplier Two", "reference": "INV-B"}
        later = {"cartons": 1, "gross_kg": "2.6", "rate": "1000",
                 "products": [{**data["products"][0], "quantity": 40, "buy": "130"}]}
        self.assertEqual(self.save(data, 0, first.pk, details=first_details).status_code, 200)
        self.assertEqual(self.save(later, 0, second.pk, details=second_details).status_code, 200)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.shipment_date, first_day)
        self.assertEqual(second.shipment_date, today)
        self.assertEqual(first.data["products"][0]["quantity"], 60)
        self.assertEqual(second.data["products"][0]["quantity"], 40)
        history = self.client.get(reverse("costing"))
        self.assertContains(history, first.number)
        self.assertContains(history, second.number)
        self.assertContains(history, "Tk 27,560.00")
        self.assertContains(history, "Tk 7,800.00")
        self.assertContains(history, "Awaiting Stock Receipt", count=2)
        self.assertEqual(Purchase.objects.count(), 0)
        self.assertEqual(Inventory.objects.count(), 0)

        first_receipt = reverse("costing_receive", args=[first.pk])
        self.assertContains(self.client.get(first_receipt), "Record stock and purchase")
        self.assertContains(self.client.post(first_receipt, {"revision": first.revision}), "Tick the confirmation box")
        self.assertContains(
            self.client.post(first_receipt, {"revision": "0", "confirmed": "yes"}), "shipment changed",
        )
        self.assertEqual(Purchase.objects.count(), 0)
        for shipment in (first, second):
            url = reverse("costing_receive", args=[shipment.pk])
            detail = reverse("costing_detail", args=[shipment.pk])
            confirmation = {"revision": shipment.revision, "confirmed": "yes"}
            self.assertRedirects(self.client.post(url, confirmation), detail)
            self.assertRedirects(self.client.post(url, confirmation), detail)
            self.assertContains(self.client.get(detail), "View purchase record")
            self.assertEqual(self.save(shipment.data, shipment.revision + 1, shipment.pk).status_code, 409)
            shipment.refresh_from_db()

        self.assertEqual(Purchase.objects.count(), 2)
        self.assertContains(self.client.get(reverse("costing")), "Stock Received", count=2)
        self.assertEqual(Journal.objects.filter(source="purchase").count(), 2)
        self.assertEqual(first.purchase.total, Decimal("27560"))
        self.assertEqual(second.purchase.total, Decimal("7800"))
        self.assertEqual(first.purchase.shipping, Decimal("13800"))
        self.assertEqual(
            list(first.purchase.items.order_by("id").values_list("allocated_cost", flat=True)),
            [Decimal("10920"), Decimal("5820"), Decimal("4740"), Decimal("6080")],
        )
        product_id = data["products"][0]["product_id"]
        inventory = Inventory.objects.get(product_id=product_id)
        self.assertEqual(inventory.quantity, 100)
        self.assertEqual(inventory.average_cost, Decimal("187.20"))
        self.assertEqual(list(StockLot.objects.filter(product_id=product_id).order_by("received")
                              .values_list("received", "quantity")), [(first_day, 60), (today, 40)])
        self.assertEqual(StockLot.objects.get(product_id=product_id, received=first_day).expiry, expiry)
        stock = self.client.get(reverse("stock_product", args=[product_id]))
        self.assertContains(stock, first.number)
        self.assertContains(stock, second.number)
        self.assertEqual(stock.context["products"][0].available_to_sell, 100)
        self.assertContains(
            self.client.get(reverse("costing_shipment_report", args=[second.pk, "print"])), "INV-B",
        )
        excel = self.client.get(reverse("costing_shipment_report", args=[second.pk, "excel"]))
        book = load_workbook(io.BytesIO(b"".join(excel.streaming_content)))
        self.assertEqual(book["Products"]["M2"].value, "SKU1")
        self.assertEqual(book["Products"]["O2"].value, expiry.isoformat())

    def test_create_catalogue_product_from_shipment_with_photo_and_generated_sku(self):
        sheet = CostingSheet.objects.create(data=c.empty_shipment())
        self.client.force_login(self.owner)
        url = reverse("costing_product_new", args=[sheet.pk])
        png = io.BytesIO()
        Image.new("RGB", (2, 2), color="green").save(png, format="PNG")
        with TemporaryDirectory() as folder, override_settings(MEDIA_ROOT=folder):
            response = self.client.post(url, {"name": "New Mix", "pack_size": "50 g",
                                             "selling_price": "340", "photo": SimpleUploadedFile("mix.png", png.getvalue())})
            self.assertEqual(response.status_code, 201, response.content)
            product = response.json()["product"]
            self.assertEqual(product["weight"], "50")
            self.assertEqual(product["sku"], "EB-0001")
            self.assertIn("/media/products/mix", product["photo"])
            self.assertEqual(Inventory.objects.get(product_id=product["id"]).quantity, 0)
            self.assertContains(self.client.get(reverse("stock")), product["photo"])
            second = self.client.post(url, {"name": "New Mix", "pack_size": "100 g"})
            self.assertEqual(second.json()["product"]["sku"], "EB-0002")
            self.assertEqual(self.client.post(url, {"name": "Other", "pack_size": "25 g", "sku": "eb-0001"}).status_code, 400)
        manager = get_user_model().objects.create_user("shipment-no-catalogue")
        Profile.objects.create(user=manager, role=Profile.ADMIN, permissions={"products": 0})
        self.client.force_login(manager)
        self.assertEqual(self.client.post(url, {"name": "Other", "pack_size": "50 g"}).status_code, 403)

    def test_stock_keeps_same_named_skus_separate_and_excludes_expired_packs(self):
        today = timezone.localdate()
        first = Product.objects.create(name="Same name", sku="SAME-50", pack_size="50 g")
        second = Product.objects.create(name="Same name", sku="SAME-100", pack_size="100 g")
        Inventory.objects.create(product=first, quantity=15, reserved=3)
        StockLot.objects.create(product=first, batch="OLD", source="opening:old", quantity=5, remaining=5,
                                received=today - timedelta(days=3), expiry=today - timedelta(days=1))
        StockLot.objects.create(product=first, batch="FRESH", source="opening:fresh", quantity=10,
                                remaining=10, received=today)
        StockMovement.objects.create(product=first, date=today, location="transit", source="order:1",
                                     quantity=2, value=10, actor=self.owner)
        self.client.force_login(self.owner)
        products = {product.sku: product for product in self.client.get(reverse("stock")).context["products"]}
        self.assertEqual((products[first.sku].available_to_sell, products[first.sku].in_transit), (7, 2))
        self.assertEqual((products[second.sku].available_to_sell, products[second.sku].in_transit), (0, 0))

    def test_receipt_requires_product_mapping_and_purchase_write_permission(self):
        self.client.force_login(self.owner)
        self.client.cookies["esay_language"] = "en"
        sheet = CostingSheet.objects.create(data=c.default_data(), supplier="Test",
                                           shipment_date=timezone.localdate())
        url = reverse("costing_receive", args=[sheet.pk])
        self.assertContains(self.client.post(url, {"revision": "0", "confirmed": "yes"}), "Choose a stock product")
        self.assertFalse(Purchase.objects.exists())
        manager = get_user_model().objects.create_user("costing-only")
        Profile.objects.create(user=manager, role=Profile.ADMIN, permissions={"purchases": 0})
        self.client.force_login(manager)
        self.assertNotContains(self.client.get(reverse("costing_detail", args=[sheet.pk])), f'href="{url}"')
        self.assertEqual(self.client.post(url, {"revision": "0", "confirmed": "yes"}).status_code, 403)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.post(reverse("costing_new")).status_code, 403)
