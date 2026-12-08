from dataclasses import replace
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from crudkit.artifacts import ArtifactOperation, get_artifacts
from tests.testapp.artifacts import customer_tool


class ArtifactRegistryTests(SimpleTestCase):
    def test_empty_unless_configured(self):
        self.assertEqual(get_artifacts(), {})

    @override_settings(CRUDKIT_ARTIFACTS=["one", "two"])
    @patch("crudkit.artifacts.import_string", return_value=customer_tool)
    def test_duplicate_slugs_fail_closed(self, imported):
        with self.assertRaisesMessage(ImproperlyConfigured, "duplicate artifact slug"):
            get_artifacts()

    @override_settings(CRUDKIT_ARTIFACTS=["one"])
    def test_only_artifact_definitions_are_accepted(self):
        with patch("crudkit.artifacts.import_string", return_value=lambda: None):
            with self.assertRaisesMessage(ImproperlyConfigured, "Artifact instance"):
                get_artifacts()

    @override_settings(CRUDKIT_ARTIFACTS=["one"])
    def test_slugs_and_operation_names_cannot_be_paths(self):
        for definition in [
            replace(customer_tool, slug="../private"),
            replace(customer_tool, operations={"../private": ArtifactOperation("Invalid", lambda user, inputs: None)}),
        ]:
            with self.subTest(definition=definition):
                with patch("crudkit.artifacts.import_string", return_value=definition):
                    with self.assertRaises(ImproperlyConfigured):
                        get_artifacts()

    @override_settings(CRUDKIT_ARTIFACTS=["one"])
    def test_types_are_listed_not_spelled_out(self):
        for definition in [replace(customer_tool, record_types="CUS"), replace(customer_tool, create_types="CUS")]:
            with self.subTest(definition=definition):
                with patch("crudkit.artifacts.import_string", return_value=definition):
                    with self.assertRaisesMessage(ImproperlyConfigured, "tuple of TYPE_IDs"):
                        get_artifacts()
