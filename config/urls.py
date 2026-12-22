from django.contrib import admin
from django.urls import include, path

from apps.accounts.views import PushSubscriptionView

admin.site.site_header = "StarClinch Notifications — Django admin"
admin.site.site_title = "StarClinch admin"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("apps.core.urls")),
    path("api/auth/", include("apps.accounts.urls")),
    path("api/admin/", include("apps.notifications.api.urls")),
    path("api/shop/", include("apps.shop.urls")),
    path("api/cron/", include("apps.notifications.api.cron_urls")),
    path("api/push/subscription/", PushSubscriptionView.as_view(), name="push-subscription"),
]
