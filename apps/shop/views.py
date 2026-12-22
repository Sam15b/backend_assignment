from rest_framework import generics

from apps.notifications.dispatcher import fire_trigger

from .serializers import OrderSerializer


class OrderListCreateView(generics.ListCreateAPIView):
    """GET own orders · POST {item, amount} -> 201 order. Fires ``order_placed``."""

    serializer_class = OrderSerializer

    def get_queryset(self):
        return self.request.user.orders.all()

    def perform_create(self, serializer):
        order = serializer.save(user=self.request.user)
        fire_trigger(
            "order_placed",
            self.request.user,
            {"order_id": order.pk, "order_item": order.item, "order_total": order.total_label},
        )
