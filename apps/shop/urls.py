from django.urls import path

from . import views

app_name = "shop"

urlpatterns = [
    path("orders/", views.OrderListCreateView.as_view(), name="orders"),
]
