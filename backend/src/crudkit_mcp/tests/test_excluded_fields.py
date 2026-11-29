"""`CrudKitSettings.mcp_exclude_fields`: fields no MCP client gets, superusers' included."""

from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.checks import Error

from crudkit.audit import audit
from crudkit.checks import check_mcp_exclude_fields
from crudkit.models import ChangeLog
from crudkit_api import services
from crudkit_assistant.models import AssistantProposal
from crudkit_mcp.tests.test_mcp import MCPTestCase
from tests.testapp.models import Customer

SECRET = "ceo@acme.test"


class ExcludedFieldTests(MCPTestCase):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_superuser("admin", password="pw")
        with audit("ui", user=self.user):
            services.patch_fields(self.customer, {"email": SECRET}, self.user)
        patcher = patch.object(Customer.CrudKitSettings, "mcp_exclude_fields", ["email"], create=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, name, arguments, scope):
        """`name` with a token that may write directly, or only propose."""
        return self.call(name, arguments, scopes=("read", scope))

    def test_reads_leave_the_field_out(self):
        described = self.call("describe_types", {"type": "CUS"})
        for key in ("fields", "filters"):
            self.assertNotIn("email", described[key])
        self.assertNotIn("email", described["columns"])
        record = self.call("get_record", {"id": self.customer.pk})
        self.assertNotIn("email", record)
        self.assertNotIn(SECRET, str(record["changelog"]))
        self.assertNotIn("email", self.call("list_records", {"type": "CUS"})["results"][0])
        self.assertEqual(self.call("search", {"query": "ceo@acme"}), "No results found")

    def test_asking_for_the_field_is_refused(self):
        for arguments in (
            {"type": "CUS", "fields": ["email"]},
            {"type": "CUS", "filters": {"email": "ceo"}},
            {"type": "CUS", "order_by": "email"},
        ):
            with self.subTest(arguments):
                self.assertIn("error", self.call("list_records", arguments))
        self.assertIn("error", self.call("aggregate_records", {"type": "CUS", "group_by": ["email"]}))
        self.assertIn("error", self.call("get_record", {"id": self.customer.pk, "fields": ["email"]}))

    def test_writes_and_proposals_may_not_set_the_field(self):
        for scope in ("write", "propose"):
            with self.subTest(scope):
                update = {"id": self.customer.pk, "fields": {"email": "x@y.test"}}
                self.assertIn("error", self.write("update_record", update, scope))
                create = {"type": "CUS", "fields": {"name": "B", "email": "b@c.d"}}
                self.assertIn("error", self.write("create_record", create, scope))
                change_set = str(ChangeLog.objects.filter(field_changes__has_key="email").latest("pk").change_set)
                self.assertIn("error", self.write("undo", {"change_set": change_set}, scope))
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.email, SECRET)
        self.assertFalse(AssistantProposal.objects.exists())

    def test_the_app_still_shows_the_field(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(f"/api/v1/CUS/{self.customer.pk}/").json()["email"], SECRET)

    def test_unknown_names_are_reported(self):
        with patch.object(Customer.CrudKitSettings, "mcp_exclude_fields", ["cpr"]):
            errors = [error for error in check_mcp_exclude_fields(None) if error.obj is Customer]
        self.assertEqual([(type(e), e.id) for e in errors], [(Error, "crudkit.E006")])
