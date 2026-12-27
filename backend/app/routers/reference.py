"""Read-only reference data endpoints: teams and arenas."""

from app.db.session import get_db
from app.core.exceptions import ResourceNotFoundError
from app.models.arena import Arena
from app.models.team import Team
from app.schemas import ArenaResponse, TeamResponse
from app.services.team_logo import (
    fetch_team_logo_svg,
    normalize_logo_abbreviation,
    normalize_logo_variant,
    validate_stored_logo_url,
)
from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/api/v1/reference", tags=["reference"])


@router.get(
    "/teams",
    response_model=list[TeamResponse],
    summary="List all NHL teams",
    description="Returns all teams from the database, ordered by name.",
)
async def list_teams(db: AsyncSession = Depends(get_db)) -> list[TeamResponse]:
    """List all NHL teams."""
    result = await db.execute(select(Team).order_by(Team.name))
    teams = result.scalars().all()
    return [TeamResponse.model_validate(t) for t in teams]


@router.get(
    "/arenas",
    response_model=list[ArenaResponse],
    summary="List all NHL arenas",
    description="Returns all arenas from the database, ordered by name.",
)
async def list_arenas(db: AsyncSession = Depends(get_db)) -> list[ArenaResponse]:
    """List all NHL arenas."""
    result = await db.execute(select(Arena).order_by(Arena.name))
    arenas = result.scalars().all()
    return [ArenaResponse.model_validate(a) for a in arenas]


@router.get(
    "/team-logos/{abbreviation}",
    summary="Proxy NHL team logo SVG",
    description=(
        "Fetches a team logo from the NHL assets CDN server-side so web clients "
        "are not blocked by cross-origin restrictions."
    ),
    responses={200: {"content": {"image/svg+xml": {}}}},
)
async def get_team_logo(
    abbreviation: str,
    db: AsyncSession = Depends(get_db),
    variant: str = Query(
        default="light",
        description="`light` logos for dark backgrounds; `dark` for light backgrounds.",
    ),
) -> Response:
    """Return team logo SVG bytes with cache headers."""
    normalized_variant = normalize_logo_variant(variant)
    normalized_abbreviation = normalize_logo_abbreviation(abbreviation)
    result = await db.execute(
        select(Team).where(Team.abbreviation == normalized_abbreviation)
    )
    team = result.scalar_one_or_none()
    if team is None:
        raise ResourceNotFoundError("Team not found")
    stored_url = team.dark_logo_url if normalized_variant == "dark" else team.logo_url
    if not stored_url:
        raise ResourceNotFoundError("Team logo not found")
    url = validate_stored_logo_url(
        stored_url,
        normalized_abbreviation,
        normalized_variant,
    )
    content = await fetch_team_logo_svg(url)
    return Response(
        content=content,
        media_type="image/svg+xml",
        headers={"Cache-Control": "public, max-age=86400"},
    )
