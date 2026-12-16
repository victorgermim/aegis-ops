"""Centralized configuration for AegisOps services."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # App
    app_env: str = "local"
    log_level: str = "INFO"
    api_host: str = "0.0.0.0"  # noqa: S104
    api_port: int = 8000
    worker_port: int = 8001

    # Auth & Guardrails
    api_ingest_key: str = "dev-ingest-key-change-me"
    api_approver_key: str = "dev-approver-key-change-me"
    api_webhook_hmac_secret: str = "dev-webhook-secret-change-me"  # noqa: S105
    api_rate_limit_per_minute: int = 60
    incident_max_duration_seconds: int = 240
    incident_max_llm_calls: int = 15
    incident_max_tokens: int = 32000
    incident_lease_seconds: int = 270
    prompt_version: str = "v1.0.0"

    # LLM Providers (never hardcode model IDs in business logic)
    llm_mode: Literal["replay", "live"] = "replay"
    llm_primary_provider: str = "google"
    google_genai_use_vertexai: bool = False
    google_api_key: str = ""
    google_cloud_location: str = "us-central1"
    gemini_model: str = "gemini-3.8-flash"
    gemini_embedding_model: str = "gemini-embedding-001"

    llm_fallback_provider: str = "azure_openai"
    azure_openai_base_url: str = ""
    azure_openai_api_key: str = ""
    azure_openai_deployment: str = "gpt-5.4-mini"

    # GCP / PubSub / GCS
    gcp_project_id: str = "aegis-ops-local"
    pubsub_emulator_host: str | None = "localhost:8085"
    pubsub_incidents_topic: str = "incidents-created"
    pubsub_incidents_subscription: str = "incidents-worker-sub"
    pubsub_approved_topic: str = "incident-approved"
    pubsub_approved_subscription: str = "incident-executor-sub"
    pubsub_dlq_topic: str = "incidents-dlq"
    gcs_bucket_name: str = "aegis-ops-artifacts-local"
    storage_emulator_host: str | None = "http://localhost:4443"

    # Databases
    database_url: str = "postgresql+asyncpg://aegis:aegis_dev_password@localhost:5433/aegis_ops"
    adk_session_schema: str = "adk"
    redis_url: str = "redis://localhost:6379/0"
    firestore_emulator_host: str | None = "localhost:8086"

    # Observability
    otel_service_name: str = "aegis-ops"
    otel_exporter_otlp_endpoint: str = "http://localhost:4317"
    otel_enabled: bool = True

    # Scenarios directory
    scenarios_dir: str = Field(default="scenarios")

    @field_validator(
        "pubsub_emulator_host",
        "storage_emulator_host",
        "firestore_emulator_host",
        mode="before",
    )
    @classmethod
    def _empty_emulator_to_none(cls, value: str | None) -> str | None:
        if isinstance(value, str) and not value.strip():
            return None
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
