import uuid
from django.db import models


class ExplanationRequest(models.Model):
    """
    One submitted snippet and its result.

    A request starts as PENDING, the Celery task moves it to PROCESSING, and it
    ends as COMPLETED or FAILED while the client polls for it.
    """

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PROCESSING = "PROCESSING", "Processing"
        COMPLETED = "COMPLETED", "Completed"
        FAILED = "FAILED", "Failed"

    SUPPORTED_LANGUAGES = [
        ("javascript", "JavaScript"),
        ("typescript", "TypeScript"),
        ("python", "Python"),
        ("java", "Java"),
        ("go", "Go"),
        ("rust", "Rust"),
        ("c", "C"),
        ("cpp", "C++"),
        ("csharp", "C#"),
        ("php", "PHP"),
        ("ruby", "Ruby"),
        ("swift", "Swift"),
        ("kotlin", "Kotlin"),
        ("sql", "SQL"),
        ("bash", "Bash"),
        ("html", "HTML"),
        ("css", "CSS"),
    ]

    # UUIDs so people can't guess other IDs from their own
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # user id when logged in, otherwise the browser's session key
    session_key = models.CharField(max_length=40, blank=True, db_index=True)

    code = models.TextField()
    language = models.CharField(max_length=20, choices=SUPPORTED_LANGUAGES)
    # SHA-256 of language + code, also used in the cache key
    input_hash = models.CharField(max_length=64, db_index=True)

    explanation = models.TextField(blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    error_message = models.TextField(blank=True)

    tokens_used = models.PositiveIntegerField(null=True, blank=True)
    # True when the answer came from Redis instead of Groq
    cache_hit = models.BooleanField(default=False)
    model_used = models.CharField(max_length=50, blank=True)

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "explanation_requests"
        ordering = ["-created_at"]
        indexes = [
            # for a user's history, newest first
            models.Index(fields=["session_key", "-created_at"]),
            models.Index(fields=["input_hash", "status"]),
        ]

    def __str__(self) -> str:
        return f"{self.language} | {self.status} | {self.created_at:%Y-%m-%d %H:%M}"