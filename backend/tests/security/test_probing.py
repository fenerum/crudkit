"""Nobody can work out a value they may not see from what a list returns."""

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError

from crudkit.field_access import Restrict, for_ai
from crudkit.models import ChangeLog, FeedItem, View
from crudkit_api import records
from crudkit_api.services import patch_fields
from tests.security.base import SECRET, SecurityTestCase
from tests.support import grant
from tests.testapp.models import Comment, Customer, Deal, Ticket, Topic

# Lookups that answer a question about part of a value.
PARTIAL = ("startswith", "istartswith", "contains", "icontains", "endswith", "regex", "iregex", "gt", "lt", "in")


class SavedViewTests(SecurityTestCase):
    def save(self, user, filters, model="CUS", key="filters"):
        payload = {"model": model, "name": "oracle", "fields": ["id"], key: filters}
        return self.api(user).post("/api/v1/VIW/", payload, format="json")

    def open(self, user, view, **params):
        return self.api(user).get(f"/api/v1/{view.model}/", {"_view": view.pk, **params})

    def assertRefused(self, model, *filter_, user=None):
        """`filter_` can't be saved, and opening a view that already has it is refused too."""
        user = user or self.mallory
        for key in ("filters", "badge_filters"):
            with self.subTest(filter_, key=key):
                self.assertEqual(self.save(user, [list(filter_)], model, key).status_code, 400)
                view = self.stored_view(user, model, **{key: [list(filter_)]})
                params = {"_badge": 1} if key == "badge_filters" else {}
                self.assertEqual(self.open(user, view, **params).status_code, 400)
                with self.assertRaises(ValueError):
                    if key == "filters":
                        records.list_records(User.objects.get(pk=user.pk), view=view.pk)
                    else:
                        raise ValueError  # records never apply badge filters

    def assertShows(self, view, *expected, user=None):
        response = self.open(user or self.mallory, view)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual({row["id"] for row in response.data["results"]}, {record.pk for record in expected})

    def test_a_hidden_field_cannot_be_filtered_on(self):
        for comparator in View.FILTER_COMPARATORS:
            self.assertRefused("CUS", "email", comparator, SECRET)
        for lookup in (*PARTIAL, "isnull"):
            self.assertRefused("CUS", f"email__{lookup}", "=", "legal@")

    def test_changing_the_filters_of_a_saved_view_is_checked_too(self):
        view = self.stored_view(self.mallory, filters=[])
        client = self.api(self.mallory)
        filters = [["email__startswith", "=", "legal@"]]
        self.assertEqual(client.patch(f"/api/v1/VIW/{view.pk}/", {"filters": filters}, format="json").status_code, 400)
        bulk = {"operation": "update", "ids": [view.pk], "fields": {"filters": filters}}
        response = client.post("/api/v1/VIW/bulk/", bulk, format="json")
        self.assertFalse(response.status_code == 200 and response.data["done"], response.data)
        view.refresh_from_db()
        self.assertEqual(view.filters, [])

    def test_password_hashes_cannot_be_filtered_on_by_anyone(self):
        for user in (self.mallory, self.admin):
            for path in ("created_by__password", "owner__password"):
                self.assertRefused("CUS", path, ">", "pbkdf2", user=user)
                for lookup in (*PARTIAL, "isnull"):
                    self.assertRefused("CUS", f"{path}__{lookup}", "=", "pbkdf2", user=user)
            self.assertRefused("TIC", "customer__owner__password__startswith", "=", "pbkdf2", user=user)

    def test_relations_out_of_crudkit_models_are_closed(self):
        for path in (
            "owner__groups__name",
            "owner__user_permissions__codename",
            "owner__logentry__object_repr",
            "owner__customer_created_by_set__email",
            "created_by__viw_created_by_set__name",
            "owner__is_superuser",
            "owner__last_login",
        ):
            self.assertRefused("CUS", path, "=", "x")

    def test_unknown_paths_and_lookups_are_refused(self):
        for path in (
            "name__regex",
            "name__iregex",
            "name__nope",
            "nope__name",
            "name__",
            "__name",
            "topic__",
            "topic__name__nope",
            "topic__icontains",
            "balance__startswith__gt",
            "feeditem_set__nope",
        ):
            self.assertRefused("CUS", path, "=", "1")
        self.assertRefused("CUS", "name__startswith", ">", "A")
        self.assertRefused("VIW", "filters__0__0", "=", "email")

    def test_a_field_hidden_on_a_linked_type_cannot_be_filtered_on(self):
        self.assertRefused("TIC", "customer__email__startswith", "=", "legal@")
        self.assertRefused("TIC", "customer__email", "=", SECRET)
        grant(self.mallory, Comment, "view")
        self.assertRefused("COM", "ticket__customer__email", "=", SECRET)
        # And through a relation that points the other way.
        self.assertRefused("TOP", "customer__email__startswith", "=", "legal@")

    def test_a_hidden_link_cannot_be_followed_from_either_end(self):
        self.restrict_field(Ticket, "customer", Restrict.view)
        self.assertRefused("TIC", "customer_id", "=", self.acme.pk)
        self.assertRefused("TIC", "customer__name", "=", "Acme")
        self.assertRefused("CUS", "ticket__subject", "=", "Help")
        self.assertRefused("CUS", "ticket", "=", self.ticket.pk)

    def test_a_type_the_person_may_not_view_cannot_be_reached(self):
        Deal.objects.create(name="Big", customer=self.acme, **self.audit)
        grant(self.mallory, Deal, "view")
        self.mallory.user_permissions.remove(*self.mallory.user_permissions.filter(codename="view_customer"))
        self.assertRefused("DEA", "customer__name__startswith", "=", "Ac")
        self.assertRefused("TOP", "customer__name__startswith", "=", "Ac")

    def test_linked_records_hidden_by_a_row_rule_never_match(self):
        self.hide_row(Customer, self.acme)
        everything = {self.ticket, self.other_ticket}
        for filters, expected in (
            ([["customer__name", "=", "Acme"]], set()),
            ([["customer__name", "=", "Globex"]], {self.other_ticket}),
            ([["customer__name__startswith", "=", "Ac"]], set()),
            ([["customer__name", ">=", "A"]], {self.other_ticket}),
            # "Not Acme" answers the same as "not anything else".
            ([["customer__name", "!=", "Acme"]], everything),
            ([["customer__name", "!=", "Nobody"]], everything),
        ):
            with self.subTest(filters):
                self.assertShows(self.stored_view(self.mallory, "TIC", filters=filters), *expected)

    def test_hidden_linked_records_do_not_show_through_a_visible_one(self):
        """With several linked records, the one that matches must be the visible one."""
        secret = Ticket.objects.create(subject="Merger", customer=self.acme, **self.audit)
        self.hide_row(Ticket, secret)
        for filters, expected in (
            ([["ticket__subject", "=", "Merger"]], []),
            ([["ticket__subject", "=", "Help"]], [self.acme]),
            ([["ticket__subject", "!=", "Merger"]], [self.acme, self.globex]),
            ([["ticket__subject", "!=", "Help"]], [self.globex]),
            ([["ticket", "=", secret.pk]], []),
        ):
            with self.subTest(filters):
                self.assertShows(self.stored_view(self.mallory, filters=filters), *expected)
        initech = Customer.objects.create(name="Initech", **self.audit)
        Ticket.objects.filter(pk=secret.pk).update(customer=initech)
        # A customer whose only ticket is hidden looks like one without tickets.
        self.assertShows(self.stored_view(self.mallory, filters=[["ticket__isnull", "=", True]]), initech)
        self.assertShows(
            self.stored_view(self.mallory, filters=[["ticket__isnull", "=", False]]), self.acme, self.globex
        )
        self.assertShows(
            self.stored_view(self.mallory, filters=[["ticket__isnull", "!=", True]]), self.acme, self.globex
        )

    def test_notes_on_a_restricted_activity_cannot_be_probed(self):
        FeedItem.objects.create(parent_object=self.acme, body="On sick leave", **self.audit)
        grant(self.mallory, FeedItem, "view")
        view = self.stored_view(self.mallory, filters=[["feeditem_set__body__contains", "=", "sick"]])
        self.assertShows(view, self.acme)
        self.settings_of(Customer, restricted_feed=Restrict.view)
        self.assertShows(view)

    def test_old_values_in_the_change_log_cannot_be_probed(self):
        patch_fields(self.acme, {"email": "new@acme.test"}, self.admin)
        grant(self.mallory, ChangeLog, "view")
        for lookup in ("contains", "icontains", "email__0__startswith", "has_key"):
            self.assertRefused("CHG", f"field_changes__{lookup}", "=", "legal@")
        self.assertRefused("CHG", "field_changes", "=", {"email": [SECRET, "new@acme.test"]})

    def test_a_view_shared_by_someone_who_may_see_the_field_still_opens(self):
        """Whoever shares a view decides what it lists: only its author can change the filters."""
        view = self.stored_view(self.alice, filters=[["email__startswith", "=", "legal@"]])
        self.assertShows(view, self.acme)
        client = self.api(self.mallory)
        response = client.patch(f"/api/v1/VIW/{view.pk}/", {"filters": []}, format="json")
        self.assertIn(response.status_code, (403, 404))
        linked = self.stored_view(self.alice, "TIC", filters=[["customer__email", "=", SECRET]])
        self.assertShows(linked, self.ticket)

    def test_an_author_who_lost_the_permission_takes_it_from_their_views(self):
        view = self.stored_view(self.alice, filters=[["email", "=", SECRET]])
        self.alice.user_permissions.remove(*self.alice.user_permissions.filter(codename="change_customer_email"))
        self.assertEqual(self.open(self.mallory, view).status_code, 400)
        self.assertEqual(self.open(self.admin, view).status_code, 200)

    def test_an_edit_by_someone_else_does_not_vouch_for_the_filters(self):
        view = self.stored_view(self.mallory, filters=[["email", "=", SECRET]])
        View.objects.filter(pk=view.pk).update(updated_by=self.admin)
        self.assertEqual(self.open(self.mallory, view).status_code, 400)

    def test_a_view_cannot_be_given_another_author(self):
        mine = self.stored_view(self.mallory, filters=[["email", "=", SECRET]])
        other = self.stored_view(self.admin)
        client = self.api(self.mallory)
        client.patch(f"/api/v1/VIW/{mine.pk}/", {"created_by": self.admin.pk}, format="json")
        client.post(
            f"/api/v1/VIW/{mine.pk}/merge/",
            {"id": mine.pk, "merge": [mine.pk, other.pk], "created_by": other.pk},
            format="json",
        )
        mine.refresh_from_db()
        self.assertEqual(mine.created_by, self.mallory)

    def test_ai_cannot_filter_on_fields_kept_from_it(self):
        self.settings_of(Customer, mcp_exclude_fields=["email"])
        view = self.stored_view(self.admin, filters=[["email", "=", SECRET]])
        with for_ai(), self.assertRaises(ValidationError):
            view.clean()

    def test_ordinary_filters_keep_working(self):
        grant(self.mallory, ChangeLog, "view")
        for model, filters in (
            ("CUS", [["name__icontains", "=", "ac"], ["topic__name", "=", "Billing"], ["topic__isnull", "=", False]]),
            ("CUS", [["owner__username", "=", "admin"], ["owner", "!=", None], ["created_by", "=", self.admin.pk]]),
            ("CUS", [["created_at__date", ">=", "2020-01-01"], ["created_at__year__gte", "=", 2020]]),
            ("CUS", [["name__in", "=", ["Acme", "Globex"]], ["balance", "=", None], ["id", "=", self.acme.pk]]),
            ("CUS", [["ticket__subject__startswith", "=", "He"], ["topic", "=", self.topic.pk]]),
            ("TIC", [["customer__topic__name", "!=", "Support"], ["customer__in", "=", [self.acme.pk]]]),
            ("CHG", [["related_content_type__model", "=", "customer"]]),
        ):
            with self.subTest(filters):
                response = self.save(self.mallory, filters, model)
                self.assertEqual(response.status_code, 201, response.data)
                opened = self.open(self.mallory, View.objects.get(pk=response.data["id"]))
                self.assertEqual(opened.status_code, 200, opened.data)
                if model != "CHG":
                    self.assertGreater(opened.data["count"], 0)

    def test_code_without_a_person_is_not_limited(self):
        view = self.stored_view(self.mallory, filters=[["email", "=", SECRET]])
        self.assertEqual(view.get_count(), 1)


