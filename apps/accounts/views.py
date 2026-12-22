"""
Auth endpoints. Login, logout and password reset are where the website fires
the ``login``, ``logout`` and ``password_reset`` triggers.
"""

import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.utils import timezone
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from rest_framework import generics, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView

from apps.notifications.dispatcher import fire_trigger

from .serializers import (
    LoginSerializer,
    LogoutSerializer,
    PasswordResetConfirmSerializer,
    PasswordResetRequestSerializer,
    PushSubscriptionSerializer,
    RegisterSerializer,
    UserSerializer,
    tokens_for,
    validate_password_field,
)

User = get_user_model()
logger = logging.getLogger(__name__)


def event_time() -> str:
    return timezone.localtime().strftime("%d %b %Y, %H:%M")


def safe_fire(key: str, user, context: dict | None = None) -> None:
    """Notifications must never break auth: swallow and log anything unexpected."""
    try:
        fire_trigger(key, user, context or {})
    except Exception:  # noqa: BLE001
        logger.exception("trigger.error key=%s user=%s", key, user.pk)


class RegisterView(generics.CreateAPIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    serializer_class = RegisterSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        now = timezone.now()
        User.objects.filter(pk=user.pk).update(last_login=now, last_seen_at=now)
        user.refresh_from_db()
        return Response(
            {"user": UserSerializer(user).data, **tokens_for(user)},
            status=status.HTTP_201_CREATED,
        )


class LoginView(TokenObtainPairView):
    """POST {email, password} -> {user, access, refresh}. Fires ``login``."""

    serializer_class = LoginSerializer
    authentication_classes = []
    throttle_scope = "login"

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        try:
            serializer.is_valid(raise_exception=True)
        except TokenError as exc:
            raise InvalidToken(exc.args[0]) from exc

        user = serializer.user
        now = timezone.now()
        User.objects.filter(pk=user.pk).update(last_login=now, last_seen_at=now)
        user.last_login = user.last_seen_at = now

        safe_fire("login", user, {"event_time": event_time()})
        return Response({"user": UserSerializer(user).data, **serializer.validated_data})


class LogoutView(APIView):
    """
    POST {refresh} -> 204. Blacklists the refresh token and fires ``logout``.

    Idempotent: an already blacklisted/invalid token still returns 204 but does
    not fire again (double clicks must not send two goodbye messages).
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = LogoutSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            token = RefreshToken(serializer.validated_data["refresh"])
        except TokenError:
            return Response(status=status.HTTP_204_NO_CONTENT)

        if str(token.get("user_id")) != str(request.user.pk):
            return Response(status=status.HTTP_204_NO_CONTENT)

        token.blacklist()
        safe_fire("logout", request.user, {"event_time": event_time()})
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(generics.RetrieveUpdateAPIView):
    serializer_class = UserSerializer
    http_method_names = ["get", "patch", "options"]

    def get_object(self):
        return self.request.user


class PasswordResetRequestView(APIView):
    """POST {email} -> 202 always (no user enumeration). Fires ``password_reset``."""

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = "password_reset"

    def post(self, request):
        serializer = PasswordResetRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"].strip().lower()
        user = User.objects.filter(email__iexact=email, is_active=True).first()
        if user is not None:
            uid = urlsafe_base64_encode(force_bytes(user.pk))
            token = default_token_generator.make_token(user)
            reset_link = f"{settings.FRONTEND_URL}/reset-password?uid={uid}&token={token}"
            safe_fire("password_reset", user, {"reset_link": reset_link})
        return Response(
            {"detail": "If an account exists for this email, a reset link has been sent."},
            status=status.HTTP_202_ACCEPTED,
        )


class PasswordResetConfirmView(APIView):
    """POST {uid, token, new_password} -> 204. Logs the user out everywhere."""

    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        user = None
        try:
            pk = force_str(urlsafe_base64_decode(data["uid"]))
            user = User.objects.get(pk=pk, is_active=True)
        except (ValueError, TypeError, OverflowError, User.DoesNotExist):
            user = None
        if user is None or not default_token_generator.check_token(user, data["token"]):
            from rest_framework.exceptions import ValidationError

            raise ValidationError({"token": ["This reset link is invalid or has expired."]})

        validate_password_field(data["new_password"], user, field="new_password")
        user.set_password(data["new_password"])
        user.save(update_fields=["password"])

        for outstanding in OutstandingToken.objects.filter(user=user):
            BlacklistedToken.objects.get_or_create(token=outstanding)
        return Response(status=status.HTTP_204_NO_CONTENT)


class PushSubscriptionView(APIView):
    """POST {subscription_id} -> 204. Stores this browser's OneSignal subscription id."""

    def post(self, request):
        serializer = PushSubscriptionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        sub_id = serializer.validated_data["subscription_id"]
        User.objects.filter(pk=request.user.pk).update(push_subscription_id=sub_id)
        return Response(status=status.HTTP_204_NO_CONTENT)
