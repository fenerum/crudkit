"""The test project with many generated record types, for the performance checks."""

from tests.settings import *  # noqa: F403
from tests.settings import DATABASES, INSTALLED_APPS

INSTALLED_APPS = [*INSTALLED_APPS, "tests.performance"]
# The tables come straight from the models, so generated types need no migrations.
DATABASES = {"default": {**DATABASES["default"], "TEST": {"MIGRATE": False}}}
CRUDKIT_DASHBOARD_WIDGETS = "tests.performance.models.widgets"
