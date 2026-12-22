"""
Consistent API error format.

Every error response looks like::

    {"detail": "Human readable message", "code": "machine_code", "errors": {"field": ["msg"]}}
"""

from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.views import exception_handler


class Conflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The request conflicts with the current state."
    default_code = "conflict"


class ProviderError(APIException):
    """An external provider (Meta, Postmark, OneSignal) rejected or failed a call."""

    status_code = status.HTTP_502_BAD_GATEWAY
    default_detail = "The notification provider returned an error."
    default_code = "provider_error"


def _code_for(exc) -> str:
    detail = getattr(exc, "detail", None)
    code = getattr(detail, "code", None)
    return code or getattr(exc, "default_code", "error")


def api_exception_handler(exc, context):
    response = exception_handler(exc, context)
    if response is None:
        return None  # unhandled -> Django's 500 handling

    data = response.data
    if isinstance(exc, ValidationError):
        errors = data if isinstance(data, dict) else {"non_field_errors": data}
        response.data = {"detail": "Validation failed.", "code": "invalid", "errors": errors}
        return response

    if isinstance(data, dict):
        detail = data.get("detail", "Request failed.")
        code = data.get("code") or _code_for(exc)
    else:
        detail, code = data, _code_for(exc)
    response.data = {"detail": str(detail), "code": str(code), "errors": {}}
    return response
