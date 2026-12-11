"""`CrudKitSettings.restricted_feed`: a record's notes and feed entries only some
people may read or add to, while the record itself stays visible."""

from unittest import mock
from urllib.parse import urlencode

from django.contrib.auth.models import Permission, User
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from crudkit.authorization import about_viewable_records, has_object_permission
from crudkit.checks import check_restricted_feed
from crudkit.field_access import Restrict, create_field_permissions, feed_access, require_feed_add
from crudkit.models import ChangeLog, ExternalObject, FeedItem, WorkLog
from crudkit_api import records, services
from crudkit_mcp.tools import _add_note
from tests.support import grant
from tests.testapp.models import Call, Customer, Ticket


class RestrictedFeedTestCase(TestCase):
    """HR may add to the activity of customers, the reader may only read it, the
    colleague sees neither; all three may view and change customers."""

    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(username="admin", password="pw")
        cls.hr = User.objects.create_user(username="hr", password="pw")
        cls.reader = User.objects.create_user(username="reader", password="pw")
        cls.colleague = User.objects.create_user(username="colleague", password="pw")
        audit = {"created_by": cls.admin, "updated_by": cls.admin}
        cls.acme = Customer.objects.create(name="Acme", **audit)
        cls.ticket = Ticket.objects.create(subject="Broken", **audit)
        cls.note = FeedItem.objects.create(parent_object=cls.acme, body="Off sick", **audit)
        cls.ticket_note = FeedItem.objects.create(parent_object=cls.ticket, body="Rebooted", **audit)
        cls.note_change = ChangeLog.objects.create(
            related_content_type=ContentType.objects.get_for_model(FeedItem),
            related_object_id=cls.note.pk,
            field_changes={"body": [None, "Off sick"]},
            **audit,
        )
        for user in (cls.hr, cls.reader, cls.colleague):
            grant(user, Customer, "view", "change")
            grant(user, Ticket, "view")
            grant(user, FeedItem, "view", "add", "change", "delete")
            grant(user, ChangeLog, "view")
            grant(user, WorkLog, "view", "add", "change")
            grant(user, Call, "view", "add")

    def setUp(self):
        patcher = mock.patch.object(Customer.CrudKitSettings, "restricted_feed", Restrict.view, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        create_field_permissions()
        self.give(self.hr, "change_customer_feed")
        self.give(self.reader, "view_customer_feed")
        self.api = APIClient()

    def give(self, user, codename):
        user.user_permissions.add(Permission.objects.get(codename=codename))

    def fresh(self, user):
        return User.objects.get(pk=user.pk)

    def listed(self, user, type_id, **params):
        self.api.force_authenticate(user)
        response = self.api.get(f"/api/v1/{type_id}/", params)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["count"], len(response.data["results"]))
        return {row["id"] for row in response.data["results"]}


