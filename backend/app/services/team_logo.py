"""Fetch NHL team logo SVGs from the league CDN (server-side; avoids browser CORS)."""

import re
from urllib.parse import urlparse

import httpx

from app.core.exceptions import ResourceNotFoundError, ValidationError

_ABBR_PATTERN = re.compile(r"^[A-Z]{2,4}$")
_LOGO_TIMEOUT = httpx.Timeout(10.0)
_ALLOWED_LOGO_HOSTS = {"assets.nhle.com"}


def normalize_logo_abbreviation(abbreviation: str) -> str:
    """Uppercase team abbreviation for CDN paths."""
    normalized = abbreviation.strip().upper()
    if not _ABBR_PATTERN.match(normalized):
        raise ValidationError("abbreviation must be 2–4 letters")
    return normalized


def normalize_logo_variant(variant: str) -> str:
    """Validate logo color variant (`light` or `dark`)."""
    normalized = variant.strip().lower()
    if normalized not in ("light", "dark"):
        raise ValidationError("variant must be 'light' or 'dark'")
    return normalized


def validate_stored_logo_url(url: str, abbreviation: str, variant: str) -> str:
    """Validate a stored NHL logo URL and require the expected assets host."""
    abbr = normalize_logo_abbreviation(abbreviation)
    if not _ABBR_PATTERN.match(abbr):
        raise ValidationError("abbreviation must be 2–4 letters")
    normalize_logo_variant(variant)
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in _ALLOWED_LOGO_HOSTS:
        raise ResourceNotFoundError("Team logo unavailable")
    return url


async def fetch_team_logo_svg(url: str) -> bytes:
    """Download team logo SVG bytes from the NHL CDN."""
    async with httpx.AsyncClient(timeout=_LOGO_TIMEOUT) as client:
        try:
            response = await client.get(url)
        except httpx.HTTPError as exc:
            raise ResourceNotFoundError("Team logo unavailable") from exc

    if response.status_code == 404:
        raise ResourceNotFoundError("Team logo not found")
    if response.status_code >= 400:
        raise ResourceNotFoundError("Team logo unavailable")

    return response.content
