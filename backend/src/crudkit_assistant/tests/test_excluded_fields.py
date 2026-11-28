"""`CrudKitSettings.mcp_exclude_fields` in the assistant and agents: the
fields never reach the model, whatever the person may see."""

import asyncio
import uuid
from contextlib import asynccontextmanager
from unittest.mock import patch

from asgiref.sync import async_to_sync
from django.contrib.auth.models import User
from django.test import TestCase
from pydantic_ai import RunContext, Tool
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel

from crudkit.audit import audit
from crudkit.field_access import hidden_fields
from crudkit.models import ChangeLog
from crudkit_api import services
from crudkit_assistant import tools
from crudkit_assistant.deps import AssistantDeps
from crudkit_assistant.models import AssistantProposal
from crudkit_assistant.proposals import create_proposal
from crudkit_assistant.runner import run_turn
from crudkit_assistant.screen import FormScreen, Screen, describe_screen
from tests.testapp.models import Comment, Customer, Ticket

SECRET = "ceo@acme.test"


class _Ctx:
    def __init__(self, deps):
        self.deps = deps


class AssistantExcludedFieldTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser("admin", password="pw")
        self.customer = Customer.objects.create(name="Acme", created_by=self.user, updated_by=self.user)
        with audit("ui", user=self.user) as context:
            services.patch_fields(self.customer, {"email": SECRET}, self.user)
        self.change_set = str(context.change_set)
        self.deps = AssistantDeps(
            user_id=self.user.pk, session_key="s", screen=Screen(route="detail", record_id=self.customer.pk)
        )
        self.deps._outbox = asyncio.Queue()  # type: ignore[attr-defined]
        patcher = patch.object(Customer.CrudKitSettings, "mcp_exclude_fields", ["email"], create=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_tool(self, tool, *args, **kwargs):
        return async_to_sync(tool)(_Ctx(self.deps), *args, **kwargs)

    def test_record_tools_leave_the_field_out(self):
        self.assertNotIn(SECRET, self.run_tool(tools.get_object))
        self.assertNotIn("email", self.run_tool(tools.describe_object)["fields"])
        self.assertNotIn(SECRET, str(self.run_tool(tools.get_changelog)))
        self.assertNotIn(SECRET, str(self.run_tool(tools.get_record, self.customer.pk)))

    def test_default_ai_context_leaves_the_field_out(self):
        self.customer.refresh_from_db()
        self.assertNotIn(SECRET, self.customer.default_ai_context())
        self.assertIn("Acme", self.customer.default_ai_context())

    def test_proposals_may_not_set_the_field(self):
        for result in (
            self.run_tool(tools.propose_patch, {"email": "x@y.test"}),
            self.run_tool(tools.propose_create, "CUS", {"name": "Beta", "email": "b@c.d"}),
            self.run_tool(tools.propose_revert, self.change_set),
        ):
            self.assertTrue(str(result).startswith("ERROR"), result)
        self.assertFalse(AssistantProposal.objects.exists())

    def test_an_approved_proposal_may_not_set_the_field(self):
        # Filed before the field was excluded, confirmed after.
        proposal = create_proposal(
            self.user, Customer, self.customer, "revert", "Undo", {"change_set": self.change_set}
        )
        proposal.apply(self.user)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.email, SECRET)
        self.assertFalse(ChangeLog.objects.filter(revert_of=uuid.UUID(self.change_set)).exists())

    def test_the_screen_leaves_typed_values_and_filters_out(self):
        form = FormScreen(type_id="CUS", values={"name": "Beta", "email": SECRET})
        block = describe_screen(self.user, Screen(route="create", type_id="CUS", form=form))
        self.assertNotIn(SECRET, block)
        self.assertIn("'name': 'Beta'", block)
        listed = describe_screen(self.user, Screen(route="list", type_id="CUS", filters={"email__icontains": "ceo"}))
        self.assertNotIn("ceo", listed)

    def test_a_turn_works_for_the_ai_throughout(self):
        seen = {}

        def peek(ctx: RunContext[AssistantDeps]) -> str:
            seen["hidden"] = hidden_fields(None, Customer)
            return "ok"

        def model_fn(messages, info):
            if isinstance(messages[-1].parts[-1], UserPromptPart):
                seen["prompt"] = messages[-1].parts[-1].content
                return ModelResponse(parts=[ToolCallPart(tool_name="peek", args={})])
            return ModelResponse(parts=[TextPart("Done.")])

        @asynccontextmanager
        async def fake_factory():
            yield FunctionModel(model_fn)

        self.deps.screen = Screen(
            route="create", type_id="CUS", form=FormScreen(type_id="CUS", values={"email": SECRET})
        )
        with (
            patch("tests.testapp.ai.create_model", fake_factory),
            patch.object(Customer.CrudKitSettings, "assistant_tools", [Tool(peek)], create=True),
        ):
            async_to_sync(run_turn)("Look", self.deps)
        self.assertEqual(seen["hidden"], {"email"})
        self.assertNotIn(SECRET, seen["prompt"])

    def test_related_records_leave_the_field_out(self):
        ticket = Ticket.objects.create(
            customer=self.customer, subject="Broken", created_by=self.user, updated_by=self.user
        )
        Comment.objects.create(ticket=ticket, body="Salary is 61000", created_by=self.user, updated_by=self.user)
        with patch.object(Comment.CrudKitSettings, "mcp_exclude_fields", ["body"], create=True):
            rows = self.run_tool(tools.get_related, "comment_set", id=ticket.pk)
        self.assertEqual(len(rows), 1)
        self.assertNotIn("61000", str(rows))