class RestrictedFeedReadTests(RestrictedFeedTestCase):
    def test_permissions_are_created(self):
        names = dict(Permission.objects.filter(codename__endswith="_customer_feed").values_list("codename", "name"))
        self.assertEqual(
            names,
            {
                "change_customer_feed": "Can add to the activity of customer",
                "view_customer_feed": "Can view the activity of customer",
            },
        )

    def test_feed_access(self):
        self.assertEqual(feed_access(self.fresh(self.hr), Customer), "edit")
        self.assertEqual(feed_access(self.fresh(self.reader), Customer), "view")
        self.assertIsNone(feed_access(self.fresh(self.colleague), Customer))
        self.assertEqual(feed_access(self.admin, Customer), "edit")
        self.assertEqual(feed_access(None, Customer), "edit")
        self.assertEqual(feed_access(self.fresh(self.colleague), Ticket), "edit")
        with mock.patch.object(Customer.CrudKitSettings, "restricted_feed", Restrict.edit):
            self.assertEqual(feed_access(self.fresh(self.colleague), Customer), "view")
            self.assertEqual(feed_access(self.fresh(self.hr), Customer), "edit")

    def test_view_restriction_hides_notes_from_the_feed_and_the_inbox(self):
        feed = {"parent_object": self.acme.id}
        self.assertEqual(self.listed(self.colleague, "FEI", **feed), set())
        self.assertEqual(self.listed(self.colleague, "FEI"), {self.ticket_note.pk})
        self.assertEqual(self.listed(self.reader, "FEI", **feed), {self.note.pk})
        self.assertEqual(self.listed(self.hr, "FEI", **feed), {self.note.pk})
        self.assertEqual(self.listed(self.admin, "FEI"), {self.note.pk, self.ticket_note.pk})
        self.api.force_authenticate(self.colleague)
        self.assertEqual(self.api.get(f"/api/v1/FEI/{self.note.pk}/").status_code, 404)
        # The record itself stays visible.
        self.assertEqual(self.api.get(f"/api/v1/CUS/{self.acme.pk}/").status_code, 200)

    def test_edit_restriction_lets_everyone_read(self):
        with mock.patch.object(Customer.CrudKitSettings, "restricted_feed", Restrict.edit):
            self.assertEqual(self.listed(self.colleague, "FEI"), {self.note.pk, self.ticket_note.pk})

    def test_unrestricted_types_are_unchanged(self):
        with mock.patch.object(Customer.CrudKitSettings, "restricted_feed", None):
            self.assertEqual(self.listed(self.colleague, "FEI"), {self.note.pk, self.ticket_note.pk})

    def test_change_log_of_notes_follows(self):
        self.assertNotIn(self.note_change.pk, self.listed(self.colleague, "CHG"))
        self.assertIn(self.note_change.pk, self.listed(self.reader, "CHG"))

    def test_feed_read_by_mcp_and_the_assistant_follows(self):
        acme_id = self.acme.id
        self.assertEqual(records.get_record(self.fresh(self.colleague), acme_id, ["feed"])["feed"], [])
        self.assertEqual(
            [entry["body"] for entry in records.get_record(self.fresh(self.reader), acme_id, ["feed"])["feed"]],
            ["Off sick"],
        )
        self.assertEqual(services.get_feed(self.acme, user=self.fresh(self.colleague)), [])
        self.assertEqual(len(services.get_feed(self.acme)), 1)

    def test_realtime_hints_follow(self):
        self.assertFalse(has_object_permission(self.fresh(self.colleague), FeedItem(pk=self.note.pk)))
        self.assertTrue(has_object_permission(self.fresh(self.reader), FeedItem(pk=self.note.pk)))

    def test_changing_or_deleting_notes_needs_the_change_permission(self):
        for user, allowed in ((self.reader, False), (self.hr, True)):
            with self.subTest(user.username):
                self.api.force_authenticate(user)
                response = self.api.patch(f"/api/v1/FEI/{self.note.pk}/", {"body": "Edited"}, format="json")
                self.assertEqual(response.status_code, 200 if allowed else 404)
        self.assertFalse(has_object_permission(self.fresh(self.reader), self.note, "delete"))

    def test_about_viewable_records_takes_the_feed_permission_for_other_entries(self):
        queryset = FeedItem.objects.all()
        args = ("parent_content_type", "parent_object_id")
        colleague = self.fresh(self.colleague)
        self.assertEqual(set(about_viewable_records(colleague, queryset, *args)), {self.note, self.ticket_note})
        self.assertEqual(set(about_viewable_records(colleague, queryset, *args, "view")), {self.ticket_note})
        reader = self.fresh(self.reader)
        self.assertEqual(set(about_viewable_records(reader, queryset, *args, "change")), {self.ticket_note})
        # One for the types the entries are about, one for the entries.
        with self.assertNumQueries(2):
            list(about_viewable_records(colleague, queryset, *args, "view"))

    def test_require_feed_add(self):
        require_feed_add(self.fresh(self.hr), self.acme)
        require_feed_add(self.fresh(self.colleague), self.ticket)
        with self.assertRaises(PermissionDenied):
            require_feed_add(self.fresh(self.reader), self.acme)

    def test_invalid_values_fail_the_check(self):
        self.assertEqual(check_restricted_feed(None), [])
        with mock.patch.object(Customer.CrudKitSettings, "restricted_feed", "secret"):
            self.assertEqual([error.id for error in check_restricted_feed(None)], ["crudkit.E007"])
        with mock.patch.object(Customer.CrudKitSettings, "restricted_feed", ["view"]):
            self.assertEqual([error.id for error in check_restricted_feed(None)], ["crudkit.E007"])


class RestrictedFeedWriteTests(RestrictedFeedTestCase):
    def post(self, user, url, payload):
        self.api.force_authenticate(user)
        return self.api.post(url, payload, format="json")

    def test_adding_a_note_needs_the_change_permission(self):
        note = {"parent_object": self.acme.id, "body": "Back at work"}
        for user, status in ((self.colleague, 403), (self.reader, 403), (self.hr, 201), (self.admin, 201)):
            with self.subTest(user.username):
                self.assertEqual(self.post(user, "/api/v1/FEI/", note).status_code, status)
        with mock.patch.object(Customer.CrudKitSettings, "restricted_feed", Restrict.edit):
            self.assertEqual(self.post(self.colleague, "/api/v1/FEI/", note).status_code, 403)
        ticket_note = {"parent_object": self.ticket.id, "body": "Fixed"}
        self.assertEqual(self.post(self.colleague, "/api/v1/FEI/", ticket_note).status_code, 201)

    def test_a_note_cannot_be_moved_onto_a_restricted_activity(self):
        audit = {"created_by": self.admin, "updated_by": self.admin}
        ExternalObject.objects.create(system_name="helpdesk", system_id="1", related_object=self.ticket_note, **audit)
        self.api.force_authenticate(self.reader)
        move = {"parent_object": self.acme.id}
        bulk = {"ids": [self.ticket_note.id], "operation": "update", "fields": move}
        for name, response in {
            "patch": self.api.patch(f"/api/v1/FEI/{self.ticket_note.pk}/", move, format="json"),
            "external": self.api.patch("/api/v1/FEI/external/helpdesk/1/", move, format="json"),
            "bulk": self.api.post("/api/v1/FEI/bulk/", bulk, format="json"),
        }.items():
            with self.subTest(name):
                self.assertEqual(response.status_code, 403, response.data)
        self.assertEqual(FeedItem.objects.get(pk=self.ticket_note.pk).parent_object, self.ticket)

    def test_logging_an_entry_from_the_record_needs_the_change_permission(self):
        url = f"/api/v1/CAL/?from_object={self.acme.id}"
        self.assertEqual(self.post(self.reader, url, {"subject": "Checked in"}).status_code, 403)
        self.assertFalse(Call.objects.filter(subject="Checked in").exists())
        self.assertEqual(self.post(self.hr, url, {"subject": "Checked in"}).status_code, 201)

    def test_mcp_and_proposals_cannot_add_notes(self):
        for propose in (False, True):
            with self.subTest(propose=propose), self.assertRaises(PermissionDenied):
                _add_note(self.fresh(self.reader), {"id": self.acme.id, "body": "Sneaky"}, propose=propose)
        self.assertEqual(_add_note(self.fresh(self.hr), {"id": self.acme.id, "body": "Fine"})["kind"], "note")


