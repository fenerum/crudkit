from django.urls import include, path
from rest_framework import routers
from rest_framework_simplejwt.views import TokenRefreshView

from crudkit.authorization import has_model_permission
from crudkit.utils import get_model_types
from crudkit_api.artifacts import ArtifactsViewSet
from crudkit_api.authentication import LoginView, UserProfileView
from crudkit_api.serializers import get_serializer
from crudkit_api.views import ChangeSetRevertView, GenericViewSet, SearchViewSet, WidgetsViewSet

# ViewSets define the view behavior.


class CrudKitAPIRootView(routers.APIRootView):
    """Router root that only advertises the models the user is allowed to view."""

    def get(self, request, *args, **kwargs):
        response = super().get(request, *args, **kwargs)
        models = get_model_types()
        response.data = {
            type_id: url
            for type_id, url in response.data.items()
            if type_id not in models or has_model_permission(request.user, models[type_id], "view")
        }
        return response


class CrudKitRouter(routers.DefaultRouter):
    APIRootView = CrudKitAPIRootView


# Routers provide an easy way of automatically determining the URL conf.
router = CrudKitRouter()
# router.register(r"users", UserViewSet)

for type_id, mdl in get_model_types().items():
    cls = get_serializer(mdl)

    router.register(
        r"%s" % type_id,
        type("%sViewSet" % mdl.__name__, (GenericViewSet,), {"queryset": mdl.objects.all(), "serializer_class": cls}),
        basename=mdl.__name__.lower(),
    )
router.register(r"search", SearchViewSet, basename="search")
router.register(r"widgets", WidgetsViewSet, basename="widgets")
router.register(r"artifacts", ArtifactsViewSet, basename="artifacts")


# Wire up our API using automatic URL routing.
# Additionally, we include login URLs for the browsable API.
urlpatterns = [
    path("", include(router.urls)),
    path("api-auth/", include("rest_framework.urls", namespace="rest_framework")),
    # JWT Authentication endpoints
    path("token/", LoginView.as_view(), name="token_obtain_pair"),
    path("token/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
    # User profile endpoint
    path("user/me/", UserProfileView.as_view(), name="user_profile"),
    path("changesets/<uuid:change_set>/revert/", ChangeSetRevertView.as_view(), name="changeset_revert"),
]
