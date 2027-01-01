"""Every endpoint that writes a record refuses the fields the person may not change."""

from crudkit.field_access import Restrict
from crudkit.models import ExternalObject
from tests.security.base import SECRET, SecurityTestCase
from tests.testapp.models import Customer, Topic


class EditRestrictedTests(SecurityTestCase):
    restrict = Restrict.edit

    def post(self, url, payload, user=None):
        return self.api(user or self.mallory).post(f"/api/v1/{url}", payload, format="json")

    def merge(self, user, **fields):
        payload = {"id": self.acme.pk, "merge": [self.acme.pk, self.globex.pk], **fields}
        return self.post(f"CUS/{self.acme.pk}/merge/", payload, user)

    def assertUntouched(self):
        for record, email in ((self.acme, SECRET), (self.globex, "a@globex.test")):
            record.refresh_from_db()
            self.assertEqual(record.email, email)
            self.assertFalse(record.deleted)

    def test_update(self):
        for method in ("patch", "put"):
            response = getattr(self.api(self.mallory), method)(
                f"/api/v1/CUS/{self.acme.pk}/", {"name": "Acme", "currency": "DKK", "email": "x@x.test"}, format="json"
            )
            self.assertEqual(response.status_code, 400)
        self.assertUntouched()

    def test_bulk_update(self):
        response = self.post(
            "CUS/bulk/", {"operation": "update", "ids": [self.acme.pk], "fields": {"email": "x@x.test"}}
        )
        self.assertEqual(response.status_code, 400)
        self.assertUntouched()

    def test_external_upsert(self):
        ExternalObject.objects.create(system_name="erp", system_id="1", related_object=self.acme, **self.audit)
        response = self.api(self.mallory).patch("/api/v1/CUS/external/erp/1/", {"email": "x@x.test"}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertUntouched()

    def test_merge(self):
        self.assertEqual(self.merge(self.mallory, email=self.globex.pk).status_code, 403)
        self.assertUntouched()

    def test_merge_without_the_field_or_with_the_permission(self):
        self.assertEqual(self.merge(self.alice, name=self.globex.pk, email=self.globex.pk).status_code, 200)
        self.acme.refresh_from_db()
        self.assertEqual((self.acme.name, self.acme.email), ("Globex", "a@globex.test"))
        other = Customer.objects.create(name="Other", email="o@o.test", **self.audit)
        payload = {"id": self.acme.pk, "merge": [self.acme.pk, other.pk], "name": other.pk}
        self.assertEqual(self.post(f"CUS/{self.acme.pk}/merge/", payload).status_code, 200)
        self.acme.refresh_from_db()
        self.assertEqual((self.acme.name, self.acme.email), ("Other", "a@globex.test"))

    def test_merge_only_takes_editable_fields_from_the_merged_records(self):
        Customer.objects.filter(pk=self.globex.pk).update(created_by=self.alice)
        for field in ("created_by", "created_by_id", "created_at", "deleted", "pk", "save", "nope", "ticket_set"):
            with self.subTest(field):
                self.assertEqual(self.merge(self.admin, **{field: self.globex.pk}).status_code, 400)
        self.assertEqual(self.merge(self.admin, name="CUS999999").status_code, 400)
        self.assertEqual(self.merge(self.admin, name=[self.globex.pk]).status_code, 400)
        self.assertUntouched()
        self.assertEqual(self.acme.created_by, self.admin)

    def test_reorder(self):
        self.restrict_field(Topic, "sort_order", Restrict.edit)
        other = Topic.objects.create(name="Other", **self.audit)
        payload = {"field": "sort_order", "ids": [self.topic.pk, other.pk]}
        self.assertEqual(self.post("TOP/reorder/", payload).status_code, 403)
        other.refresh_from_db()
        self.assertEqual(other.sort_order, 0)
        self.allow_field(self.mallory, Topic, "sort_order", "change")
        self.assertEqual(self.post("TOP/reorder/", payload).status_code, 204)

    def test_create_with_the_value_in_the_address(self):
        """`allowed_prefills` come from the query string, past the serializer."""
        response = self.post("CUS/?email=x@x.test", {"name": "New"})
        self.assertEqual(response.status_code, 201, response.data)
        self.assertIsNone(Customer.objects.get(pk=response.data["id"]).email)
        response = self.api(self.mallory).put(
            "/api/v1/CUS/external/erp/9/?email=x@x.test", {"name": "New", "currency": "DKK"}, format="json"
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertIsNone(Customer.objects.get(pk=response.data["id"]).email)
        response = self.post("CUS/?email=x@x.test", {"name": "New"}, self.alice)
        self.assertEqual(Customer.objects.get(pk=response.data["id"]).email, "x@x.test")


class ViewRestrictedTests(EditRestrictedTests):
    """Fields the person may not even see are refused the same way."""

    restrict = Restrict.view
