from django.urls import path

from . import cron

app_name = "cron"

urlpatterns = [
    path("inactivity/", cron.inactivity, name="inactivity"),
]
