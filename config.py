"""Models and settings shared by every agent.

Every Gemini call goes to Vertex AI. Locally, GOOGLE_CLOUD_PROJECT comes from the environment or a .env
file; on Cloud Run, google.auth finds the project from the metadata server.
"""

import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

from agents import ModelSettings, set_tracing_disabled  # noqa: E402
from agents.extensions.models.litellm_model import LitellmModel  # noqa: E402

# Traces upload to OpenAI by default, which needs an OpenAI key. We're on Gemini; hooks.py records our own.
set_tracing_disabled(True)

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


def settings(**overrides) -> ModelSettings:
    return ModelSettings(
        extra_args={
            "vertex_project": project_id(),
            "vertex_location": VERTEX_LOCATION,
            "timeout": 75,  # a stalled model call would hang the page; normal calls take under 45 s
            "num_retries": 2,
        },
        **overrides,
    )
