from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
    throttle_classes,
)
from rest_framework.response import Response

from apps.core.permissions import HasCronSecret
from apps.notifications.inactivity import run_inactivity_check


@api_view(["POST"])
@authentication_classes([])
@permission_classes([HasCronSecret])
@throttle_classes([])
def inactivity(request):
    """Called by the scheduler with ``X-Cron-Secret``. Also wakes a sleeping Render instance."""
    return Response(run_inactivity_check())
