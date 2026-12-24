"""
Celery task that explains a piece of code with Groq.

The view saves the request, hands it to this task and returns right away.
The frontend then polls GET /api/explanations/{id}/ until the status is
COMPLETED or FAILED.
"""

import hashlib
from datetime import datetime, timezone as tz

import groq
import structlog
from celery import shared_task
from django.conf import settings
from django.core.cache import cache
from groq import Groq

from .models import ExplanationRequest

logger = structlog.get_logger(__name__)

# Only these are worth retrying, because they usually clear up on their own.
# A bad API key or a bad request fails the same way every time, so retrying
# those just wastes time.
RETRYABLE_ERRORS = (
    groq.APIConnectionError,
    groq.RateLimitError,
    groq.InternalServerError,
)


def compute_input_hash(code: str, language: str) -> str:
    """Hash the language and code so identical input maps to the same cache key."""
    content = f"{language}::{code.strip()}"
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def get_cache_key(input_hash: str) -> str:
    return f"explanation:{input_hash}"


def mark_failed(explanation_id: str, message: str) -> None:
    # This message is shown to users through the polling endpoint, so keep it
    # friendly. The raw error goes to the logs instead, because Groq's error
    # text can include account details.
    ExplanationRequest.objects.filter(id=explanation_id).update(
        status=ExplanationRequest.Status.FAILED,
        error_message=message,
    )


@shared_task(
    bind=True,
    max_retries=2,
    name="explainer.tasks.explain_code",
)
def explain_code_task(self, explanation_id: str) -> dict:
    log = logger.bind(explanation_id=explanation_id)

    try:
        record = ExplanationRequest.objects.get(id=explanation_id)
        record.status = ExplanationRequest.Status.PROCESSING
        record.save(update_fields=["status"])

        log.info("task_started", language=record.language)

        # Check the cache here rather than in the view. If this task is retried,
        # an earlier attempt may already have stored the answer.
        cache_key = get_cache_key(record.input_hash)
        cached = cache.get(cache_key)

        if cached:
            log.info("cache_hit", cache_key=cache_key)
            record.explanation = cached["explanation"]
            record.tokens_used = cached.get("tokens_used")
            record.model_used = cached.get("model_used", settings.GROQ_MODEL)
            record.status = ExplanationRequest.Status.COMPLETED
            record.cache_hit = True
            record.completed_at = datetime.now(tz=tz.utc)
            record.save(update_fields=[
                "explanation", "tokens_used", "model_used",
                "status", "cache_hit", "completed_at",
            ])
            return {"status": "completed", "cache_hit": True}

        client = Groq(api_key=settings.GROQ_API_KEY)

        messages = [
            {
                "role": "system",
                                "content": (
                    "You are an expert software engineer and teacher. "
                    "Explain code clearly and accurately in markdown. "
                    "Match the length to the code. For a few lines, write a short "
                    "paragraph and a few bullets, under 150 words, with no headings. "
                    "For longer code, use the headings Overview, Step-by-step breakdown "
                    "and Key concepts, and stay under 500 words. "
                    "If the code is in a different language from the one stated, "
                    "say so in one sentence. "
                    "Do not use HTML tags such as <br>."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Explain this {record.language} code:\n\n"
                    f"```{record.language}\n{record.code.strip()}\n```"
                ),
            },
        ]

        log.info("calling_groq", model=settings.GROQ_MODEL)

        response = client.chat.completions.create(
            model=settings.GROQ_MODEL,
            messages=messages,
            temperature=0.3,
            max_tokens=settings.GROQ_MAX_TOKENS,
        )

        choice = response.choices[0]
        explanation = choice.message.content or ""
        # Table cells can't hold line breaks, so models sometimes write <br>.
        # react-markdown shows that as plain text, so swap it for a space.
        explanation = explanation.replace("<br>", " ").replace("<br/>", " ").replace("<br />", " ")
        tokens_used = response.usage.total_tokens if response.usage else None

        # don't cache empty or cut-off answers, or they keep coming back
        if explanation and choice.finish_reason != "length":
            cache.set(cache_key, {
                "explanation": explanation,
                "tokens_used": tokens_used,
                "model_used": settings.GROQ_MODEL,
            })
            log.info("cached_result", cache_key=cache_key, tokens=tokens_used)
        else:
            log.warning("result_not_cached", finish_reason=choice.finish_reason)

        record.explanation = explanation
        record.tokens_used = tokens_used
        record.model_used = settings.GROQ_MODEL
        record.status = ExplanationRequest.Status.COMPLETED
        record.cache_hit = False
        record.completed_at = datetime.now(tz=tz.utc)
        record.save(update_fields=[
            "explanation", "tokens_used", "model_used",
            "status", "cache_hit", "completed_at",
        ])

        log.info("task_completed", tokens=tokens_used)
        return {"status": "completed", "cache_hit": False, "tokens": tokens_used}

    except ExplanationRequest.DoesNotExist:
        log.error("request_not_found")
        return {"status": "failed", "error": "Request not found"}

    except RETRYABLE_ERRORS as exc:
        if self.request.retries < self.max_retries:
            log.warning("task_retrying", error=str(exc), exc_type=type(exc).__name__)
            # Wait a bit longer each time (5s, then 10s). That helps with
            # per-minute rate limits.
            raise self.retry(exc=exc, countdown=5 * (self.request.retries + 1))

        log.error("task_failed", error=str(exc), exc_type=type(exc).__name__)
        mark_failed(explanation_id, "The AI service is busy right now. Please try again in a minute.")
        return {"status": "failed", "error": type(exc).__name__}

    except Exception as exc:
        # Everything else (wrong key, bad request, a bug) won't fix itself,
        # so fail straight away instead of retrying.
        log.error("task_failed", error=str(exc), exc_type=type(exc).__name__)
        mark_failed(explanation_id, "Something went wrong while generating the explanation.")
        return {"status": "failed", "error": type(exc).__name__}