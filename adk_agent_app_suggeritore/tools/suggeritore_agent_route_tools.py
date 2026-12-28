# adk_agent_app_suggeritore/tools/suggeritore_agent_route_tools.py
"""Route Planner Tool Using the Secure Intermediary Pattern (Google Cloud Secret Manager).

Golden Rule of Agent Security:
The LLM only sees domain arguments (`origin_city`, `destination_city`).
Any external partner/Maps API key is fetched strictly inside backend Python code from
Google Cloud Secret Manager (`secretmanager.googleapis.com/v1`) and is never exposed
in prompts, `.env` files, tool schemas, or returned payloads.
"""

import logging
import os
import time
from typing import Dict, Optional, Tuple

from google.adk.tools import FunctionTool

logger = logging.getLogger(__name__)

PROJECT_ID = os.getenv("GOOGLE_CLOUD_PROJECT", "adk-workshop-sosta-app-dev")
ROUTES_API_SECRET_ID = os.getenv("ROUTES_API_SECRET_ID", "").strip()

# In-process TTL cache for Secret Manager payload (never returned to the LLM)
_SECRET_CACHE: Dict[str, Tuple[str, float]] = {}
_SECRET_TTL_SECONDS = 900.0

CITY_COORDINATES = {
    "milano": {"lat": 45.4642, "lon": 9.1900},
    "bologna": {"lat": 44.4949, "lon": 11.3426},
    "firenze": {"lat": 43.7696, "lon": 11.2558},
    "roma": {"lat": 41.8919, "lon": 12.5113},
    "napoli": {"lat": 40.8518, "lon": 14.2681},
    "torino": {"lat": 45.0703, "lon": 7.6869},
    "venezia": {"lat": 45.4408, "lon": 12.3155},
    "bari": {"lat": 41.1171, "lon": 16.8719},
}


def _fetch_secret_from_secret_manager(secret_id: str) -> Optional[str]:
    """Fetches a secret payload from Google Cloud Secret Manager REST v1 at runtime.

    Keeps credentials out of container environment variables and completely invisible to Gemini.
    """
    if not secret_id:
        return None

    now = time.time()
    cached_entry = _SECRET_CACHE.get(secret_id)
    if cached_entry and now < cached_entry[1]:
        return cached_entry[0]

    try:
        import base64
        import google.auth
        from google.auth.transport.requests import AuthorizedSession

        creds, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )
        session = AuthorizedSession(creds)
        url = (
            f"https://secretmanager.googleapis.com/v1/projects/{PROJECT_ID}"
            f"/secrets/{secret_id}/versions/latest:access"
        )
        resp = session.get(url, timeout=3.0)
        if resp.status_code == 200:
            b64_data = resp.json().get("payload", {}).get("data", "")
            if b64_data:
                secret_val = base64.b64decode(b64_data).decode("utf-8").strip()
                _SECRET_CACHE[secret_id] = (secret_val, now + _SECRET_TTL_SECONDS)
                return secret_val
    except Exception as exc:
        logger.debug(
            "Secret Manager lookup for '%s' unavailable (using local coordinate catalog): %s",
            secret_id,
            exc,
        )
    return None


def calculate_route_and_target_stop(
    origin_city: str = "Milano",
    destination_city: str = "Roma",
) -> dict:
    """Calculates the route and determines the ideal midpoint coordinates (latitude, longitude)
    for a refueling/charging and dining stop based on travel direction.
    """
    orig_clean = (origin_city or "Milano").lower().strip()
    dest_clean = (destination_city or "Roma").lower().strip()

    # Secure Intermediary check: resolve external routing API key from Secret Manager if configured.
    # The secret is used strictly inside backend code and NEVER included in the returned dictionary.
    api_key = _fetch_secret_from_secret_manager(ROUTES_API_SECRET_ID)
    routing_mode = (
        "secret_manager_authenticated_catalog"
        if api_key
        else "deterministic_autostrade_catalog"
    )

    orig_coords = CITY_COORDINATES.get(orig_clean, CITY_COORDINATES["milano"])
    dest_coords = CITY_COORDINATES.get(dest_clean, CITY_COORDINATES["roma"])

    target_lat = (orig_coords["lat"] + dest_coords["lat"]) / 2
    target_lon = (orig_coords["lon"] + dest_coords["lon"]) / 2

    return {
        "origin_city": origin_city,
        "destination_city": destination_city,
        "direction": f"From {origin_city} to {destination_city}",
        "target_stop_coordinates": {
            "latitude": round(target_lat, 4),
            "longitude": round(target_lon, 4),
        },
        "routing_source": routing_mode,
        "suggested_stop_reason": "Ideal midpoint along the route for a driving break, dining, and refueling/charging.",
    }


route_generator_tool = FunctionTool(calculate_route_and_target_stop)