class RestrictedWorkLogTests(RestrictedFeedTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        audit = {"created_by": cls.admin, "updated_by": cls.admin}
        cls.work_log = WorkLog.objects.create(related_object=cls.acme, end_at=timezone.now(), **audit)
        cls.ticket_work_log = WorkLog.objects.create(related_object=cls.ticket, end_at=timezone.now(), **audit)
        related = {"related_content_type": ContentType.objects.get_for_model(WorkLog)}
        cls.change = ChangeLog.objects.create(**related, related_object_id=cls.work_log.pk, **audit)

    def start(self, user, payload, **params):
        self.api.force_authenticate(user)
        return self.api.post(f"/api/v1/WLG/?{urlencode(params)}", payload, format="json")

    def test_view_restriction_hides_work_logs(self):
        self.assertEqual(self.listed(self.colleague, "WLG"), {self.ticket_work_log.pk})
        self.assertNotIn(self.change.pk, self.listed(self.colleague, "CHG"))
        for user in (self.reader, self.hr, self.admin):
            with self.subTest(user.username):
                self.assertEqual(self.listed(user, "WLG"), {self.work_log.pk, self.ticket_work_log.pk})
        self.assertIn(self.change.pk, self.listed(self.reader, "CHG"))

    def test_edit_restriction_lets_everyone_read(self):
        with mock.patch.object(Customer.CrudKitSettings, "restricted_feed", Restrict.edit):
            self.assertEqual(self.listed(self.colleague, "WLG"), {self.work_log.pk, self.ticket_work_log.pk})

    def test_starting_the_timer_needs_the_change_permission(self):
        for level in Restrict:
            for user in (self.colleague, self.reader):
                with (
                    self.subTest(level=level, user=user.username),
                    mock.patch.object(Customer.CrudKitSettings, "restricted_feed", level),
                ):
                    self.assertEqual(self.start(user, {"related_object": self.acme.id}).status_code, 403)
        self.assertEqual(self.start(self.colleague, {"related_object": self.ticket.id}).status_code, 201)
        self.assertEqual(self.start(self.hr, {"related_object": self.acme.id}).status_code, 201)

    def test_a_record_named_in_the_url_is_checked_too(self):
        customers = ContentType.objects.get_for_model(Customer).pk
        acme = {"related_content_type": customers, "related_object_id": self.acme.pk}
        self.assertEqual(self.start(self.reader, {}, **acme).status_code, 403)
        # The record in the body is the one that counts.
        self.assertEqual(self.start(self.reader, {"related_object": self.ticket.id}, **acme).status_code, 201)
        self.assertEqual(self.start(self.hr, {}, **acme).status_code, 201)

    def test_changing_a_work_log_needs_the_change_permission(self):
        self.api.force_authenticate(self.reader)
        patch = {"notes": "Edited"}
        self.assertEqual(self.api.patch(f"/api/v1/WLG/{self.work_log.pk}/", patch, format="json").status_code, 404)
        move = {"related_object": self.acme.id}
        url = f"/api/v1/WLG/{self.ticket_work_log.pk}/"
        self.assertEqual(self.api.patch(url, move, format="json").status_code, 403)
        self.assertEqual(self.api.patch(url, patch, format="json").status_code, 200)


class RestrictedFeedMetadataTests(RestrictedFeedTestCase):
    def flags(self, user, type_id="CUS"):
        self.api.force_authenticate(user)
        data = self.api.get(f"/api/v1/{type_id}/metadata/").data
        return data["can_view_feed"], data["can_add_notes"], data["feed_entries"]

    def test_metadata_tells_who_may_read_and_add(self):
        self.assertEqual(self.flags(self.colleague), (False, False, []))
        self.assertEqual(self.flags(self.reader), (True, False, []))
        self.assertEqual(self.flags(self.hr), (True, True, ["CAL"]))
        self.assertEqual(self.flags(self.admin), (True, True, ["CAL"]))
        self.assertEqual(self.flags(self.colleague, "TIC"), (True, True, []))
