"""
Serializers for the explainer app.

They check what the client sends us and decide what we send back.
"""

from django.contrib.auth.models import User
from rest_framework import serializers

from .models import ExplanationRequest


# ─── Auth ─────────────────────────────────────────────────────────────────────

class RegisterSerializer(serializers.ModelSerializer):
    # write_only means these are read from the request but never sent back,
    # so a password can't leak in a response.
    password = serializers.CharField(
        write_only=True,
        min_length=8,
        style={"input_type": "password"},
    )
    password_confirm = serializers.CharField(
        write_only=True,
        style={"input_type": "password"},
    )

    class Meta:
        model = User
        fields = ["id", "username", "email", "password", "password_confirm"]
        read_only_fields = ["id"]
        extra_kwargs = {
            "email": {"required": True},
        }

    def validate(self, attrs: dict) -> dict:
        if attrs["password"] != attrs["password_confirm"]:
            raise serializers.ValidationError({"password": "Passwords do not match."})
        return attrs

    def create(self, validated_data: dict) -> User:
        validated_data.pop("password_confirm")
        # create_user hashes the password. A plain User(...) would store it as text.
        return User.objects.create_user(
            username=validated_data["username"],
            email=validated_data["email"],
            password=validated_data["password"],
        )


class UserSerializer(serializers.ModelSerializer):
    """What we show about a logged-in user. No password or other private fields."""

    class Meta:
        model = User
        fields = ["id", "username", "email", "date_joined"]
        read_only_fields = fields


# ─── Explanations ─────────────────────────────────────────────────────────────

class ExplainRequestSerializer(serializers.Serializer):
    """
    What the client sends to /explain/: just the code and the language.

    This is a plain Serializer, not a ModelSerializer, so the client can't set
    server-side fields like input_hash, status or session_key.
    """

    # Every token costs money, so cap the input. 20,000 characters is roughly
    # 5,000 tokens.
    code = serializers.CharField(
        min_length=1,
        max_length=20_000,
        trim_whitespace=False,
        error_messages={
            "blank": "Code cannot be empty.",
            "max_length": "Code exceeds the maximum length of 20,000 characters.",
        },
    )
    language = serializers.ChoiceField(
        choices=[lang[0] for lang in ExplanationRequest.SUPPORTED_LANGUAGES],
        error_messages={
            "invalid_choice": "Unsupported language. See /api/schema/ for supported values.",
        },
    )


class ExplanationResponseSerializer(serializers.ModelSerializer):
    """
    The full result of one explanation, used when the frontend polls for it.

    Fields are listed by hand instead of using "__all__", so a column added to
    the model later doesn't show up in the API by accident.
    """

    class Meta:
        model = ExplanationRequest
        fields = [
            "id",
            "language",
            "explanation",
            "status",
            "error_message",  # the frontend shows this when status is FAILED
            "tokens_used",
            "cache_hit",
            "model_used",
            "created_at",
            "completed_at",
        ]
        read_only_fields = fields


class ExplanationHistorySerializer(serializers.ModelSerializer):
    """A short version for the history list, without the full code or explanation."""

    code_preview = serializers.SerializerMethodField()

    class Meta:
        model = ExplanationRequest
        fields = [
            "id",
            "language",
            "code_preview",
            "status",
            "cache_hit",
            "tokens_used",
            "created_at",
        ]

    def get_code_preview(self, obj: ExplanationRequest) -> str:
        return obj.code[:100] + ("..." if len(obj.code) > 100 else "")


class TaskStatusSerializer(serializers.Serializer):
    """
    What /explain/ returns straight away. The client keeps the task_id and
    polls /api/explanations/{id}/ until the status is COMPLETED or FAILED.
    """

    task_id = serializers.UUIDField()
    status = serializers.ChoiceField(choices=ExplanationRequest.Status.choices)
    message = serializers.CharField()