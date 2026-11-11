from decimal import Decimal
from datetime import timedelta
from unittest.mock import patch
import uuid

import qrcode
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from . import services
from .forms import OrderItemForm
from .models import Combo, ComboItem, JournalLine, Order, OrderLine, Profile
from .tests import Fixture


class OrderSlipTests(Fixture, TestCase):
    def setUp(self):
        self.prepare()
        self.client.force_login(self.user)
        self.client.cookies["esay_language"] = "en"

    def test_packaged_sales_reject_fractional_pieces(self):
        product = self.product(price="340")
        values = {"product": product.pk, "quantity": "1.002", "price": "340", "discount": "0"}
        self.assertIn("quantity", OrderItemForm(values).errors)
        with self.assertRaises(ValidationError):
            self.order(product, qty="1.002")
        self.assertFalse(Order.objects.exists())
        self.assertTrue(OrderItemForm({**values, "quantity": "3"}).is_valid())
        product.unit = "kg"
        product.save(update_fields=["unit"])
        self.assertTrue(OrderItemForm(values).is_valid())

    def test_normal_slip_uses_saved_line_and_excludes_internal_costs(self):
        product = self.product(name="Retail item", price="340")
        order = self.order(product, delivery_charge=60, courier_cost=120, parcel_cost=37, cod_fee=19)
        services.order_payment(self.user, order.pk, "receipt", 100, self.cash, self.day, uuid.uuid4())
        product.name = "Renamed item"
        product.save(update_fields=["name"])
        slip = self.client.get(reverse("order_slip", args=[order.pk]))
        for text in ("Normal Order", "Retail item", order.number, order.customer, order.phone, order.address,
                     "Total parcel amount", "COD to collect", "৳ 400.00", "৳ 300.00"):
            self.assertContains(slip, text)
        for text in ("Renamed item", "৳ 120.00", "৳ 37.00", "৳ 19.00"):
            self.assertNotContains(slip, text)
        self.assertContains(self.client.get(reverse("order_detail", args=[order.pk])), "Print Order Slip")
        self.assertContains(self.client.get(reverse("order_new")), "New Sales Order")
        self.assertContains(self.client.get(reverse("orders")), "Sales Orders")

    def test_wallet_sale_records_only_received_amount_and_is_safe_to_retry(self):
        product = self.product(name="Ready product", price="340")
        inactive = self.product(name="Inactive reference")
        inactive.active = False
        inactive.save(update_fields=["active"])
        url = reverse("order_new")
        form = self.client.get(url)
        self.assertContains(form, "Ready product")
        self.assertNotContains(form, "Inactive reference")
        data = {
            "date": str(self.day), "customer": "Wallet customer", "phone": "01234567890",
            "address": "Test address", "delivery_charge": "60", "parcel_cost": "0", "cod_fee": "0",
            "discount": "0", "items-TOTAL_FORMS": "1", "items-INITIAL_FORMS": "0",
            "items-0-product": product.pk, "items-0-quantity": "1", "items-0-price": "",
            "items-0-discount": "0", "combos-TOTAL_FORMS": "0", "combos-INITIAL_FORMS": "0",
            "received_amount": "100", "payment_reference": "TEST123",
        }
        for method, code, label in (("bkash", "1010", "bKash"), ("nagad", "1020", "Nagad")):
            data.update(token=str(uuid.uuid4()), payment_method=method)
            response = self.client.post(url, data)
            self.assertEqual(response.status_code, 302, getattr(response, "context", None))
            self.assertRedirects(self.client.post(url, data), response.url)
            order = Order.objects.get(token=data["token"])
            self.assertFalse(order.cod)
            self.assertEqual(order.total, Decimal("400"))
            self.assertEqual(order.outstanding, Decimal("300"))
            payment = order.payments.get()
            self.assertEqual((payment.account.code, payment.amount, payment.reference),
                             (code, Decimal("100"), "TEST123"))
            self.assertTrue(JournalLine.objects.filter(
                journal__key=f"payment:{payment.token}", account__code=code, debit=100,
            ).exists())
            slip = self.client.get(reverse("order_slip", args=[order.pk]))
            self.assertContains(slip, label)
            self.assertContains(slip, "Balance due")
            self.assertNotContains(slip, "COD to collect")

        data.update(token=str(uuid.uuid4()), received_amount="401")
        self.assertEqual(self.client.post(url, data).status_code, 200)
        self.assertFalse(Order.objects.filter(token=data["token"]).exists())

    def test_mixed_slip_groups_saved_combos_with_their_own_gifts_and_prices(self):
        product = self.product(name="Bundle item", price="400", qty="0")
        gift = self.product(name="Free sample", price="100", qty="0")
        extra = self.product(name="Extra packet", price="80", qty="0")
        bundle = Combo.objects.create(name="Fruit Box", price="350", free_delivery=True, active=True)
        ComboItem.objects.create(combo=bundle, product=product, quantity=1)
        ComboItem.objects.create(combo=bundle, product=gift, quantity=1, gift=True)
        order = services.create_order(self.user, {
            "date": self.day, "customer": "Test Customer", "phone": "01234567890",
            "address": "Test delivery address", "delivery_charge": 60, "discount": 30,
        }, [{"product": extra, "quantity": 2, "price": 80}], [(bundle.pk, 1, None), (bundle.pk, 2, None)], uuid.uuid4())
        bundle.name = "Renamed bundle"
        bundle.price = 600
        bundle.save()
        slip = self.client.get(reverse("order_slip", args=[order.pk]))
        self.assertContains(slip, "Combo + Extra Items")
        self.assertContains(slip, "Fruit Box", count=2)
        self.assertContains(slip, "Free gift", count=2)
        self.assertContains(slip, "Extra items")
        self.assertContains(slip, "Free delivery")
        self.assertContains(slip, "৳ 1,180.00")
        self.assertNotContains(slip, "Renamed bundle")
        self.assertEqual([group["quantity"] for group in slip.context["combos"]], [1, 2])
        self.assertEqual([group["unit_price"] for group in slip.context["combos"]], [Decimal("350")] * 2)
        self.assertEqual(order.items.exclude(order_combo_id=None).count(), 4)

        OrderLine.objects.filter(order=order).update(order_combo=None)
        legacy = self.client.get(reverse("order_slip", args=[order.pk]))
        self.assertContains(legacy, "Fruit Box")
        self.assertEqual(legacy.context["combos"][0]["total"], sum(g["total"] for g in slip.context["combos"]))

    def test_sales_form_uses_current_combo_terms_with_optional_extra_products(self):
        product = self.product(name="Box item", price="400", qty="0")
        gift = self.product(name="Box gift", price="100", qty="0")
        extra = self.product(name="Extra packet", price="80", qty="0")
        bundle = Combo.objects.create(name="Current offer", price="350", free_delivery=True, active=True)
        expired = Combo.objects.create(name="Expired offer", price="250", active=True, ends=self.day - timedelta(days=1))
        ComboItem.objects.create(combo=bundle, product=product, quantity=1)
        ComboItem.objects.create(combo=bundle, product=gift, quantity=1, gift=True, gift_choice=True)
        url = reverse("order_new")
        page = self.client.get(url)
        self.assertNotContains(page, expired.name)
        self.assertContains(page, "Add extra product")
        preview = page.context["combo_catalogue"][str(bundle.pk)]
        self.assertEqual((preview["price"], preview["free_delivery"]), ("350.00", True))
        self.assertEqual([item["name"] for item in preview["items"]], [product.name, gift.name])

        data = {
            "date": str(self.day), "customer": "Test Customer", "phone": "01234567890", "address": "Test address",
            "delivery_charge": "65", "courier_cost": "120", "parcel_cost": "0", "cod_fee": "0", "discount": "0",
            "items-TOTAL_FORMS": "1", "items-INITIAL_FORMS": "0", "items-0-product": "",
            "items-0-quantity": "1", "items-0-price": "", "items-0-discount": "0",
            "combos-TOTAL_FORMS": "1", "combos-INITIAL_FORMS": "0", "combos-0-combo": bundle.pk,
            "combos-0-quantity": "2", "combos-0-gift": gift.pk,
        }

        def post(**changes):
            token = uuid.uuid4()
            response = self.client.post(url, {**data, **changes, "token": str(token)})
            return response, Order.objects.filter(token=token).first()

        response, order = post(**{"combos-0-combo": expired.pk, "combos-0-gift": ""})
        self.assertIn("combo", response.context["combos"].forms[0].errors)
        self.assertIsNone(order)
        response, order = post(**{"combos-0-gift": extra.pk})
        self.assertIn("gift", response.context["combos"].forms[0].errors)
        self.assertIsNone(order)
        response, order = post()
        self.assertEqual(response.status_code, 302)
        self.assertEqual((order.total, order.delivery_charge, order.courier_cost),
                         (Decimal("700"), Decimal("0"), Decimal("120")))
        self.assertEqual(order.items.get(gift=True).quantity, Decimal("2"))

        data.update({"items-0-product": extra.pk, "items-0-quantity": "2"})
        response, order = post()
        self.assertEqual(response.status_code, 302)
        self.assertEqual((order.total, order.delivery_charge), (Decimal("860"), Decimal("0")))
        self.assertEqual(order.items.get(order_combo=None).net, Decimal("160"))
        response, order = post(delivery_override="on")
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(order)
        response, order = post(delivery_override="on", override_reason="Agreed delivery change")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(order.total, Decimal("925"))

    @override_settings(CSRF_TRUSTED_ORIGINS=["https://easybite.example.ts.net"])
    def test_qr_encodes_only_the_authenticated_order_url(self):
        order = self.order(self.product())
        qr_url = reverse("order_qr", args=[order.pk])
        slip_url = reverse("order_slip", args=[order.pk])
        detail_url = reverse("order_detail", args=[order.pk])
        for url in (qr_url, slip_url, detail_url):
            self.assertRedirects(Client().get(url), "/login/?next=" + url, fetch_redirect_response=False)
        restricted = Client()
        staff = User.objects.create_user("restricted-orders")
        Profile.objects.create(user=staff, role=Profile.ADMIN, permissions={"orders": 0})
        restricted.force_login(staff)
        self.assertEqual(restricted.get(qr_url).status_code, 403)
        self.assertEqual(restricted.get(slip_url).status_code, 403)

        with patch("core.views.remote_status", return_value={"url": "https://easybite.example.ts.net"}):
            with patch("qrcode.make", wraps=qrcode.make) as generate:
                qr = self.client.get(qr_url)
                self.assertEqual(generate.call_args.args[0], "https://easybite.example.ts.net" + detail_url)
        self.assertEqual(qr.headers["Content-Type"], "image/svg+xml")
        self.assertIn("no-store", qr.headers["Cache-Control"])
        self.assertIn(b"<svg", qr.content)
        self.assertNotIn(order.phone.encode(), qr.content)
        self.assertContains(self.client.get(slip_url), f'src="{qr_url}"')
