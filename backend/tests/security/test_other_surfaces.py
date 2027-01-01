"""The other places that take or return a field: undo, related records, linked
records by name, dependent fields, agents, AI fields, imports, MCP and the assistant."""

from unittest.mock import patch

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from rest_framework.exceptions import ValidationError as DRFValidationError

from crudkit.audit import audit
from crudkit.dependencies import DependentField
from crudkit.field_access import Restrict
from crudkit.models import BaseCrudKitModel, ChangeLog
from crudkit.tasks import process_ai_fields
from crudkit_api import imports, records, services
from crudkit_api.metadata import build_instance_metadata, build_model_metadata, reverse_relations
from crudkit_assistant import background
from crudkit_assistant.models import Agent
from crudkit_assistant.proposals import create_proposal
from tests.security.base import SECRET, SecurityTestCase
from tests.support import grant
from tests.testapp.models import Customer, Deal, Ticket


class UndoTests(SecurityTestCase):
    def test_conflicts_keep_hidden_values_back(self):
        self.restrict_field(Customer, "status", Restrict.view)
        self.allow_field(self.alice, Customer, "status", "change")
        grant(self.mallory, Customer, "delete")
        response = self.api(self.mallory).post("/api/v1/CUS/", {"name": "New", "currency": "DKK"}, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        record = Customer.objects.get(name="New")
        change_set = ChangeLog.objects.get(
            related_object_id=record.pk, related_content_type=ContentType.objects.get_for_model(Customer)
        ).change_set
        self.api(self.alice).patch(f"/api/v1/CUS/{record.pk}/", {"status": "churned"}, format="json")

        refused = self.api(self.mallory).post(f"/api/v1/changesets/{change_set}/revert/", {}, format="json")
        self.assertEqual(refused.status_code, 409)
        self.assertEqual(len(refused.data["conflicts"]), 1)
        self.assertNotIn("churned", str(refused.data))
        self.assertNotIn("status", str(refused.data))

        shown = services.revert_change_set(change_set, self.admin)
        self.assertEqual(shown["conflicts"][0]["current"], "churned")

    def test_undo_may_not_write_a_restricted_field(self):
        with audit("ui", user=self.admin) as context:
            services.patch_fields(self.acme, {"email": "x@x.test"}, self.admin)
        response = self.api(self.mallory).post(f"/api/v1/changesets/{context.change_set}/revert/", {}, format="json")
        self.assertEqual(response.status_code, 403)
        self.assertNotIn(SECRET, str(response.data))


class LinkedRecordTests(SecurityTestCase):
    def test_related_records_need_the_linking_field(self):
        self.assertIn("customer", [r.field.name for r in reverse_relations(Customer, self.mallory)])
        self.restrict_field(Ticket, "customer", Restrict.view)
        for user, expected in ((self.mallory, False), (self.admin, True)):
            related = build_instance_metadata(self.acme, user)["related"]
            self.assertEqual(any(r["type"] == "TIC" for r in related), expected)

    def test_a_hidden_name_is_not_used_to_show_linked_records(self):
        self.restrict_field(Customer, "name", Restrict.view)
        with patch.object(Customer, "__str__", lambda self: f"Customer {self.pk}"):
            hidden = build_instance_metadata(self.ticket, self.mallory)["fields"]["customer"]
            shown = build_instance_metadata(self.ticket, self.admin)["fields"]["customer"]
        self.assertNotIn("Acme", str(hidden))
        self.assertNotIn("Globex", str(hidden))
        self.assertIn("Acme", str(shown["current"]))

    def test_linked_records_out_of_reach_are_not_named(self):
        self.hide_row(Customer, self.acme)
        self.assertNotIn("Acme", str(build_instance_metadata(self.ticket, self.mallory)["fields"]["customer"]))

    def test_imports_do_not_match_on_a_hidden_name(self):
        self.restrict_field(Customer, "name", Restrict.view)
        self.assertEqual(imports._related_id(Customer, "Acme", self.admin), self.acme.pk)
        for guess in ("Acme", "Nobody"):
            with self.assertRaisesMessage(ValueError, "by its ID"):
                imports._related_id(Customer, guess, self.mallory)


class DependentFieldTests(SecurityTestCase):
    def setUp(self):
        super().setUp()
        for user in (self.mallory, self.alice):
            grant(user, Deal, "view", "add", "change")
        self.deal = Deal.objects.create(name="Big", category="software", stage="lost", lost_reason="x", **self.audit)

    def errors(self, user, **values):
        response = self.api(user).patch(f"/api/v1/DEA/{self.deal.pk}/", values, format="json")
        self.assertEqual(response.status_code, 400, response.data)
        return str(response.data).lower()

    def test_errors_do_not_name_the_value_of_a_hidden_field(self):
        self.assertIn("software", self.errors(self.mallory, product="laptop"))
        self.restrict_field(Deal, "category", Restrict.view)
        self.restrict_field(Deal, "stage", Restrict.view)
        for values in ({"product": "laptop"}, {"lost_reason": ""}):
            error = self.errors(self.mallory, **values)
            for secret in ("software", "category", "stage", "lost is", "is lost"):
                self.assertNotIn(secret, error)
        self.assertIn("software", self.errors(self.admin, product="laptop"))

    def test_errors_of_other_writers_neither(self):
        self.restrict_field(Deal, "category", Restrict.view)
        with self.assertRaises(DRFValidationError) as raised:
            services.patch_fields(self.deal, {"product": "laptop"}, self.mallory)
        self.assertNotIn("oftware", str(raised.exception))

    def test_rules_on_restricted_fields_still_work(self):
        self.settings_of(Deal, dependent_fields={"product": DependentField(when={"stage": "won"})})
        Deal.objects.filter(pk=self.deal.pk).update(product="saas")
        self.restrict_field(Deal, "stage", Restrict.view)
        response = self.api(self.mallory).patch(f"/api/v1/DEA/{self.deal.pk}/", {"name": "B"}, format="json")
        self.assertEqual(response.status_code, 200)
        self.deal.refresh_from_db()
        self.assertEqual(self.deal.product, "")


class AgentTests(SecurityTestCase):
    def agent(self, user, **values):
        background.forget_record_agents()
        self.addCleanup(background.forget_record_agents)
        defaults = {"name": "A", "instructions": "x", "model_type": "CUS", "trigger": Agent.Trigger.RECORD_CHANGED}
        return Agent(**{**defaults, "created_by": user, "updated_by": user, **values})

    def change(self, **fields):
        with (
            patch.object(background, "_start") as start,
            self.captureOnCommitCallbacks(execute=True),
            audit("ui", user=self.admin),
        ):
            services.patch_fields(self.acme, fields, self.admin)
        return [call.args[2]["fields"] for call in start.call_args_list]

    def test_agents_may_not_watch_a_hidden_field(self):
        with self.assertRaises(ValidationError):
            self.agent(self.mallory, watch_fields=["email"]).clean()
        self.agent(self.alice, watch_fields=["email"]).clean()

    def test_agents_are_not_told_of_hidden_fields(self):
        self.agent(self.mallory, watch_fields=[]).save()
        self.assertEqual(self.change(email="b@b.test"), [])
        self.assertEqual(self.change(email="c@c.test", name="Acme 2"), [["name"]])

    def test_an_agent_stored_watching_a_hidden_field_does_not_start(self):
        self.agent(self.mallory, watch_fields=["email"]).save()
        self.assertEqual(self.change(email="b@b.test", name="Acme 2"), [])

    def test_agents_of_those_who_see_the_field_start(self):
        self.agent(self.alice, watch_fields=["email"]).save()
        self.assertEqual(self.change(email="b@b.test"), [["email"]])


class AIFieldTests(SecurityTestCase):
    def context_sent(self):
        with (
            patch("crudkit.tasks.close_old_connections"),
            patch.object(Ticket, "get_ai_context", BaseCrudKitModel.get_ai_context),
            patch("crudkit.tasks.process", return_value={}) as process,
        ):
            process_ai_fields("testapp", "Ticket", self.ticket.pk)
        return process.call_args.args[0]

    def test_ai_fields_are_written_without_restricted_fields(self):
        self.assertIn("Help", self.context_sent())
        self.restrict_field(Ticket, "subject", Restrict.edit)
        self.assertIn("Help", self.context_sent())
        self.restrict_field(Ticket, "subject", Restrict.view)
        self.assertNotIn("Help", self.context_sent())


class AlreadyCoveredTests(SecurityTestCase):
    """Surfaces that asked `field_access` all along."""

    def test_metadata(self):
        self.assertNotIn("email", build_model_metadata(Customer, self.mallory)["fields"])
        self.assertNotIn("email", build_instance_metadata(self.acme, self.mallory)["fields"])

    def test_records_lists_and_history(self):
        with audit("ui", user=self.admin):
            services.patch_fields(self.acme, {"email": "legal2@acme.test"}, self.admin)
        grant(self.mallory, ChangeLog, "view")
        api = self.api(self.mallory)
        for url in ("CUS/", f"CUS/{self.acme.pk}/", f"CUS/{self.acme.pk}/history/", "TIC/", f"TIC/{self.ticket.pk}/"):
            response = api.get(f"/api/v1/{url}")
            self.assertEqual(response.status_code, 200, url)
            self.assertNotIn(b"legal", response.content, url)

    def test_creating_with_the_field(self):
        response = self.api(self.mallory).post(
            "/api/v1/CUS/", {"name": "N", "currency": "DKK", "email": "x@x.test"}, format="json"
        )
        self.assertEqual(response.status_code, 400)

    def test_imports(self):
        self.assertNotIn("email", imports.importable_fields(Customer, self.mallory))

    def test_mcp_reads(self):
        self.assertNotIn(SECRET, str(records.get_record(self.mallory, self.acme.pk)))
        for call in (
            lambda: records.list_records(self.mallory, "CUS", fields=["email"]),
            lambda: records.list_records(self.mallory, "CUS", filters={"email": SECRET}),
            lambda: records.aggregate_records(self.mallory, "CUS", group_by=["email"]),
        ):
            with self.assertRaises((ValueError, PermissionDenied)):
                call()

    def test_mcp_and_assistant_writes(self):
        for call in (
            lambda: records.checked_fields(Customer, self.mallory, {"email": "x@x.test"}),
            lambda: create_proposal(
                self.mallory, Customer, self.acme, "patch", "x", {"fields": {"email": "x@x.test"}}
            ).apply(self.mallory),
        ):
            try:
                call()
            except (ValueError, PermissionDenied):
                pass
            self.acme.refresh_from_db()
            self.assertEqual(self.acme.email, SECRET)
