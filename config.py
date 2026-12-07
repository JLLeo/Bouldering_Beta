"""Models and settings shared by every agent.

Every Gemini call goes to Vertex AI. Locally, GOOGLE_CLOUD_PROJECT comes from the environment or a .env
file; on Cloud Run, google.auth finds the project from the metadata server.
"""

import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

import litellm  # noqa: E402
from agents import ModelSettings, set_tracing_disabled  # noqa: E402
from agents.extensions.models.litellm_model import LitellmModel  # noqa: E402

# Traces upload to OpenAI by default, which needs an OpenAI key. We're on Gemini; hooks.py records our own.
set_tracing_disabled(True)

# LiteLLM's default aiohttp transport kept a dead pooled connection on Windows; every retry reused it and
# the call failed ("WinError 1236"). The httpx transport opens a fresh connection on retry.
litellm.disable_aiohttp_transport = True

MODEL_NAME = os.environ.get("MODEL", "gemini-3.5-flash")
DETECT_MODEL_NAME = os.environ.get("DETECT_MODEL", MODEL_NAME)
SEARCH_MODEL_NAME = os.environ.get("SEARCH_MODEL", MODEL_NAME)
VERTEX_LOCATION = os.environ.get("VERTEX_LOCATION", "global")


@lru_cache(maxsize=1)
def project_id() -> str:
    """The GCP project for Vertex AI: the env var if set, else whatever google.auth finds."""
    if project := os.environ.get("GOOGLE_CLOUD_PROJECT"):
        return project
    import google.auth

    _, project = google.auth.default()
    if not project:
        raise RuntimeError("Set GOOGLE_CLOUD_PROJECT: no Google Cloud project found for Vertex AI.")
    return project


def model(name: str = MODEL_NAME) -> LitellmModel:
    # LiteLLM routes calls to Gemini on Vertex AI. api_key is unused: Vertex uses Google credentials.
    return LitellmModel(model=f"vertex_ai/{name}", api_key="unused")


def settings(timeout: float = 75, **overrides) -> ModelSettings:
    """Model settings for Vertex AI.

    Now and then a Gemini call stalls: the same request that usually takes 3 s sits until the timeout, and
    the retry then returns at once. So each agent gets a timeout a little above its slowest normal call,
    and LiteLLM retries twice.
    """
    return ModelSettings(
        extra_args={
            "vertex_project": project_id(),
            "vertex_location": VERTEX_LOCATION,
            "timeout": timeout,
            "num_retries": 2,
        },
        **overrides,
    )
