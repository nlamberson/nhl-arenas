"""Look up NHL game scores through nhl-api-py and save matched games."""

from __future__ import annotations

import asyncio
import inspect
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.game import Game
from app.models.visit import Visit
from app.schemas.game import VisitGameResponse
from app.schemas.visit import VisitResponse

logger = logging.getLogger(__name__)

# Refetch time constants (Time to Live) before re-fetching
LIVE_TTL = timedelta(minutes=5)
FUTURE_TTL = timedelta(hours=1)
TERMINAL_STATES = {"OFF", "FINAL"}


async def lookup_game_for_visit(
    visit: VisitResponse,
    db: AsyncSession,
) -> VisitGameResponse:
    """Return a fresh saved result or fetch and save the visit's matching game."""
    # Check if game needs to be re-fetched, return early if within safe limits
    saved = await _get_saved_game(visit, db)
    if saved is not None and _saved_game_is_fresh(saved):
        return _saved_game_to_visit_score(saved, visit)

    # Fetch the schedule for date of the visit
    cache: dict[str, list[dict[str, Any]]] = {}
    await prefetch_schedules_for_dates({visit.visit_date}, cache)

    # Linked games refresh by NHL game ID; unlinked visits match once by teams.
    games = cache.get(visit.visit_date.isoformat(), [])
    if saved is not None:
        game = find_game_by_id(games, saved.nhl_game_id)
    else:
        # Legacy linking incase matchup is there already without the game id
        game = find_game_for_matchup(
            games,
            visit.home_team.abbreviation,
            visit.away_team.abbreviation,
        )
    
    if game is not None:
        await _upsert_game(visit, game, db)
        await db.commit()
    
    return game_to_visit_score(game, home_abbrev=visit.home_team.abbreviation, away_abbrev=visit.away_team.abbreviation)


async def enrich_visits_with_game_scores(
    visits: list[VisitResponse],
    db: AsyncSession,
) -> list[VisitResponse]:
    """Enrich visits using saved results and fetch each needed date only once."""
    # Return unchanged when there are no visits to process
    if not visits:
        return visits

    # Get saved games from DB & determine dates needing data from NHL APIs
    cache: dict[str, list[dict[str, Any]]] = {}
    dates_to_fetch: set[date] = set()
    saved_games: dict[UUID, Game | None] = {}
    for visit in visits:
        saved = await _get_saved_game(visit, db)
        saved_games[visit.id] = saved
        if saved is not None and _saved_game_is_fresh(saved):
            continue
        dates_to_fetch.add(visit.visit_date)

    # Fetch each unique visit date once for this request
    await prefetch_schedules_for_dates(dates_to_fetch, cache)

    # Match games, add scores to visits, and save matches to the DB
    enriched: list[VisitResponse] = []
    changed = False
    for visit in visits:
        saved = saved_games[visit.id]
        if saved is not None and _saved_game_is_fresh(saved):
            score = _saved_game_to_visit_score(saved, visit)
        else:
            games = cache.get(visit.visit_date.isoformat(), [])
            if saved is not None:
                game = find_game_by_id(games, saved.nhl_game_id)
            else:
                # Legacy linking in case the matchup exists without a game id
                game = find_game_for_matchup(
                    games,
                    visit.home_team.abbreviation,
                    visit.away_team.abbreviation,
                )
            
            if game is not None:
                await _upsert_game(visit, game, db)
                changed = True
            score = game_to_visit_score(
                game,
                home_abbrev=visit.home_team.abbreviation,
                away_abbrev=visit.away_team.abbreviation,
            )
        enriched.append(visit.model_copy(update={"game": score}))

    if changed:
        await db.commit()
    return enriched

##### Helper Functions #####

def _fetch_daily_schedule(visit_date: date) -> list[dict[str, Any]]:
    """Fetch one date's games through the synchronous nhl-api-py client."""
    from nhlpy import NHLClient

    client = NHLClient(timeout=30, follow_redirects=True)
    payload = client.schedule.daily_schedule(date=visit_date.isoformat())

    if not isinstance(payload, dict):
        raise TypeError("nhl-api-py daily_schedule returned a non-object payload")
    games = payload.get("games")

    if not isinstance(games, list):
        return []
    return [game for game in games if isinstance(game, dict)]