class SortingTests(SecurityTestCase):
    """A sort order is as good as a comparison. Sorting by something hidden is ignored."""

    def setUp(self):
        super().setUp()
        # Sorted by what is hidden, these come out in the opposite order.
        self.alice_record = Customer.objects.create(
            name="Zeta", email="zzz@zeta.test", created_by=self.alice, updated_by=self.alice
        )
        User.objects.filter(pk=self.alice.pk).update(password="a")
        User.objects.filter(pk=self.admin.pk).update(password="b")

    def order(self, type_id, path, user=None):
        response = self.api(user or self.mallory).get(f"/api/v1/{type_id}/", {"_order_by": path})
        self.assertEqual(response.status_code, 200)
        return [row["id"] for row in response.data["results"]]

    def assertIgnored(self, type_id, path, user=None):
        with self.subTest(path):
            ascending, descending = self.order(type_id, path, user), self.order(type_id, f"-{path}", user)
            self.assertEqual(ascending, descending)

    def test_hidden_values_do_not_order_the_list(self):
        for path in ("email", "email__lower", "created_by__password", "owner__last_login", "ticket__customer__email"):
            self.assertIgnored("CUS", path)
        self.assertIgnored("TIC", "customer__email")
        self.assertIgnored("CUS", "created_by__password", self.admin)

    def test_hidden_links_do_not_order_the_list(self):
        self.restrict_field(Ticket, "customer", Restrict.view)
        for path in ("customer", "customer_id", "customer__name"):
            self.assertIgnored("TIC", path)

    def test_records_hidden_by_a_row_rule_do_not_order_the_list(self):
        self.hide_row(Customer, self.acme)
        self.assertIgnored("TIC", "customer__name")

    def test_old_values_do_not_order_the_change_log(self):
        for email in ("b@acme.test", "a@acme.test"):
            patch_fields(self.acme, {"email": email}, self.admin)
        grant(self.mallory, ChangeLog, "view")
        self.assertIgnored("CHG", "field_changes")

    def test_a_view_does_not_order_what_mcp_lists_by_a_hidden_field(self):
        mallory = User.objects.get(pk=self.mallory.pk)

        def listed(order_by):
            view = self.stored_view(self.alice, order_by=order_by)
            return [row["id"] for row in records.list_records(mallory, view=view.pk)["results"]]

        self.assertEqual(listed("email"), listed("-email"))
        self.assertNotEqual(listed("name"), listed("-name"))

    def test_visible_values_still_do(self):
        for type_id, path in (("CUS", "name"), ("CUS", "topic__name"), ("TIC", "customer__name"), ("CUS", "pk")):
            with self.subTest(path):
                self.assertNotEqual(self.order(type_id, path), self.order(type_id, f"-{path}"))


