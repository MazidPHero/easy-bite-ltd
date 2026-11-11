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
