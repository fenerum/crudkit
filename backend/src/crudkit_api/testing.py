"""Performance checks for a project's own record types. Add one test class:

    from django.test import TestCase
    from crudkit_api.testing import PerformanceChecks

    class PerformanceTests(PerformanceChecks, TestCase):
        pass

It makes sample rows of every type, opens what people open all the time as two
ordinary people (superusers skip row rules), prints what each view cost, and
fails when one goes over its limit or takes more queries with more rows.

Queries are counted because they are the same on every machine. So are the
SELECTs in the largest one: a row rule can hide a thousand of them in a single
query. The time limit only catches what is slow anywhere.
"""

import datetime
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, ClassVar

from asgiref.sync import async_to_sync
from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.db import connection, models, transaction
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from crudkit.fields import ModelField
from crudkit.models import parse_ck_id
from crudkit.utils import generic_foreign_keys, get_model_types
from crudkit_api import records

ChangesConsumer: Any
try:
    from crudkit_api.consumers import ChangesConsumer
except ImportError:  # channels is only installed with the `realtime` extra
    ChangesConsumer = None


@dataclass(frozen=True)
class Limit:
    queries: int
    # In the largest query.
    selects: int
    seconds: float


@dataclass(frozen=True)
class Cost:
    queries: int
    # The SELECTs in the largest query, and its length.
    selects: int
    characters: int
    seconds: float


def measure(call: Callable[[], Any]) -> Cost:
    """What running `call` costs the database, and how long it takes."""
    # Not CaptureQueriesContext: the list view clears the log it reads.
    statements = [""]

    def record(execute, sql, params, many, context):
        statements.append(sql)
        return execute(sql, params, many, context)

    with connection.execute_wrapper(record):
        started = time.perf_counter()
        call()
        seconds = time.perf_counter() - started
    largest = max(statements, key=len)
    selects = max(len(re.findall(r"\bSELECT\b", sql)) for sql in statements)
    return Cost(len(statements) - 1, selects, len(largest), seconds)


class SampleRows:
    """Rows of any model, with made-up values for the fields it requires. Each
    round adds a row of every record type; of a type with a generic foreign key,
    one about every record type.

    They are inserted with `bulk_create`, so no `save()` or signal of the
    project runs. `values` gives field values by model label, for what can't be
    made up: `{"crm.Task": {"priority": 1}}`; `people` create the rows in turn."""

    def __init__(self, people: list, values: dict[str, dict]):
        self.users = people
        self.values = values
        self.skipped: dict[str, str] = {}
        self.pks: dict[type[models.Model], list[list[int]]] = {}  # per round
        # Rows about other rows need those first, so there is a starting round
        # per person. The rows of later rounds are about one of its rows.
        self._starting = len(people)
        self._making: list[type[models.Model]] = []
        self._number = 0

    def make_all(self, rounds: int) -> None:
        """`rounds` rounds by each person."""
        # Types that are about others last, so that there is something to be about.
        types = sorted(get_model_types().values(), key=lambda model: bool(generic_foreign_keys(model)))
        for amount in (self._starting, self._starting * (1 + rounds)):
            for model in types:
                if model._meta.label in self.skipped:
                    continue
                try:
                    with transaction.atomic():
                        self.make(model, amount)
                except Exception as error:  # whatever a project's model may refuse
                    self.skipped[model._meta.label] = f"{type(error).__name__}: {error}".splitlines()[0]

    def make(self, model, amount: int) -> list[list[int]]:
        made = self.pks.get(model, [])
        if len(made) >= amount:
            return made
        if model in self._making:
            raise ValueError(f"{model._meta.label} requires itself")
        self._making.append(model)
        try:
            for index in range(len(made), amount):
                rows = model._base_manager.bulk_create(self._rows(model, index))
                made = [*made, [_pk_number(row.pk) for row in rows]]
        finally:
            self._making.pop()
        self.pks[model] = made
        return made

    def _rows(self, model, index: int) -> list[models.Model]:
        links = generic_foreign_keys(model)
        if not links:
            return [model(**self._values(model, index))]
        targets = [target for target in get_model_types().values() if self.pks.get(target)]
        rows = []
        for target in targets[:1] if index < self._starting else targets:
            row = model(**self._values(model, index))
            for link in links:
                setattr(row, f"{link.ct_field}_id", ContentType.objects.get_for_model(target).pk)
                setattr(row, link.fk_field, self.pks[target][index % self._starting][0])
            rows.append(row)
        return rows

    def _values(self, model, index: int) -> dict[str, Any]:
        values = dict(self.values.get(model._meta.label, {}))
        for field in model._meta.concrete_fields:
            if field.name in values or field.primary_key:
                continue
            if field.is_relation:
                key = self._related(field, index)
                if key is not None:
                    values[field.attname] = key
            elif field.unique or not (field.null or field.has_default() or (field.blank and field.get_default() == "")):
                values[field.name] = _value(field, self._next())
        return values

    def _related(self, field, index: int):
        related = field.related_model
        if issubclass(related, ContentType):  # set along with the generic foreign key
            return None
        if issubclass(related, get_user_model()):
            if field.null:
                return None
            while field.unique and index >= len(self.users):
                self.users.append(get_user_model().objects.create_user(username=f"sample-{self._next()}"))
            return self.users[index % (len(self.users) if field.unique else self._starting)].pk
        try:
            return self.make(related, index + 1)[index][0]
        except ValueError:
            if field.null:
                return None
            raise

    def _next(self) -> int:
        self._number += 1
        return self._number


