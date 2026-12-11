"""What CrudKit's own views may cost, see "Performance tests" in CONTRIBUTING.md.

uv run manage.py test tests.performance.checks --settings=tests.performance.settings
"""

from typing import ClassVar
from unittest import mock

from django.test import TestCase

from crudkit.utils import get_model_types
from crudkit_api.testing import Limit, PerformanceChecks
from tests.performance.models import ABOUT, RULED

# Types about other records that CrudKit reads through `about_viewable_records`.
ENTRIES = ["FEI", "CHG", "EXT", "WLG", *(model.TYPE_ID for model in ABOUT)]


class PerformanceTests(PerformanceChecks, TestCase):
    # Queries, then SELECTs in the largest one: what is measured, rounded up a
    # little. The seconds are many times what is measured.
    limits: ClassVar[dict[str, Limit]] = {
        "list": Limit(15, 4, 3),
        "detail": Limit(10, 4, 3),
        "metadata": Limit(3, 3, 3),
        "live update": Limit(5, 4, 3),
        "MCP list_records": Limit(5, 4, 3),
        "MCP get_record": Limit(15, 4, 3),
        # One condition for each type with row rules that entries are about.
        "feed": Limit(24, 55, 3),
        "running timer": Limit(13, 55, 3),
        "widgets": Limit(14, 55, 3),
        "search": Limit(115, 55, 5),
        **{f"detail {type_id}": Limit(21, 55, 3) for type_id in ENTRIES},
        **{f"MCP get_record {type_id}": Limit(22, 55, 3) for type_id in ENTRIES},
        # Rows about every type there is: one query for each, per link.
        **{f"list {type_id}": Limit(80, 55, 5) for type_id in [*ENTRIES, "JOB", "ASP", "AGR", "REM"]},
        **{f"MCP list_records {type_id}": Limit(55, 55, 5) for type_id in [*ENTRIES, "REM"]},
        "list FEI": Limit(135, 55, 5),
    }


class GrowthTests(PerformanceChecks, TestCase):
    """Views cost no more than in proportion to the number of record types."""

    VIEWS = (*(f"list {type_id}" for type_id in ENTRIES[:4]), "live update CHG", "feed", "running timer")

    def assert_linear(self, views, *steps: list):
        """Each of `steps`, more types than the one before, may add no more to `views` than the first did."""
        self.samples.make_all(1)
        left_out = {model.TYPE_ID for model in [*RULED, *ABOUT]}
        costs = []
        for step in steps:
            shown = {model.TYPE_ID for model in step}
            types = {key: model for key, model in get_model_types().items() if key not in left_out or key in shown}
            with (
                mock.patch("crudkit.authorization.get_model_types", lambda types=types: types),
                mock.patch("crudkit_api.views.get_model_types", lambda types=types: types),
            ):
                costs.append(self.measure_views(views))
            if len(costs) < 3:
                continue
            for view, person in costs[0]:
                for what, spare in (("queries", 1), ("selects", 1), ("characters", 300)):
                    amounts = [getattr(cost[view, person], what) for cost in costs]
                    with self.subTest(view=view, person=person, what=what):
                        self.assertLessEqual(amounts[-1] - amounts[-2], amounts[1] - amounts[0] + spare)

    def test_more_types_with_row_rules(self):
        self.assert_linear([*self.VIEWS, "search"], RULED[:1], RULED[:11], RULED[:21], RULED[:31])

    def test_more_types_about_other_records(self):
        # Not search: it lists every type, and so each of these.
        self.assert_linear(self.VIEWS, *(RULED + ABOUT[:number] for number in range(len(ABOUT) + 1)))

    test_performance = None  # PerformanceTests runs it
