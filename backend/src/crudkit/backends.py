"""Object permissions for Django's `user.has_perm(perm, obj)`.

Django's permission API takes an object, but `ModelBackend` answers nothing for
one, and nothing in Django filters lists by it; DRF and the admin do that with
`get_queryset`, which for CrudKit models is `CrudKitSettings.get_authorized_queryset`.
This backend answers `user.has_perm("<app>.<action>_<model>", obj)` from those
same rules, so code outside CrudKit (templates, the admin, a project's views)
asks the same question the API does:

    AUTHENTICATION_BACKENDS = [
        "django.contrib.auth.backends.ModelBackend",
        "crudkit.backends.ObjectPermissionBackend",
    ]
"""

from django.contrib.auth.backends import BaseBackend

from crudkit.authorization import has_object_permission
from crudkit.models import BaseCrudKitModel

ACTIONS = ("view", "add", "change", "delete")


class ObjectPermissionBackend(BaseBackend):
    """Answers only for a CrudKit record and a permission naming its own model;
    everything else is False here, so `ModelBackend` stays the source of model
    permissions (and `has_object_permission`'s own `user.has_perm(perm)`, without
    an object, never comes back here)."""

    def has_perm(self, user_obj, perm, obj=None):
        if not isinstance(obj, BaseCrudKitModel) or not getattr(user_obj, "is_active", False):
            return False
        app_label, _, codename = perm.partition(".")
        action, _, model_name = codename.partition("_")
        if action not in ACTIONS or (app_label, model_name) != (obj._meta.app_label, obj._meta.model_name):
            return False
        return has_object_permission(user_obj, obj, action)