class QueryParameterTests(SecurityTestCase):
    def count(self, type_id, **params):
        response = self.api(self.mallory).get(f"/api/v1/{type_id}/", params)
        return response.data["count"] if response.status_code == 200 else response.status_code

    def test_hidden_fields_and_links_cannot_be_filtered_on(self):
        self.assertEqual(self.count("CUS", email=SECRET), 400)
        self.assertEqual(self.count("CUS", email__isnull="True"), 400)
        self.assertEqual(self.count("CUS", ticket=self.ticket.pk), 1)
        self.restrict_field(Ticket, "customer", Restrict.view)
        self.assertEqual(self.count("CUS", ticket=self.ticket.pk), 400)
        self.assertEqual(self.count("CUS", ticket__isnull="True"), 400)

    def test_linked_records_hidden_by_a_row_rule_never_match(self):
        self.hide_row(Ticket, self.ticket)
        self.assertEqual(self.count("CUS", ticket=self.ticket.pk), 0)
        self.assertEqual(self.count("CUS", ticket=self.other_ticket.pk), 1)
        self.assertEqual(self.count("CUS", ticket__isnull="True"), 1)

    def test_old_values_in_the_change_log_cannot_be_matched(self):
        patch_fields(self.acme, {"email": "new@acme.test"}, self.admin)
        grant(self.mallory, ChangeLog, "view")
        self.assertEqual(self.count("CHG", field_changes='{"email": ["legal@acme.test", "new@acme.test"]}'), 400)


