from django.conf import settings
from django.db import connection
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
    throttle_classes,
)
from rest_framework.permissions import AllowAny
from rest_framework.response import Response


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([])
def health(request):
    """Liveness + DB check. Used by Render's health check and the CD pipeline."""
    try:
        connection.ensure_connection()
        db_status = "ok"
    except Exception:  # noqa: BLE001 - report, don't crash
        db_status = "error"

    healthy = db_status == "ok"
    return Response(
        {
            "status": "ok" if healthy else "degraded",
            "db": db_status,
            "version": settings.APP_VERSION,
        },
        status=200 if healthy else 503,
    )
