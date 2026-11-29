from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from crudkit.authorization import get_authorized_instance
from crudkit.models import parse_ck_id
from tests.support import grant
from tests.testapp.models import Customer, Topic


class GetAuthorizedInstanceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(username="admin", password="pw")
        self.customer = Customer.objects.create(name="Acme", created_by=self.user, updated_by=self.user)
        self.pk = parse_ck_id(self.customer.id)[1]

    def test_returns_instance(self):
        self.assertEqual(get_authorized_instance(self.user, "CUS", self.pk), self.customer)

    def test_skips_soft_deleted(self):
        Customer.objects.filter(pk=self.customer.pk).update(deleted=True)
        self.assertIsNone(get_authorized_instance(self.user, "CUS", self.pk))


BACKENDS = ["django.contrib.auth.backends.ModelBackend", "crudkit.backends.ObjectPermissionBackend"]


def only_acme(user, queryset, action):
    return queryset.filter(name="Acme")


@override_settings(AUTHENTICATION_BACKENDS=BACKENDS)
class ObjectPermissionBackendTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="person", password="pw")
        self.acme = Customer.objects.create(name="Acme", created_by=self.user, updated_by=self.user)
        self.globex = Customer.objects.create(name="Globex", created_by=self.user, updated_by=self.user)
        self.topic = Topic.objects.create(name="Billing", created_by=self.user, updated_by=self.user)
        grant(self.user, Customer, "view")
        grant(self.user, Topic, "view")

    def can(self, perm, obj, user=None):
        return User.objects.get(pk=(user or self.user).pk).has_perm(perm, obj)

    def test_rows_follow_the_row_rules(self):
        with mock.patch.object(Customer.CrudKitSettings, "get_authorized_queryset", only_acme, create=True):
            self.assertTrue(self.can("testapp.view_customer", self.acme))
            self.assertFalse(self.can("testapp.view_customer", self.globex))

    def test_a_type_without_row_rules_follows_the_model_permission(self):
        self.assertTrue(self.can("testapp.view_topic", self.topic))
        self.assertFalse(self.can("testapp.change_topic", self.topic))

    def test_owner_access_gives_the_rows_a_person_created(self):
        other = User.objects.create_user(username="other", password="pw")
        theirs = Customer.objects.create(name="Theirs", created_by=other, updated_by=other)
        with mock.patch.object(Customer.CrudKitSettings, "owner_access", True):
            self.assertTrue(self.can("testapp.change_customer", self.acme))
            self.assertFalse(self.can("testapp.change_customer", theirs))
            self.assertFalse(self.can("testapp.delete_customer", self.acme))

    def test_superusers_may_do_anything(self):
        admin = User.objects.create_superuser(username="admin", password="pw")
        with mock.patch.object(Customer.CrudKitSettings, "get_authorized_queryset", only_acme, create=True):
            self.assertTrue(self.can("testapp.delete_customer", self.globex, user=admin))

    def test_a_permission_that_does_not_name_the_records_model_is_false(self):
        for perm in ("testapp.view_topic", "crudkit.view_customer", "testapp.view_customer_email", "view_customer"):
            with self.subTest(perm):
                self.assertFalse(self.can(perm, self.acme))

    def test_without_a_record_model_permissions_answer_as_before(self):
        self.assertTrue(self.can("testapp.view_customer", None))
        self.assertFalse(self.can("testapp.change_customer", None))

    def test_inactive_people_may_do_nothing(self):
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        with mock.patch.object(Customer.CrudKitSettings, "owner_access", True):
            self.assertFalse(self.can("testapp.view_customer", self.acme))
