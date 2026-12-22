from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

app_name = "notifications-admin"

router = DefaultRouter(trailing_slash=True)
router.include_root_view = False
router.register("triggers", views.TriggerViewSet, basename="trigger")
router.register("templates", views.TemplateViewSet, basename="template")

urlpatterns = [
    path("notification-matrix/", views.NotificationMatrixView.as_view(), name="matrix"),
    path("variables/", views.VariablesView.as_view(), name="variables"),
    path("", include(router.urls)),
]
