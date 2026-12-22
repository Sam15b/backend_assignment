from django.contrib import admin
from django.urls import include, path

admin.site.site_header = "StarClinch Notifications — Django admin"
admin.site.site_title = "StarClinch admin"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("apps.core.urls")),
]
