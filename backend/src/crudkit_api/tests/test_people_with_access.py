"""`people_with_access` and the Permissions tab: costs the same however many people
there are, and row rules that ask `has_perm` get Django's answer."""

from unittest import mock

from django.contrib.auth.models import Group, User
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from crudkit.authorization import people_with_access
from crudkit.field_access import Restrict, create_field_permissions
from crudkit_api import services
from tests.support import grant, grant_group
from tests.testapp.models import Customer


class PeopleWithAccessTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(username="admin", password="pw")
        cls.acme = Customer.objects.create(name="Acme", created_by=cls.admin, updated_by=cls.admin)
        cls.sales = Group.objects.create(name="Sales")
        grant_group(cls.sales, Customer, "view")

    def add_people(self, count, start=0):
        for i in range(start, start + count):
            person = User.objects.create_user(username=f"p{i:03}", password="pw")
            if i % 2:
                person.groups.add(self.sales)
            else:
                grant(person, Customer, "view", "change")

    def queries(self):
        with CaptureQueriesContext(connection) as captured:
            services.get_access(self.acme, self.admin)
        return len(captured)

    def test_queries_do_not_grow_with_people(self):
        self.add_people(3)
        few = self.queries()
        self.add_people(30, start=3)
        self.assertEqual(self.queries(), few)

    def test_queries_do_not_grow_with_people_and_restricted_fields(self):
        restricted = {"email": Restrict.view}
        with mock.patch.object(Customer.CrudKitSettings, "restricted_fields", restricted, create=True):
            create_field_permissions()
            self.add_people(3)
            few = self.queries()
            self.add_people(30, start=3)
            self.assertEqual(self.queries(), few)

    def test_a_row_rule_asking_has_perm_gets_djangos_answer(self):
        self.add_people(2)
        grant(User.objects.get(username="p001"), Customer, "delete")

        def rule(user, queryset, action):
            return queryset if user.has_perm("testapp.delete_customer") else queryset.none()

        with mock.patch.object(Customer.CrudKitSettings, "get_authorized_queryset", staticmethod(rule), create=True):
            names = [row["user"].username for row in people_with_access(self.acme)]
        self.assertEqual(names, ["admin", "p001"])
