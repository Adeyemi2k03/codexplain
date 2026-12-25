"""
HTTP layer for the explainer app.

Views only validate input, queue the work and return a response. Anything to do
with Groq or caching lives in tasks.py.
"""

import structlog
from django.conf import settings
from django.contrib.auth.models import User
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.authtoken.views import ObtainAuthToken
from rest_framework.decorators import action
from rest_framework.mixins import ListModelMixin, RetrieveModelMixin
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle, ScopedRateThrottle, UserRateThrottle
from rest_framework.views import APIView
from rest_framework.viewsets import GenericViewSet

from .models import ExplanationRequest
from .serializers import (
    ExplainRequestSerializer,
    ExplanationHistorySerializer,
    ExplanationResponseSerializer,
    RegisterSerializer,
    TaskStatusSerializer,
    UserSerializer,
)
from .tasks import compute_input_hash, explain_code_task

logger = structlog.get_logger(__name__)


# Auth

class RegisterView(APIView):
    """
    POST /api/auth/register/
    Creates an account and returns a token, so the user doesn't have to log in
    again straight after signing up.
    """
    permission_classes = [AllowAny]
    # No authentication here, so a stale token in the header can't make
    # sign-up fail with a 401.
    authentication_classes = []
    # Shares the "auth" rate (20 per hour) with login.
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    @extend_schema(
        request=RegisterSerializer,
        responses={201: UserSerializer},
        description="Register a new user account.",
    )
    def post(self, request) -> Response:
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user: User = serializer.save()

        token, _ = Token.objects.get_or_create(user=user)

        logger.info("user_registered", username=user.username, user_id=user.id)

        return Response(
            {
                "user": UserSerializer(user).data,
                "token": token.key,
            },
            status=status.HTTP_201_CREATED,
        )


class LoginView(ObtainAuthToken):
    """
    POST /api/auth/login/
    Checks the username and password and returns the user's token. DRF's
    ObtainAuthToken does the credential check, and this adds the user data.
    """
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    @extend_schema(
        description="Authenticate and receive an API token.",
        responses={200: {"type": "object", "properties": {
            "token": {"type": "string"},
            "user": {"type": "object"},
        }}},
    )
    def post(self, request, *args, **kwargs) -> Response:
        serializer = self.serializer_class(
            data=request.data,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]
        token, _ = Token.objects.get_or_create(user=user)

        logger.info("user_logged_in", username=user.username)

        return Response({
            "token": token.key,
            "user": UserSerializer(user).data,
        })


class LogoutView(APIView):
    """
    POST /api/auth/logout/
    Deletes the token, so it stops working on the next request.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request) -> Response:
        # filter() instead of request.user.auth_token, because someone logged in
        # through a session (e.g. the admin) may not have a token at all
        Token.objects.filter(user=request.user).delete()
        logger.info("user_logged_out", username=request.user.username)
        return Response({"message": "Successfully logged out."}, status=status.HTTP_200_OK)


class MeView(APIView):
    """GET /api/auth/me/ - the logged-in user's profile."""
    permission_classes = [IsAuthenticated]

    @extend_schema(responses={200: UserSerializer})
    def get(self, request) -> Response:
        return Response(UserSerializer(request.user).data)


# Health

class HealthView(APIView):
    permission_classes = [AllowAny]
    # uptime checks shouldn't get throttled
    throttle_classes = []

    def get(self, request) -> Response:
        return Response({
            "status": "healthy",
            "hasApiKey": bool(settings.GROQ_API_KEY),
            "model": settings.GROQ_MODEL,
            "provider": "Groq",
        })


# Explanations

class ExplanationViewSet(RetrieveModelMixin, ListModelMixin, GenericViewSet):
    """
    Submit code, poll for the result, and list your own history.

    There is no update or delete on purpose. Submitting and fetching by ID are
    open to everyone, but the history list needs a login.
    """

    # anything that isn't a UUID gets a 404 instead of crashing the lookup
    lookup_value_regex = r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}"

    def get_serializer_class(self):
        # the list only needs a summary of each item
        if self.action == "list":
            return ExplanationHistorySerializer
        return ExplanationResponseSerializer

    def retrieve(self, request, *args, **kwargs):
        # Not limited to the owner, so anonymous users can poll for their result.
        # Anyone who has the ID can read it.
        instance = get_object_or_404(ExplanationRequest, pk=kwargs["pk"])
        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    def get_queryset(self):
        # session_key holds the user id for logged-in users
        if self.request.user.is_authenticated:
            return ExplanationRequest.objects.filter(
                session_key=str(self.request.user.id)
            )
        session_key = self.request.session.session_key or ""
        return ExplanationRequest.objects.filter(session_key=session_key)

    def get_permissions(self):
        if self.action in ["explain", "retrieve"]:
            return [AllowAny()]
        return [IsAuthenticated()]

    @extend_schema(
        request=ExplainRequestSerializer,
        responses={
            202: TaskStatusSerializer,
            400: OpenApiResponse(description="Validation error"),
            429: OpenApiResponse(description="Rate limit exceeded"),
        },
        description=(
            "Submit code for AI explanation. Returns a task_id immediately. "
            "Poll GET /api/explanations/{id}/ for the result."
        ),
    )
    @action(detail=False, methods=["post"], url_path="explain",
            throttle_classes=[AnonRateThrottle, UserRateThrottle])
    def explain(self, request) -> Response:
        """
        POST /api/explanations/explain/

        Saves the request and hands it to Celery. Replies with 202 because the
        explanation isn't ready yet.
        """
        serializer = ExplainRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        code = serializer.validated_data["code"]
        language = serializer.validated_data["language"]

        if request.user.is_authenticated:
            session_key = str(request.user.id)
        else:
            if not request.session.session_key:
                request.session.create()
            session_key = request.session.session_key

        explanation_request = ExplanationRequest.objects.create(
            code=code,
            language=language,
            input_hash=compute_input_hash(code, language),
            session_key=session_key,
            status=ExplanationRequest.Status.PENDING,
        )

        explain_code_task.delay(str(explanation_request.id))

        logger.info(
            "explain_request_dispatched",
            explanation_id=str(explanation_request.id),
            language=language,
            user=request.user.username if request.user.is_authenticated else "anon",
        )

        return Response(
            {
                "task_id": str(explanation_request.id),
                "status": ExplanationRequest.Status.PENDING,
                "message": "Explanation is being processed. Poll the task_id URL for results.",
            },
            status=status.HTTP_202_ACCEPTED,
        )