async def _load_schedule_into_cache(
    visit_date: date,
    cache: dict[str, list[dict[str, Any]]],
) -> None:
    """Fetch a date once into the per-request schedule cache."""
    key = visit_date.isoformat()
    if key in cache:
        return
    try:
        cache[key] = await asyncio.to_thread(_fetch_daily_schedule, visit_date)
    except Exception as exc:
        logger.warning("NHL schedule fetch failed for %s: %s", key, exc)
        cache[key] = []


async def prefetch_schedules_for_dates(
    dates: set[date],
    cache: dict[str, list[dict[str, Any]]],
) -> None:
    """Fetch unique dates in parallel while offloading synchronous wrapper calls."""
    missing = [d for d in dates if d.isoformat() not in cache]
    if not missing:
        return
    results = await asyncio.gather(
        *(_load_schedule_into_cache(d, cache) for d in missing),
        return_exceptions=True,
    )
    for visit_date, result in zip(missing, results, strict=True):
        key = visit_date.isoformat()
        if isinstance(result, Exception):
            logger.warning("NHL schedule fetch error for %s: %s", key, result)
            cache.setdefault(key, [])


async def fetch_schedule_for_date(
    visit_date: date,
    cache: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    """Return one date's games, populating the per-request cache if needed."""
    key = visit_date.isoformat()
    if key not in cache:
        await prefetch_schedules_for_dates({visit_date}, cache)
    return cache.get(key, [])


def _normalize_abbrev(value: str | None) -> str:
    """Normalize a team abbreviation for case-insensitive matching."""
    return (value or "").strip().upper()


def _team_abbrev(team: dict[str, Any] | None) -> str:
    """Read and normalize the abbreviation from an NHL schedule team object."""
    if not isinstance(team, dict):
        return ""
    return _normalize_abbrev(team.get("abbrev"))


def find_game_for_matchup(
    games: list[dict[str, Any]],
    home_abbrev: str,
    away_abbrev: str,
) -> dict[str, Any] | None:
    """Find a matchup in canonical home/away orientation for an unlinked visit."""
    home = _normalize_abbrev(home_abbrev)
    away = _normalize_abbrev(away_abbrev)
    if not home or not away:
        return None
    for game in games:
        if _team_abbrev(game.get("homeTeam")) == home and _team_abbrev(game.get("awayTeam")) == away:
            return game
    return None


def find_game_by_id(
    games: list[dict[str, Any]],
    nhl_game_id: int,
) -> dict[str, Any] | None:
    """Find a schedule entry by its stable NHL game ID."""
    for game in games:
        if game.get("id") == nhl_game_id:
            return game
    return None


def _score_from_team(team: dict[str, Any] | None) -> int | None:
    """Return a team's integer score when the schedule includes one."""
    if not isinstance(team, dict):
        return None
    score = team.get("score")
    return score if isinstance(score, int) else None


def game_to_visit_score(
    game: dict[str, Any] | None,
    *,
    home_abbrev: str,
    away_abbrev: str,
) -> VisitGameResponse:
    """Build the visit score response, orienting scores to the visit's teams."""
    if not game:
        return VisitGameResponse(matched=False)
    nhl_home = _team_abbrev(game.get("homeTeam"))
    nhl_away = _team_abbrev(game.get("awayTeam"))
    visit_home = _normalize_abbrev(home_abbrev)
    visit_away = _normalize_abbrev(away_abbrev)
    home_team = game.get("homeTeam") if isinstance(game.get("homeTeam"), dict) else {}
    away_team = game.get("awayTeam") if isinstance(game.get("awayTeam"), dict) else {}
    if nhl_home == visit_home and nhl_away == visit_away:
        home_score = _score_from_team(home_team)
        away_score = _score_from_team(away_team)
    else:
        return VisitGameResponse(matched=False)
    game_state = game.get("gameState")
    return VisitGameResponse(
        matched=True,
        nhl_game_id=game.get("id") if isinstance(game.get("id"), int) else None,
        away_score=away_score,
        home_score=home_score,
        game_state=str(game_state) if game_state is not None else None,
    )


def _saved_game_is_fresh(game: Game) -> bool:
    """
    Determine how frequently to refetch a saved game based on its state and age.
    - Final: never refetch.
    - Future/pre-game: refetch after 1 hour.
    - Live or unknown: refetch after 5 minutes.
    """
    state = (game.game_state or "").upper()
    if state in TERMINAL_STATES:
        return True
    age = datetime.now(timezone.utc) - game.fetched_at
    ttl = LIVE_TTL if state not in {"FUT", "PRE"} else FUTURE_TTL
    return age < ttl


async def _get_saved_game(
    visit: VisitResponse,
    db: AsyncSession,
) -> Game | None:
    """Find the saved game linked to a visit from the DB."""
    result = await db.execute(select(Visit).where(Visit.id == visit.id))
    visit_row = result.scalar_one_or_none()
    if inspect.isawaitable(visit_row):
        visit_row = await visit_row
    if not isinstance(visit_row, Visit):
        visit_row = None
    if visit_row is not None and visit_row.game_id is not None:
        linked = await db.get(Game, visit_row.game_id)
        if inspect.isawaitable(linked):
            linked = await linked
        if not isinstance(linked, Game):
            linked = None
        if linked is not None:
            return linked
    return None


async def _upsert_game(
    visit: VisitResponse,
    game: dict[str, Any],
    db: AsyncSession,
) -> Game | None:
    """Atomically insert or refresh a game, then link it to the visit."""
    nhl_game_id = game.get("id")
    if not isinstance(nhl_game_id, int):
        return None
    nhl_home = _team_abbrev(game.get("homeTeam"))
    nhl_away = _team_abbrev(game.get("awayTeam"))
    visit_home = _normalize_abbrev(visit.home_team.abbreviation)
    visit_away = _normalize_abbrev(visit.away_team.abbreviation)
    if nhl_home == visit_home and nhl_away == visit_away:
        home_team_id, away_team_id = visit.home_team.id, visit.away_team.id
    else:
        return None

    home_team = game.get("homeTeam") if isinstance(game.get("homeTeam"), dict) else {}
    away_team = game.get("awayTeam") if isinstance(game.get("awayTeam"), dict) else {}
    home_score = _score_from_team(home_team)
    away_score = _score_from_team(away_team)
    state = game.get("gameState")

    stmt = insert(Game).values(
        nhl_game_id=nhl_game_id,
        game_date=visit.visit_date,
        home_team_id=home_team_id,
        away_team_id=away_team_id,
        home_score=home_score,
        away_score=away_score,
        game_state=str(state) if state is not None else None,
        fetched_at=datetime.now(timezone.utc),
    ).on_conflict_do_update(
        index_elements=[Game.nhl_game_id],
        set_={
            "game_date": visit.visit_date,
            "home_team_id": home_team_id,
            "away_team_id": away_team_id,
            "home_score": home_score,
            "away_score": away_score,
            "game_state": str(state) if state is not None else None,
            "fetched_at": datetime.now(timezone.utc),
        },
    ).returning(Game)
    result = await db.execute(stmt)
    saved = result.scalar_one()

    visit_row_result = await db.execute(select(Visit).where(Visit.id == visit.id))
    visit_row = visit_row_result.scalar_one_or_none()
    if visit_row is not None:
        visit_row.game_id = saved.id
    return saved


def _saved_game_to_visit_score(saved: Game, visit: VisitResponse) -> VisitGameResponse:
    """Map saved NHL home/away scores into the visit's home/away orientation."""
    if saved.home_team_id == visit.home_team.id:
        home_score, away_score = saved.home_score, saved.away_score
    else:
        home_score, away_score = saved.away_score, saved.home_score
    return VisitGameResponse(
        matched=True,
        nhl_game_id=saved.nhl_game_id,
        away_score=away_score,
        home_score=home_score,
        game_state=saved.game_state,
    )
