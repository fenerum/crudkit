import json
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase
from rest_framework.request import Request
from rest_framework.test import APIClient, APIRequestFactory

from crudkit.fields import DEFAULT_CURRENCY
from crudkit.models import ChangeLog, ExchangeRate, ExternalObject, FeedItem, get_system_user
from crudkit_api.serializers import GenericSerializer, _nested_relation_field, get_serializer
from crudkit_api.views import GenericViewSet
from tests.support import grant
from tests.testapp.models import Customer, Ticket, Topic

ROWS = 200


class ListSerializationTest(TestCase):
    """The list endpoint reuses one serializer for all rows; its output must
    match serializing each row with a fresh serializer."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_superuser(username="testuser", password="testpass")
        audit = {"created_by": cls.user, "updated_by": cls.user}
        ExchangeRate.objects.create(currency="EUR", rate=Decimal("0.13"), **audit)
        topic = Topic.objects.create(name="Billing", **audit)
        for i in range(ROWS):
            # Alternate currencies so state leaking between rows would show up
            customer = Customer.objects.create(
                name=f"Customer {i}",
                topic=topic,
                owner=cls.user,
                balance=Decimal(i) + Decimal("0.5"),
                currency="EUR" if i % 2 else DEFAULT_CURRENCY,
                **audit,
            )
            Ticket.objects.create(subject=f"Ticket {i}", customer=customer, topic=topic, **audit)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _per_row_serialization(self, model):
        request = Request(APIRequestFactory().get("/"))
        request.user = self.user
        serializer_class = get_serializer(model)
        rows = [serializer_class(obj, context={"request": request}).data for obj in model.objects.order_by("id")]
        return json.loads(json.dumps(rows, default=str))

    def _list(self, type_id, rows=ROWS):
        response = self.client.get(f"/api/v1/{type_id}/?page_size={rows}&ordering=id")
        self.assertEqual(response.status_code, 200)
        return response.json()["results"]

    def test_ticket_list_matches_per_row_serialization(self):
        results = self._list("TIC")
        self.assertEqual(len(results), ROWS)
        self.assertEqual(results, self._per_row_serialization(Ticket))

        odd = results[1]
        self.assertTrue(odd["id"].startswith("TIC"))
        self.assertTrue(odd["customer"]["id"].startswith("CUS"))
        self.assertEqual(
            odd["customer"]["balance"],
            {
                "currency": "EUR",
                "amount": "1.50",
                "amount_default_currency": "11.54",
                "default_currency": DEFAULT_CURRENCY,
            },
        )
        self.assertEqual(results[2]["customer"]["balance"]["currency"], DEFAULT_CURRENCY)

    def test_customer_list_matches_per_row_serialization(self):
        results = self._list("CUS")
        self.assertEqual(results, self._per_row_serialization(Customer))
        self.assertEqual(results[1]["balance"]["currency"], "EUR")
        self.assertEqual(results[1]["balance"]["amount_default_currency"], "11.54")
        self.assertEqual(results[2]["balance"]["currency"], DEFAULT_CURRENCY)

    def test_unpaginated_list_matches_per_row_serialization(self):
        with mock.patch.object(GenericViewSet, "pagination_class", None):
            response = self.client.get("/api/v1/TIC/?ordering=id")
        self.assertEqual(response.json(), self._per_row_serialization(Ticket))

    def test_serializer_count_is_independent_of_row_count(self):
        def count_serializers(rows):
            with mock.patch.object(
                GenericSerializer, "__init__", autospec=True, side_effect=GenericSerializer.__init__
            ) as init:
                self.assertEqual(len(self._list("TIC", rows)), rows)
            return init.call_count

        self.assertEqual(count_serializers(ROWS), count_serializers(10))

    def test_nested_field_classes_are_cached(self):
        self.assertIs(_nested_relation_field(Customer, 1), _nested_relation_field(Customer, 1))


class GenericRelationListTest(TestCase):
    """FeedItem and ExternalObject are the targets of the generic relations
    every model inherits, so on those two the relation names resolve to the
    reverse descriptor. Listing them must not try to prefetch that."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_superuser(username="genericrelation", password="testpass")
        audit = {"created_by": cls.user, "updated_by": cls.user}
        cls.customer = Customer.objects.create(name="Acme", **audit)
        cls.feed_item = FeedItem.objects.create(parent_object=cls.customer, body="Called them", **audit)
        ExternalObject.objects.create(system_name="hubspot", system_id="123", related_object=cls.customer, **audit)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_feed_item_list_filtered_by_parent(self):
        response = self.client.get(f"/api/v1/FEI/?parent_object={self.customer.pk}")
        self.assertEqual(response.status_code, 200)
        results = response.json()["results"]
        self.assertEqual([row["id"] for row in results], [self.feed_item.pk])
        self.assertEqual(results[0]["parent_object"], self.customer.pk)

    def test_external_object_list(self):
        response = self.client.get("/api/v1/EXT/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["results"]), 1)


class ListQueriesTest(TestCase):
    """What rows link to is read for all of them at once."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username="person", password="pw")
        for model in (ChangeLog, Customer, Ticket):
            grant(cls.user, model, "view")
        cls.audit = {"created_by": cls.user, "updated_by": cls.user}
        cls.add_rows(2)

    @classmethod
    def add_rows(cls, number):
        for i in range(number):
            # Every other customer is out of the person's sight.
            owner = get_system_user() if i % 2 else cls.user
            customer = Customer.objects.create(name=f"Customer {i}", owner=owner, **cls.audit)
            ticket = Ticket.objects.create(subject=f"Ticket {i}", customer=customer, **cls.audit)
            for record in (customer, ticket):
                ChangeLog.objects.create(related_object=record, **cls.audit)

    def list(self, type_id):
        api = APIClient()
        api.force_authenticate(User.objects.get(pk=self.user.pk))
        queries = []

        def count(execute, sql, *args):
            queries.append(sql)
            return execute(sql, *args)

        with connection.execute_wrapper(count):
            response = api.get(f"/api/v1/{type_id}/", {"page_size": 1000})
        self.assertEqual(response.status_code, 200)
        return response.json()["results"], len(queries)

    def test_more_rows_take_no_more_queries(self):
        def own_customers(user, queryset, action):
            return queryset.filter(owner=user)

        with mock.patch.object(Customer.CrudKitSettings, "get_authorized_queryset", own_customers, create=True):
            before = {type_id: self.list(type_id)[1] for type_id in ("CHG", "TIC")}
            self.add_rows(10)
            for type_id in ("CHG", "TIC"):
                self.assertEqual(self.list(type_id)[1], before[type_id], type_id)

            # Right for each row, too.
            for row in self.list("CHG")[0]:
                self.assertEqual(row["related_object"], ChangeLog.objects.get(pk=row["id"]).related_object.pk)
            for row in self.list("TIC")[0]:
                customer = Customer.objects.get(pk=row["customer"]["id"])
                self.assertEqual("name" in row["customer"], customer.owner == self.user)

    def test_a_record_that_is_gone_is_no_link(self):
        ticket = Ticket.objects.first()
        ChangeLog.objects.filter(related_object_id=ticket.pk).delete()
        entry = ChangeLog.objects.create(related_object=ticket, **self.audit)
        ticket.delete()
        row = next(row for row in self.list("CHG")[0] if row["id"] == entry.pk)
        self.assertIsNone(row["related_object"])
