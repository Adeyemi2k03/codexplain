"""
One error handler for the whole API, so every error has the same shape:
{"error": "...", "code": "...", "status_code": 400, "details": {...}}
"""

import structlog
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler

logger = structlog.get_logger(__name__)


def readable_message(data) -> str:
    """Turn DRF's error data into one sentence a person can read."""
    if isinstance(data, list):
        return str(data[0]) if data else "An error occurred."

    if not isinstance(data, dict) or not data:
        return str(data)

    if "detail" in data:
        return str(data["detail"])

    # validation errors are keyed by field, so just show the first one
    field, messages = next(iter(data.items()))
    message = messages[0] if isinstance(messages, list) and messages else messages

    if field == "non_field_errors":
        return str(message)
    return f"{field}: {message}"


def custom_exception_handler(exc: Exception, context: dict) -> Response | None:
    # let DRF deal with auth, throttling and validation first, then reshape it
    response = exception_handler(exc, context)

    view = context.get("view")
    request = context.get("request")

    logger.error(
        "api_exception",
        exc_type=type(exc).__name__,
        exc_message=str(exc),
        view=view.__class__.__name__ if view else None,
        method=request.method if request else None,
        path=request.path if request else None,
    )

    if response is not None:
        response.data = {
            "error": readable_message(response.data),
            "code": type(exc).__name__,
            "status_code": response.status_code,
        }

        # field-by-field errors, for forms
        if hasattr(exc, "detail") and isinstance(exc.detail, dict):
            response.data["details"] = exc.detail

        return response

    # anything DRF doesn't recognise is a bug on our side
    logger.critical(
        "unhandled_exception",
        exc_type=type(exc).__name__,
        exc_message=str(exc),
        exc_info=exc,
    )

    return Response(
        {
            "error": "An unexpected server error occurred.",
            "code": "InternalServerError",
            "status_code": 500,
        },
        status=status.HTTP_500_INTERNAL_SERVER_ERROR,
    )