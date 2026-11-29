"""Change log entries, notes, external IDs and work logs are only listed for
records the person may view."""

from unittest import mock

from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from crudkit.authorization import about_viewable_records
from crudkit.field_access import Restrict
from crudkit.models import ChangeLog, ExternalObject, FeedItem, WorkLog
from tests.support import grant
from tests.testapp.models import Customer, Ticket


def only_acme(user, queryset, action):
    return queryset.filter(name="Acme")


class EntriesAboutRecordsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(username="admin", password="pw")
        cls.person = User.objects.create_user(username="person", password="pw")
        audit = {"created_by": cls.admin, "updated_by": cls.admin}
        cls.acme = Customer.objects.create(name="Acme", **audit)
        cls.globex = Customer.objects.create(name="Globex", created_by=cls.person, updated_by=cls.person)
        cls.ticket = Ticket.objects.create(subject="Broken", **audit)
        cls.entries = {}
        for record in (cls.acme, cls.globex, cls.ticket):
            generic = {
                "related_content_type": ContentType.objects.get_for_model(record),
                "related_object_id": record.pk,
            }
            cls.entries[record.pk] = {
                "CHG": ChangeLog.objects.create(**generic, field_changes={"name": [None, str(record)]}, **audit),
                "FEI": FeedItem.objects.create(parent_object=record, body=f"About {record}", **audit),
                "EXT": ExternalObject.objects.create(system_name="hubspot", system_id=record.pk, **generic, **audit),
                "WLG": WorkLog.objects.create(**generic, end_at=timezone.now(), **audit),
            }
        cls.orphan = ChangeLog.objects.create(label="About nothing", **audit)
        grant(cls.person, Customer, "view")
        grant(cls.person, ChangeLog, "view")
        grant(cls.person, FeedItem, "view")
        grant(cls.person, ExternalObject, "view")
        grant(cls.person, WorkLog, "view")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.person)

    def listed(self, type_id):
        response = self.client.get(f"/api/v1/{type_id}/")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["count"], len(response.data["results"]))
        return {row["id"] for row in response.data["results"]}

    def ids(self, type_id, *records):
        return {self.entries[record.pk][type_id].pk for record in records}

    def test_types_without_row_rules_list_all_their_entries(self):
        for type_id in ("CHG", "FEI", "EXT", "WLG"):
            with self.subTest(type_id):
                self.assertEqual(self.listed(type_id), self.ids(type_id, self.acme, self.globex))

    def test_row_rules_narrow_the_entries(self):
        with mock.patch.object(Customer.CrudKitSettings, "get_authorized_queryset", only_acme, create=True):
            for type_id in ("CHG", "FEI", "EXT", "WLG"):
                with self.subTest(type_id):
                    self.assertEqual(self.listed(type_id), self.ids(type_id, self.acme))
            hidden = self.entries[self.globex.pk]["CHG"]
            self.assertEqual(self.client.get(f"/api/v1/CHG/{hidden.pk}/").status_code, 404)

    def test_owner_access_only_lists_entries_about_own_records(self):
        self.person.user_permissions.remove(*self.person.user_permissions.filter(codename="view_customer"))
        self.person = User.objects.get(pk=self.person.pk)
        self.client.force_authenticate(self.person)
        with mock.patch.object(Customer.CrudKitSettings, "owner_access", True):
            self.assertEqual(self.listed("CHG"), self.ids("CHG", self.globex))

    def test_hard_deleted_record_of_a_type_with_row_rules_is_superusers_only(self):
        Customer.objects.filter(pk=self.acme.pk).delete()
        expected = self.ids("CHG", self.acme)
        with mock.patch.object(Customer.CrudKitSettings, "get_authorized_queryset", only_acme, create=True):
            self.assertEqual(self.listed("CHG") & expected, set())
        self.assertEqual(self.listed("CHG") & expected, expected)

    def test_entries_about_no_record_are_superusers_only(self):
        self.assertNotIn(self.orphan.pk, self.listed("CHG"))
        self.client.force_authenticate(self.admin)
        self.assertIn(self.orphan.pk, self.listed("CHG"))
        self.assertTrue(self.ids("CHG", self.ticket) <= self.listed("CHG"))

    def test_hidden_fields_are_left_out_of_field_changes(self):
        entry = ChangeLog.objects.create(
            related_object=self.acme,
            field_changes={"name": ["Old", "Acme"], "email": [None, "ceo@acme.test"]},
            created_by=self.admin,
            updated_by=self.admin,
        )
        with mock.patch.object(Customer.CrudKitSettings, "restricted_fields", {"email": Restrict.view}):
            detail = self.client.get(f"/api/v1/CHG/{entry.pk}/").data
            listed = next(row for row in self.client.get("/api/v1/CHG/").data["results"] if row["id"] == entry.pk)
            self.client.force_authenticate(self.admin)
            as_admin = self.client.get(f"/api/v1/CHG/{entry.pk}/").data
        self.assertEqual(detail["field_changes"], {"name": ["Old", "Acme"]})
        self.assertEqual(listed["field_changes"], {"name": ["Old", "Acme"]})
        self.assertIn("email", as_admin["field_changes"])

    def test_only_narrowed_types_get_a_subquery(self):
        queryset = ChangeLog.objects.all()
        plain = str(about_viewable_records(self.person, queryset, "related_content_type", "related_object_id").query)
        self.assertNotIn("testapp_customer", plain)
        with mock.patch.object(Customer.CrudKitSettings, "get_authorized_queryset", only_acme, create=True):
            narrowed = about_viewable_records(self.person, queryset, "related_content_type", "related_object_id")
            self.assertIn("testapp_customer", str(narrowed.query))

    def test_entries_about_a_note_follow_the_notes_record(self):
        notes = {record.pk: self.entries[record.pk]["FEI"] for record in (self.acme, self.globex)}
        about_notes = {
            pk: ChangeLog.objects.create(related_object=note, created_by=self.admin, updated_by=self.admin).pk
            for pk, note in notes.items()
        }
        with mock.patch.object(Customer.CrudKitSettings, "get_authorized_queryset", only_acme, create=True):
            listed = self.listed("CHG")
        self.assertIn(about_notes[self.acme.pk], listed)
        self.assertNotIn(about_notes[self.globex.pk], listed)
