"""Change log entries, notes, external IDs and work logs are only listed for
records the person may view."""

from unittest import mock

from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from crudkit.authorization import about_viewable_records, has_object_permission
from crudkit.field_access import Restrict
from crudkit.models import ChangeLog, ExternalObject, FeedItem, WorkLog, parse_ck_id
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


ENTRY_FIELDS = {
    ChangeLog: "related_object",
    ExternalObject: "related_object",
    FeedItem: "parent_object",
    WorkLog: "related_object",
}


class EntriesAboutEntriesTests(TestCase):
    """Entries about entries: a change to a note on a work log on a customer."""

    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(username="admin", password="pw")
        cls.person = User.objects.create_user(username="person", password="pw")
        grant(cls.person, Customer, "view")
        for model in ENTRY_FIELDS:
            grant(cls.person, model, "view")
        audit = {"created_by": cls.admin, "updated_by": cls.admin}
        acme = Customer.objects.create(name="Acme", **audit)
        globex = Customer.objects.create(name="Globex", **audit)
        ticket = Ticket.objects.create(subject="Broken", **audit)
        cls.external_ids = 0

        # Every chain of up to three entries: about each record, about those entries, and so on.
        cls.entries = []
        about = [acme, globex, ticket]
        for _ in range(3):
            about = [cls.make(model, target) for target in about for model in ENTRY_FIELDS]
            cls.entries += about

        # A note and a change that are about each other.
        note = cls.make(FeedItem, acme)
        change = cls.make(ChangeLog, note)
        note.parent_object = change
        note.save()
        cls.entries += [note, change]

    @classmethod
    def make(cls, model, target):
        values = {}
        if model is ExternalObject:
            cls.external_ids += 1
            values = {"system_name": "hubspot", "system_id": str(cls.external_ids)}
        elif model is WorkLog:
            values = {"end_at": timezone.now()}
        return model.objects.create(
            **{ENTRY_FIELDS[model]: target}, **values, created_by=cls.admin, updated_by=cls.admin
        )

    def may_view(self, entry):
        """The rule, one row at a time: follow the chain to a record the person
        may view, without passing the same type of entry twice."""
        passed = set()
        while type(entry) in ENTRY_FIELDS:
            if type(entry) in passed:
                return False
            passed.add(type(entry))
            entry = getattr(entry, ENTRY_FIELDS[type(entry)])
        return isinstance(entry, Customer) and entry.name == "Acme"

    def assert_only_viewable(self):
        for model in ENTRY_FIELDS:
            with self.subTest(model.__name__):
                expected = {entry.pk for entry in self.entries if type(entry) is model and self.may_view(entry)}
                self.assertTrue(expected)
                listed = model.CrudKitSettings.get_authorized_queryset(self.person, model.objects.all(), "view")
                self.assertEqual({entry.pk for entry in listed}, expected)
        for entry in self.entries[::7] + self.entries[-2:]:
            with self.subTest(str(entry.pk)):
                self.assertEqual(has_object_permission(self.person, entry), self.may_view(entry))

    def test_they_follow_the_record_at_the_end(self):
        with mock.patch.object(Customer.CrudKitSettings, "get_authorized_queryset", only_acme, create=True):
            self.assert_only_viewable()

    def test_a_rule_that_ignores_the_queryset_it_is_given_shows_no_more(self):
        def ignores_its_queryset(user, queryset, action):
            return Customer.objects.filter(name="Acme")

        with mock.patch.object(Customer.CrudKitSettings, "get_authorized_queryset", ignores_its_queryset, create=True):
            self.assert_only_viewable()
            acme, globex = Customer.objects.order_by("name")
            self.assertTrue(has_object_permission(self.person, acme))
            self.assertFalse(has_object_permission(self.person, globex))

    def test_checking_one_entry_only_follows_what_it_is_about(self):
        entry = next(entry for entry in self.entries if type(entry) is ChangeLog and self.may_view(entry))
        with mock.patch.object(Customer.CrudKitSettings, "get_authorized_queryset", only_acme, create=True):
            one = ChangeLog.objects.filter(pk=parse_ck_id(entry.pk)[1])
            sql = str(ChangeLog.CrudKitSettings.get_authorized_queryset(self.person, one, "view").query)
        self.assertIn("testapp_customer", sql)
        self.assertFalse("crudkit_feeditem" in sql)  # assertNotIn would print all the SQL

    def test_no_entries(self):
        self.assertFalse(
            ChangeLog.CrudKitSettings.get_authorized_queryset(self.person, ChangeLog.objects.none(), "view").exists()
        )
