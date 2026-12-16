"""Authentication helpers for api-service (API key, HMAC webhook signature, approver role)."""

from __future__ import annotations

import hashlib
import hmac

from fastapi import Depends, HTTPException, Request, status

from aegis_core.config import Settings, get_settings


async def verify_ingest_auth(
    request: Request,
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> str:
    """Validate either X-API-Key (ingest) or X-Aegis-Signature (HMAC-SHA256 webhook)."""
    api_key = request.headers.get("X-API-Key")
    if api_key and hmac.compare_digest(api_key, settings.api_ingest_key):
        return "api_key:ingest"

    signature_header = request.headers.get("X-Aegis-Signature")
    if signature_header and signature_header.startswith("sha256="):
        provided_sig = signature_header.removeprefix("sha256=")
        body = await request.body()
        expected_sig = hmac.new(
            settings.api_webhook_hmac_secret.encode("utf-8"),
            body,
            hashlib.sha256,
        ).hexdigest()
        if hmac.compare_digest(provided_sig, expected_sig):
            return "webhook:hmac"

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Missing or invalid ingest credentials (X-API-Key or X-Aegis-Signature).",
    )


async def verify_approver_auth(
    request: Request,
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> str:
    """Validate approver role credentials via X-API-Key."""
    api_key = request.headers.get("X-API-Key")
    if api_key and hmac.compare_digest(api_key, settings.api_approver_key):
        return "api_key:approver"

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Approver role credentials required.",
    )


async def verify_reader_auth(
    request: Request,
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> str:
    """Allow either ingest or approver API key for read-only endpoints."""
    api_key = request.headers.get("X-API-Key")
    if api_key and (
        hmac.compare_digest(api_key, settings.api_ingest_key)
        or hmac.compare_digest(api_key, settings.api_approver_key)
    ):
        return "api_key:reader"

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Valid X-API-Key required.",
    )