class SearchTests(SecurityTestCase):
    def setUp(self):
        super().setUp()
        self.settings_of(Ticket, search_fields=["subject", "customer__email", "customer__name"])

    def found(self, text):
        response = self.api(self.mallory).get("/api/v1/TIC/", {"_q": text})
        listed = {row["id"] for row in response.data["results"]}
        palette = self.api(self.mallory).get("/api/v1/search/", {"q": f"TIC:{text}"})
        self.assertEqual({row["id"] for row in palette.data["results"]}, listed)
        return listed

    def test_hidden_fields_of_linked_records_are_not_searched(self):
        self.assertEqual(self.found("legal@"), set())
        self.assertEqual(self.found("Acme"), {self.ticket.pk})

    def test_linked_types_the_person_may_not_view_are_not_searched(self):
        self.mallory.user_permissions.remove(*self.mallory.user_permissions.filter(codename="view_customer"))
        self.assertEqual(self.found("Acme"), set())
        self.assertEqual(self.found("Help"), {self.ticket.pk})

    def test_linked_records_hidden_by_a_row_rule_are_not_searched(self):
        self.hide_row(Customer, self.acme)
        self.assertEqual(self.found("Acme"), set())
        self.assertEqual(self.found("Globex"), {self.other_ticket.pk})

    def test_search_fields_a_project_declares_through_django_models_still_work(self):
        self.settings_of(Customer, search_fields=["owner__groups__name", "owner__username"])
        found = self.api(self.mallory).get("/api/v1/CUS/", {"_q": "admin"})
        self.assertEqual([row["id"] for row in found.data["results"]], [self.acme.pk])


class PrefillProbeTests(SecurityTestCase):
    def test_a_prefill_cannot_reach_a_record_the_person_may_not_view(self):
        self.hide_row(Topic, self.topic)
        client = self.api(self.mallory)
        self.assertEqual(client.get("/api/v1/CUS/initial/", {"topic": self.topic.pk}).data["fields"]["topic"], None)
        response = client.post(f"/api/v1/CUS/?topic={self.topic.pk}", {"name": "Mine"}, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertIsNone(Customer.objects.get(pk=response.data["id"]).topic)
