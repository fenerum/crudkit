from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from crudkit.models import View, Workspace
from crudkit.utils import get_model_types
from crudkit_api import records
from tests.support import grant
from tests.testapp.models import Customer, Ticket


class GenericAPIAuthorizationTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="owner", password="pw")
        self.other = User.objects.create_user(username="other", password="pw")
        self.customer = Customer.objects.create(
            name="Visible customer",
            created_by=self.owner,
            updated_by=self.owner,
        )
        self.client = APIClient()

    def test_anonymous_requests_are_rejected(self):
        response = self.client.get("/api/v1/CUS/")
        self.assertEqual(response.status_code, 401)

    def test_authenticated_user_needs_model_permission(self):
        self.client.force_authenticate(self.other)
        response = self.client.get("/api/v1/CUS/")
        self.assertEqual(response.status_code, 403)

    def test_user_with_view_permission_can_list_model(self):
        grant(self.other, Customer, "view")
        self.client.force_authenticate(self.other)
        response = self.client.get("/api/v1/CUS/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["id"] for row in response.data["results"]], [self.customer.pk])

    def test_private_views_and_workspaces_are_owner_scoped(self):
        grant(self.other, Customer, "view")
        grant(self.other, View, "view", "change")
        grant(self.other, Workspace, "view")
        public_view = View.objects.create(
            name="Shared",
            model="CUS",
            fields=["name"],
            public=True,
            created_by=self.owner,
            updated_by=self.owner,
        )
        private_view = View.objects.create(
            name="Private",
            model="CUS",
            fields=["name"],
            public=False,
            created_by=self.owner,
            updated_by=self.owner,
        )
        own_view = View.objects.create(
            name="Mine",
            model="CUS",
            fields=["name"],
            public=False,
            created_by=self.other,
            updated_by=self.other,
        )
        public_workspace = Workspace.objects.create(
            name="Shared workspace",
            public=True,
            created_by=self.owner,
            updated_by=self.owner,
        )
        Workspace.objects.create(
            name="Private workspace",
            public=False,
            created_by=self.owner,
            updated_by=self.owner,
        )

        self.client.force_authenticate(self.other)
        views = self.client.get("/api/v1/VIW/").data["results"]
        workspaces = self.client.get("/api/v1/WSP/").data["results"]

        self.assertEqual({row["id"] for row in views}, {public_view.pk, own_view.pk})
        self.assertEqual({row["id"] for row in workspaces}, {public_workspace.pk})

        response = self.client.patch(
            f"/api/v1/VIW/{private_view.pk}/",
            {"name": "Changed"},
            format="json",
        )
        self.assertEqual(response.status_code, 404)

    def test_views_on_types_the_user_cannot_view_are_left_out(self):
        grant(self.other, View, "view")
        grant(self.other, Workspace, "view")
        grant(self.other, Ticket, "view")
        audit = {"public": True, "created_by": self.owner, "updated_by": self.owner}
        customers = View.objects.create(name="Customers", model="CUS", fields=["name"], **audit)
        tickets = View.objects.create(name="Tickets", model="TIC", fields=["subject"], **audit)
        own = View.objects.create(
            name="Mine", model="CUS", fields=["name"], public=False, created_by=self.other, updated_by=self.other
        )
        mixed = Workspace.objects.create(name="Mixed", views=[customers.pk, tickets.pk], **audit)
        Workspace.objects.create(name="Sales", views=[customers.pk], **audit)
        empty = Workspace.objects.create(name="Empty", views=[], **audit)
        own_workspace = Workspace.objects.create(
            name="My sales", views=[own.pk], public=False, created_by=self.other, updated_by=self.other
        )

        self.client.force_authenticate(self.other)
        views = {row["id"] for row in self.client.get("/api/v1/VIW/").data["results"]}
        workspaces = {row["id"] for row in self.client.get("/api/v1/WSP/").data["results"]}

        self.assertEqual(views, {tickets.pk})
        self.assertEqual(workspaces, {mixed.pk, empty.pk, own_workspace.pk})
        self.assertEqual(self.client.get(f"/api/v1/VIW/{customers.pk}/").status_code, 404)

    def test_search_only_returns_permitted_models(self):
        grant(self.other, Customer, "view")
        Ticket.objects.create(
            subject="Visible customer internal ticket",
            created_by=self.owner,
            updated_by=self.owner,
        )
        self.client.force_authenticate(self.other)

        response = self.client.get("/api/v1/search/", {"q": "Visible customer"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["id"] for row in response.data["results"]], [self.customer.pk])


class APIRootAuthorizationTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_anonymous_requests_are_rejected(self):
        response = self.client.get("/api/v1/")
        self.assertEqual(response.status_code, 401)

    def test_superuser_sees_every_model(self):
        self.client.force_authenticate(User.objects.create_superuser(username="root", password="pw"))

        response = self.client.get("/api/v1/")

        self.assertEqual(response.status_code, 200)
        self.assertLessEqual({"CUS", "TIC"}, set(response.data))

    def test_root_only_lists_models_the_user_can_view(self):
        user = User.objects.create_user(username="other", password="pw")
        grant(user, Customer, "view")
        self.client.force_authenticate(user)

        response = self.client.get("/api/v1/")

        self.assertEqual(response.status_code, 200)
        self.assertIn("CUS", response.data)
        self.assertNotIn("TIC", response.data)

    def test_user_without_model_permissions_gets_an_empty_listing(self):
        self.client.force_authenticate(User.objects.create_user(username="nobody", password="pw"))

        response = self.client.get("/api/v1/")

        self.assertEqual(response.status_code, 200)
        # Proposals, agents and tasks use owner_access: everyone may list their own.
        self.assertEqual(set(response.data) & set(get_model_types()), {"ASP", "AGT", "AGR", "JOB"})


def only_acme(user, queryset, action):
    return queryset.filter(name="Acme")


class LinkedRecordTests(TestCase):
    """A record a person may not view shows only as its ID where another record links to it."""

    def setUp(self):
        self.admin = User.objects.create_superuser(username="admin", password="pw")
        self.person = User.objects.create_user(username="person", password="pw")
        audit = {"created_by": self.admin, "updated_by": self.admin}
        self.acme = Customer.objects.create(name="Acme", email="ceo@acme.test", **audit)
        self.globex = Customer.objects.create(name="Globex", email="ceo@globex.test", **audit)
        self.acme_ticket = Ticket.objects.create(subject="Acme's", customer=self.acme, **audit)
        self.globex_ticket = Ticket.objects.create(subject="Globex's", customer=self.globex, **audit)
        grant(self.person, Ticket, "view")
        self.client = APIClient()

    def customers(self, user):
        self.client.force_authenticate(User.objects.get(pk=user.pk))
        detail = self.client.get(f"/api/v1/TIC/{self.globex_ticket.pk}/").json()["customer"]
        listed = {row["subject"]: row["customer"] for row in self.client.get("/api/v1/TIC/").json()["results"]}
        return detail, listed

    def test_without_view_permission_only_the_id_is_shown(self):
        detail, listed = self.customers(self.person)
        self.assertEqual(detail, {"id": self.globex.pk})
        self.assertEqual(listed["Acme's"], {"id": self.acme.pk})

    def test_row_rules_decide_per_record(self):
        grant(self.person, Customer, "view")
        with mock.patch.object(Customer.CrudKitSettings, "get_authorized_queryset", only_acme, create=True):
            detail, listed = self.customers(self.person)
            record = records.get_record(User.objects.get(pk=self.person.pk), self.globex_ticket.pk)
        self.assertEqual(detail, {"id": self.globex.pk})
        self.assertEqual(listed["Acme's"]["email"], "ceo@acme.test")
        self.assertEqual(record["customer"], {"id": self.globex.pk})

    def test_people_who_may_view_the_record_see_it_in_full(self):
        detail, _ = self.customers(self.admin)
        self.assertEqual(detail["email"], "ceo@globex.test")
