# adk_agent_app/auth.py
"""Cryptographic End-User Authentication & Anti-Spoofing Guard (07c).

Bridges SostaApp from conversational honor-system login (`"My user ID is usr_0a8f67"`)
to verified end-user JWT authentication when `REQUIRE_END_USER_AUTH=true`:
1. Google Cloud Identity-Aware Proxy (IAP): inspects `X-Goog-IAP-JWT-Assertion`.
2. Google Identity Platform / Firebase Auth / OIDC Bearer JWTs: inspects `Authorization: Bearer <jwt>`.
3. Deterministic HMAC-SHA256 verification (`AUTH_JWT_HS256_SECRET`) for offline CI/CD & integration tests.
4. Strict Anti-Spoofing Authorization: rejects requests (`HTTP 403 Forbidden`) whenever the
   authenticated token principal (`sub` / `user_id`) does not match the target `user_id` in the
   REST path or `RunAgentRequest` payload.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import time
from typing import Any, Dict, Optional

from fastapi import HTTPException, Request

logger = logging.getLogger(__name__)


def is_end_user_auth_required() -> bool:
    return os.getenv("REQUIRE_END_USER_AUTH", "false").lower() == "true"


def _b64url_decode(segment: str) -> bytes:
    padded = segment + "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def mint_hs256_jwt(claims: Dict[str, Any], secret: str) -> str:
    """Helper to mint signed HS256 JWTs for local testing and CI verification."""
    header_b64 = _b64url_encode(
        json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8")
    )
    payload_b64 = _b64url_encode(
        json.dumps(claims, separators=(",", ":")).encode("utf-8")
    )
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(sig)}"


def _verify_hs256_jwt(token: str, secret: str) -> Dict[str, Any]:
    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError("Malformed JWT structure.")
    header = json.loads(_b64url_decode(parts[0]).decode("utf-8"))
    if header.get("alg") != "HS256":
        raise ValueError(f"Unsupported JWT alg '{header.get('alg')}' for HS256 verifier.")

    signing_input = f"{parts[0]}.{parts[1]}".encode("ascii")
    expected_sig = hmac.new(
        secret.encode("utf-8"), signing_input, hashlib.sha256
    ).digest()
    actual_sig = _b64url_decode(parts[2])
    if not hmac.compare_digest(expected_sig, actual_sig):
        raise ValueError("Invalid JWT cryptographic signature.")

    claims = json.loads(_b64url_decode(parts[1]).decode("utf-8"))
    exp = claims.get("exp")
    if exp is not None and time.time() > float(exp):
        raise ValueError("Expired JWT token.")
    return claims


def _verify_google_jwt(token: str, audience: Optional[str], is_iap: bool) -> Dict[str, Any]:
    from google.auth.transport.requests import Request as GoogleAuthRequest
    from google.oauth2 import id_token

    if is_iap:
        return id_token.verify_token(
            token,
            GoogleAuthRequest(),
            audience=audience,
            certs_url="https://www.gstatic.com/iap/verify/public_key",
        )
    return id_token.verify_oauth2_token(token, GoogleAuthRequest(), audience=audience)


def verify_end_user_request(
    request: Request,
    target_user_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Verifies caller JWT when `REQUIRE_END_USER_AUTH=true` and enforces user_id ownership."""
    if not is_end_user_auth_required():
        return None

    iap_jwt = request.headers.get("x-goog-iap-jwt-assertion", "").strip()
    auth_header = request.headers.get("authorization", "").strip()

    raw_token = ""
    is_iap = False
    if iap_jwt:
        raw_token = iap_jwt
        is_iap = True
    elif auth_header.lower().startswith("bearer "):
        raw_token = auth_header[7:].strip()

    if not raw_token:
        raise HTTPException(
            status_code=401,
            detail="Authentication required: missing Bearer JWT or Cloud IAP assertion.",
        )

    hs256_secret = os.getenv("AUTH_JWT_HS256_SECRET", "").strip()
    expected_audience = os.getenv("AUTH_JWT_AUDIENCE", "").strip() or None

    try:
        if hs256_secret:
            claims = _verify_hs256_jwt(raw_token, hs256_secret)
        else:
            claims = _verify_google_jwt(raw_token, expected_audience, is_iap=is_iap)
    except Exception as exc:
        logger.warning("End-user JWT verification failed: %s", exc)
        raise HTTPException(
            status_code=401,
            detail=f"Invalid or expired authentication token: {exc}",
        ) from exc

    principal_uid = (
        claims.get("user_id")
        or claims.get("sub")
        or claims.get("email")
        or ""
    ).strip()
    if not principal_uid:
        raise HTTPException(
            status_code=401,
            detail="Authenticated token is missing 'sub' / 'user_id' claim.",
        )

    # Anti-spoofing check: caller cannot access or mutate another traveler's user_id!
    if (
        target_user_id
        and target_user_id != "guest"
        and target_user_id != principal_uid
    ):
        logger.warning(
            "Blocked cross-user spoofing: token principal '%s' requested user_id '%s'.",
            principal_uid,
            target_user_id,
        )
        raise HTTPException(
            status_code=403,
            detail=f"Forbidden: authenticated principal '{principal_uid}' cannot act as '{target_user_id}'.",
        )

    return claims
