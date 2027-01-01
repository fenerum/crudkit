from unittest.mock import patch

from django.contrib.auth.models import Permission, User
from django.test import TestCase
from rest_framework.test import APIClient

from crudkit.field_access import Restrict, create_field_permissions
from crudkit.models import View
from tests.support import grant
from tests.testapp.models import Customer, Ticket, Topic

SECRET = "legal@acme.test"


class SecurityTestCase(TestCase):
    """Mallory may work with customers, tickets and saved views. The email of
    customers is restricted, and Mallory lacks its permission; Alice has it."""

    restrict = Restrict.view

    def setUp(self):
        self.restrict_field(Customer, "email", self.restrict)
        self.admin = User.objects.create_superuser("admin", email="root@acme.test", password="pw")
        self.alice = self.person("alice")
        self.allow_field(self.alice, Customer, "email", "change")
        self.mallory = self.person("mallory")
        self.audit = {"created_by": self.admin, "updated_by": self.admin}
        self.topic = Topic.objects.create(name="Billing", **self.audit)
        self.acme = Customer.objects.create(name="Acme", email=SECRET, topic=self.topic, owner=self.admin, **self.audit)
        self.globex = Customer.objects.create(name="Globex", email="a@globex.test", **self.audit)
        self.ticket = Ticket.objects.create(subject="Help", customer=self.acme, **self.audit)
        self.other_ticket = Ticket.objects.create(subject="Hello", customer=self.globex, **self.audit)

    def person(self, name):
        user = User.objects.create_user(name, password="pw")
        for model in (Customer, Ticket, View, Topic):
            grant(user, model, "view", "add", "change")
        return user

    def settings_of(self, model, **values):
        """Override `model.CrudKitSettings` attributes for this test."""
        for name, value in values.items():
            patcher = patch.object(model.CrudKitSettings, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)

    def restrict_field(self, model, field, level):
        declared = dict(getattr(model.CrudKitSettings, "restricted_fields", {}))
        self.settings_of(model, restricted_fields={**declared, field: level})
        create_field_permissions()

    def allow_field(self, user, model, field, action):
        codename = f"{action}_{model._meta.model_name}_{field}"
        user.user_permissions.add(Permission.objects.get(codename=codename))

    def hide_row(self, model, hidden):
        """Give `model` a row rule that leaves `hidden` out for everyone but superusers."""
        self.settings_of(
            model, get_authorized_queryset=staticmethod(lambda user, queryset, action: queryset.exclude(pk=hidden.pk))
        )

    def api(self, user):
        client = APIClient()
        client.force_authenticate(User.objects.get(pk=user.pk))  # fresh, so permissions aren't cached
        return client

    def stored_view(self, author, model="CUS", **values):
        """A view already in the database, such as one saved before the checks existed."""
        return View.objects.create(
            **{"name": "Stored", "model": model, "fields": ["id"], "created_by": author, "updated_by": author, **values}
        )