def _pk_number(pk) -> int:
    return parse_ck_id(pk)[1] if isinstance(pk, str) else pk


def _value(field, number: int):
    """A value for a field that requires one; `number` makes it unique."""
    if isinstance(field, ModelField):
        return next(iter(get_model_types()))
    if field.choices:
        return field.flatchoices[0][0]
    text = f"sample {number}"
    if field.max_length and len(text) > field.max_length:
        text = str(number)[-field.max_length :]
    values = {
        "BooleanField": False,
        "CharField": text,
        "TextField": text,
        "SlugField": f"sample-{number}",
        "DateField": datetime.date(2026, 1, 1) + datetime.timedelta(days=number),
        "DateTimeField": timezone.now(),
        "TimeField": datetime.time(),
        "DurationField": datetime.timedelta(hours=1),
        "DecimalField": Decimal(number % 10),
        "FloatField": float(number),
        "UUIDField": uuid.uuid4(),
        "JSONField": {},
        "BinaryField": b"",
        "FileField": "sample.txt",
        "GenericIPAddressField": "127.0.0.1",
    }
    return values.get(field.get_internal_type(), number)


class PerformanceChecks:
    """See the module's docstring. Mix it into a `TestCase`."""

    # What a view may cost, by its name ("list CHG") or kind ("list"), when that
    # is not what `default_limit` says.
    limits: ClassVar[dict[str, Limit]] = {}
    # How many rounds of sample rows by each person to measure with. The second
    # may take no more queries than the first.
    rounds: ClassVar[tuple[int, int]] = (1, 3)
    # Views that may take that many more queries for the extra rows, by name or
    # kind. The labels of these name the record they are about, and it may be
    # one of them, whose label names what that is about.
    growth: ClassVar[dict[str, int]] = {f"list {type_id}": 20 for type_id in ("WLG", "JOB", "ASP", "AGR")}
    # Values for what can't be made up, see SampleRows.
    sample_values: ClassVar[dict[str, dict]] = {}

    @classmethod
    def setUpTestData(cls):
        cls.people = cls.make_people()
        values = {"crudkit.WorkLog": {"end_at": timezone.now()}, **cls.sample_values}
        cls.samples = SampleRows(list(cls.people.values()), values)

    @classmethod
    def make_people(cls) -> dict[str, Any]:
        """Who looks, by what the table calls them. Never superusers: they skip row rules."""
        create = get_user_model().objects.create_user
        everything = create(username="performance-everything")
        everything.user_permissions.set(Permission.objects.all())
        # Only the standard permissions, so row rules decide what they see. A
        # type with owner access needs none to see one's own rows.
        own_rows = create(username="performance-own-rows")
        for model in get_model_types().values():
            if not getattr(model.CrudKitSettings, "owner_access", False):
                names = [f"{action}_{model._meta.model_name}" for action in ("view", "add", "change", "delete")]
                own_rows.user_permissions.add(
                    *Permission.objects.filter(content_type__app_label=model._meta.app_label, codename__in=names)
                )
        return {"every permission": everything, "own rows": own_rows}

    @staticmethod
    def default_limit() -> Limit:
        """Generous, but in proportion to the number of types: a view may look
        at each of them a few times, never at each for each other one."""
        types = len(get_model_types())
        return Limit(queries=30 + 5 * types, selects=30 + 4 * types, seconds=5)

    def views(self) -> dict[str, Callable[[Any, int], Any]]:
        """What to measure, by name: `view(user, index)`, where `index` is the
        person's place in `people`, and so of a row they created. Override it
        to add a project's own: `{**super().views(), "report": ...}`."""
        types = get_model_types()
        first = next(type_id for type_id, model in types.items() if self.samples.pks.get(model))
        views: dict[str, Callable[[Any, int], Any]] = {
            # What the web app asks on every page.
            "running timer": lambda user, _: self.get(
                user, "WLG", "list", {"created_by": user.pk, "end_at__isnull": "True"}
            ),
            "feed": lambda user, index: self.get(
                user, "FEI", "list", {"parent_object": f"{first}{self.row(types[first], index)}"}
            ),
            "search": lambda user, _: self.get(user, "search", "list", {"q": "sample"}),
            "widgets": lambda user, _: self.get(user, "widgets", "list"),
        }
        for type_id, model in types.items():
            for kind, view in self._type_views(type_id).items():
                # Bound to this iteration's values.
                views[f"{kind} {type_id}"] = lambda user, index, view=view, model=model: view(
                    user, self.row(model, index)
                )
        return views

    def _type_views(self, type_id: str) -> dict[str, Callable[[Any, int], Any]]:
        views: dict[str, Callable[[Any, int], Any]] = {
            "list": lambda user, pk: self.get(user, type_id, "list", {"page_size": 1000}),
            "detail": lambda user, pk: self.get(user, type_id, "retrieve", pk=pk),
            "metadata": lambda user, pk: self.get(user, type_id, "metadata"),
        }
        if ChangesConsumer is not None:
            views["live update"] = lambda user, pk: self.live_update(user, type_id, pk)
        if apps.is_installed("crudkit_mcp"):
            views["MCP list_records"] = lambda user, pk: self.mcp(user, type_id, "list_records", {"type": type_id})
            views["MCP get_record"] = lambda user, pk: self.mcp(user, type_id, "get_record", {"id": f"{type_id}{pk}"})
        return views

    def row(self, model, index: int) -> int:
        """The pk of a sample row the person at `index` created, or 0."""
        rounds = self.samples.pks.get(model)
        return rounds[index][0] if rounds else 0

    def get(self, user, prefix: str, action: str, params: dict | None = None, **kwargs):
        # Here, as the URLs need every app to be loaded.
        from crudkit_api.urls import router

        viewset = next(viewset for name, viewset, _ in router.registry if name == prefix)
        request = APIRequestFactory().get("/", params or {})
        force_authenticate(request, user)
        response = viewset.as_view({"get": action})(request, **kwargs).render()
        # A row rule may hide the row: refusing costs too.
        assert response.status_code in (200, 403, 404), (response.status_code, response.data)

    def mcp(self, user, type_id: str, tool: str, arguments: dict):
        from crudkit_mcp.server import MCPServer  # an optional app

        if get_model_types()[type_id] in records.visible_models(user):
            params = {"name": tool, "arguments": arguments}
            MCPServer(user, ["read"]).handle_message(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
            )

    def live_update(self, user, type_id: str, pk: int):
        consumer = ChangesConsumer()
        consumer.user = user
        async_to_sync(consumer._can_view_row)(type_id, pk)

    def measure_views(self, names=None) -> dict[tuple[str, str], Cost]:
        """What each view (of `names`, if given) costs each person. Fails if any
        is over its limit, at once if it is too slow: the others may be too."""
        ContentType.objects.get_for_models(*get_model_types().values())  # warm, as in production
        costs, problems = {}, []
        for index, (person, user) in enumerate(self.people.items()):
            for name, view in self.views().items():
                if names is not None and name not in names:
                    continue
                # As each request does: a person whose permissions aren't read yet.
                fresh = get_user_model().objects.get(pk=user.pk)
                cost = measure(lambda view=view, fresh=fresh, index=index: view(fresh, index))
                costs[name, person] = cost
                limit = _for_view(self.limits, name, self.default_limit())
                problems += [
                    f"{name} as {person}: {getattr(cost, what):.4g} {what}, over {getattr(limit, what)}"
                    for what in ("queries", "selects", "seconds")
                    if getattr(cost, what) > getattr(limit, what)
                ]
                assert cost.seconds <= limit.seconds, "\n" + "\n".join(problems)
        assert not problems, "\n".join([self.table(costs), "", *problems])
        return costs

    def test_performance(self):
        self.samples.make_all(self.rounds[0])
        few = self.measure_views()
        self.samples.make_all(self.rounds[1])
        many = self.measure_views()
        print(self.table(many))
        problems = []
        for (name, person), cost in many.items():
            extra = cost.queries - few[name, person].queries
            if extra > _for_view(self.growth, name, 0):
                problems.append(f"{name} as {person}: {extra} more queries with more rows")
        assert not problems, "\n" + "\n".join(problems)

    def table(self, costs: dict[tuple[str, str], Cost]) -> str:
        """The highest costs of each kind of view, and the type they were of."""
        kinds: dict[tuple[str, str], list[tuple[str, Cost]]] = {}
        for (name, person), cost in costs.items():
            kind, type_id = _split(name)
            kinds.setdefault((kind, person), []).append((type_id, cost))

        def highest(of, what):
            type_id, cost = max(of, key=lambda pair: getattr(pair[1], what))
            return f"{getattr(cost, what) * (1000 if what == 'seconds' else 1):.0f} {type_id:3}"

        columns = ("queries", "selects", "characters", "seconds")
        line = "{:17} {:17}" + " {:>12}" * len(columns)
        lines = [line.format("view", "person", "queries", "SELECTs", "SQL length", "ms")]
        for (kind, person), of in sorted(kinds.items()):
            lines.append(line.format(kind, person, *(highest(of, what) for what in columns)))
        lines += [f"No sample rows of {label}: {why}" for label, why in self.samples.skipped.items()]
        return "\n" + "\n".join(lines)


def _split(name: str) -> tuple[str, str]:
    """The kind of view, and the type: "list CHG" is the "list" of "CHG"."""
    kind, _, type_id = name.rpartition(" ")
    return (kind, type_id) if type_id in get_model_types() else (name, "")


def _for_view(values: dict[str, Any], name: str, default):
    kind, _ = _split(name)
    return values.get(name, values.get(kind, default))
