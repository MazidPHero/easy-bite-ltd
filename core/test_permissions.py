from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from .models import Audit, Company, Profile
from .permissions import AREAS


class AccountPermissionsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        Company.objects.create(pk=1, name="Easy Bite")
        cls.owner = User.objects.create_superuser("owner")
        cls.manager = User.objects.create_user("full-admin")
        Profile.objects.create(user=cls.manager, role=Profile.FULL_ADMIN)
        cls.member = User.objects.create_user("store-admin")
        Profile.objects.create(user=cls.member, role=Profile.ADMIN)

    def setUp(self):
        self.client.force_login(self.owner)
        self.member_client = Client()
        self.member_client.force_login(self.member)
        self.manager_client = Client()
        self.manager_client.force_login(self.manager)

    def permission_form(self, **overrides):
        return {**dict.fromkeys(AREAS, "inherit"), **overrides}

    def test_permissions_apply_to_pages_writes_and_combined_exports(self):
        member_url = reverse("user_permissions", args=[self.member.pk])
        response = self.client.post(member_url, self.permission_form(role="admin", accounts="0", orders="1", costing="1"))
        self.assertRedirects(response, member_url)
        self.assertTrue(Audit.objects.filter(action="update_user_permissions", object_id=str(self.member.pk)).exists())
        orders = self.member_client.get(reverse("orders"))
        self.assertEqual(orders.status_code, 200)
        self.assertNotContains(orders, 'href="/orders/new/"')
        for path in ("/orders/new/", "/accounts/", "/reports/", "/reports/1/download/", "/?format=json", "/settings/"):
            self.assertEqual(self.member_client.get(path).status_code, 403, path)
        self.assertEqual(self.member_client.post("/orders/new/").status_code, 403)
        self.assertEqual(self.member_client.post("/costing/save/").status_code, 403)
        self.assertFalse(self.member_client.get("/costing/").context["editable"])
        self.assertRedirects(self.member_client.get("/"), "/orders/")

        response = self.client.post(member_url, self.permission_form(role="admin"))
        self.assertRedirects(response, member_url)
        self.assertEqual(self.member_client.get("/orders/new/").status_code, 200)
        self.assertEqual(self.member_client.get("/?format=json").status_code, 200)

    def test_delegation_respects_owner_boundaries_and_the_managers_access(self):
        manager_url = reverse("user_permissions", args=[self.manager.pk])
        member_url = reverse("user_permissions", args=[self.member.pk])
        self.assertEqual(self.manager_client.post(member_url, self.permission_form()).status_code, 403)
        self.assertRedirects(
            self.client.post(manager_url, self.permission_form(role="admin_full", manage_users="on", accounts="0")),
            manager_url,
        )
        self.assertEqual(self.manager_client.post(member_url, self.permission_form(accounts="0")).status_code, 403)
        self.assertRedirects(
            self.client.post(member_url, self.permission_form(role="admin", accounts="0")), member_url,
        )
        self.assertEqual(self.manager_client.post(manager_url, self.permission_form()).status_code, 403)
        self.assertEqual(self.manager_client.post(reverse("user_toggle", args=[self.owner.pk])).status_code, 403)
        self.assertEqual(self.manager_client.post(reverse("user_access_level", args=[self.member.pk]), {"level": "full"}).status_code, 403)
        raised = self.manager_client.post(member_url, self.permission_form(role="admin_full", accounts="2"))
        self.assertContains(raised, "আপনার অনুমতির চেয়ে বেশি অ্যাক্সেস দেওয়া যাবে না।")
        self.assertRedirects(
            self.manager_client.post(member_url, self.permission_form(role="admin_full", accounts="0", orders="1")),
            member_url,
        )
        self.member.profile.refresh_from_db()
        self.assertEqual(self.member.profile.role, Profile.ADMIN)
        self.assertEqual(self.member.profile.permissions, {"accounts": 0, "orders": 1})
        self.assertEqual(self.manager_client.get("/settings/?tab=activity").status_code, 200)
        self.assertEqual(self.member_client.get("/settings/?tab=activity").status_code, 403)

    def test_account_status_actions_are_explicit_and_respect_delegation(self):
        detail_url = reverse("user_permissions", args=[self.member.pk])
        toggle_url = reverse("user_toggle", args=[self.member.pk])
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "en"
        self.assertContains(self.client.get(detail_url), 'name="state" value="active" disabled')
        self.assertEqual(self.client.get(toggle_url).status_code, 405)
        self.assertEqual(self.manager_client.post(toggle_url, {"state": "inactive"}).status_code, 403)
        self.manager.profile.permissions = {"manage_users": True}
        self.manager.profile.save(update_fields=["permissions"])
        for _ in range(2):
            self.assertRedirects(self.manager_client.post(toggle_url, {"state": "inactive"}), detail_url)
        self.member.refresh_from_db()
        self.assertFalse(self.member.is_active)
        self.assertEqual(Audit.objects.filter(action="toggle_user", object_id=str(self.member.pk)).count(), 1)
        self.assertEqual(self.member_client.get(reverse("orders")).status_code, 302)
        self.assertContains(self.client.get(detail_url), 'name="state" value="inactive" disabled')
        self.assertRedirects(self.client.post(toggle_url, {"state": "active"}), detail_url)
        self.member.refresh_from_db()
        self.assertTrue(self.member.is_active)

    def test_owner_can_confirm_deletion_and_keep_account_history(self):
        detail_url = reverse("user_permissions", args=[self.member.pk])
        delete_url = reverse("user_delete", args=[self.member.pk])
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "en"
        self.manager.profile.permissions = {"manage_users": True}
        self.manager.profile.save(update_fields=["permissions"])
        self.member.set_password("test-password")
        self.member.save(update_fields=["password"])
        self.member_client.force_login(self.member)
        historical = Audit.objects.create(actor=self.member, action="add_product", object_type="Product", object_id="1")

        self.assertContains(self.client.get(detail_url), f'href="{delete_url}"')
        self.assertNotContains(self.manager_client.get(detail_url), f'href="{delete_url}"')
        self.assertEqual(self.manager_client.post(delete_url, {"username": self.member.username}).status_code, 403)
        self.assertEqual(self.client.get(reverse("user_delete", args=[self.owner.pk])).status_code, 403)
        self.assertContains(self.client.get(delete_url), 'name="username"')
        self.assertContains(self.client.post(delete_url, {"username": "wrong"}), "The username did not match.")
        self.member.refresh_from_db()
        self.assertTrue(self.member.is_active)

        self.assertRedirects(self.client.post(delete_url, {"username": self.member.username}), reverse("settings"))
        self.member.refresh_from_db()
        self.assertFalse(self.member.is_active)
        self.assertFalse(self.member.has_usable_password())
        self.assertIsNotNone(self.member.profile.deleted_at)
        self.assertFalse(Client().login(username=self.member.username, password="test-password"))
        self.assertEqual(self.member_client.get(reverse("orders")).status_code, 302)
        self.assertEqual(Audit.objects.get(pk=historical.pk).actor_id, self.member.pk)
        self.assertTrue(Audit.objects.filter(action="delete_user", object_id=str(self.member.pk), actor=self.owner).exists())
        self.assertNotContains(self.client.get(reverse("settings")), f'href="{detail_url}"')
        self.assertContains(self.client.get(reverse("settings") + "?status=deleted"), f'href="{detail_url}"')
        self.assertContains(self.client.get(detail_url), "Deleted")
        self.assertNotContains(self.client.get(detail_url), f'href="{delete_url}"')
        self.assertEqual(self.client.post(reverse("user_toggle", args=[self.member.pk]), {"state": "active"}).status_code, 403)
        self.assertEqual(self.client.post(detail_url, self.permission_form(role="admin_full")).status_code, 403)
        self.client.post(reverse("user_access_level", args=[self.member.pk]), {"level": "full"})
        self.member.profile.refresh_from_db()
        self.assertEqual(self.member.profile.role, Profile.ADMIN)

    def test_deleted_signup_cannot_be_approved(self):
        pending = User.objects.create_user("pending", is_active=False)
        Profile.objects.create(user=pending, role=Profile.PENDING)
        self.assertRedirects(
            self.client.post(reverse("user_delete", args=[pending.pk]), {"username": pending.username}), reverse("settings"),
        )
        self.assertEqual(self.client.post(reverse("user_approve", args=[pending.pk])).status_code, 403)
