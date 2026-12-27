"""Unit tests for NHL game score lookup."""

import uuid
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock

import pytest
import nhlpy
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.game import Game
from app.models.visit import Visit
from app.schemas.game import VisitGameResponse
from app.schemas.visit import VisitResponse
from app.services import nhl_game_lookup as lookup

from tests.conftest import sample_visit_response


def test_fetch_daily_schedule_forwards_date(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    class FakeSchedule:
        def daily_schedule(self, date: str) -> dict:
            calls.append(date)
            return {"games": [{"id": 1}]}

    class FakeTeams:
        pass

    class FakeClient:
        schedule = FakeSchedule()

    monkeypatch.setattr(nhlpy, "NHLClient", lambda **kwargs: FakeClient())

    games = lookup._fetch_daily_schedule(date(2024, 3, 12))
    assert calls == ["2024-03-12"]
    assert games == [{"id": 1}]


def test_find_game_for_matchup_direct() -> None:
    games = [
        {
            "id": 2023021031,
            "gameState": "OFF",
            "homeTeam": {"abbrev": "BUF", "score": 7},
            "awayTeam": {"abbrev": "DET", "score": 3},
        }
    ]
    found = lookup.find_game_for_matchup(games, "BUF", "DET")
    assert found is not None
    assert found["id"] == 2023021031


def test_find_game_for_matchup_does_not_match_swapped_teams() -> None:
    games = [
        {
            "id": 1,
            "homeTeam": {"abbrev": "TOR", "score": 2},
            "awayTeam": {"abbrev": "BOS", "score": 5},
        }
    ]
    found = lookup.find_game_for_matchup(games, "BOS", "TOR")
    assert found is None


def test_find_game_by_id() -> None:
    game = {
        "id": 99,
        "gameState": "OFF",
        "homeTeam": {"abbrev": "TOR", "score": 2},
        "awayTeam": {"abbrev": "BOS", "score": 5},
    }
    assert lookup.find_game_by_id([game], 99) is game
    assert lookup.find_game_by_id([game], 100) is None


def test_game_to_visit_score_no_match() -> None:
    score = lookup.game_to_visit_score(None, home_abbrev="BOS", away_abbrev="TOR")
    assert score == VisitGameResponse(matched=False)


def test_game_to_visit_score_does_not_match_swapped_teams() -> None:
    game = {
        "id": 99,
        "gameState": "OFF",
        "homeTeam": {"abbrev": "TOR", "score": 2},
        "awayTeam": {"abbrev": "BOS", "score": 5},
    }
    score = lookup.game_to_visit_score(game, home_abbrev="BOS", away_abbrev="TOR")
    assert score == VisitGameResponse(matched=False)


@pytest.mark.asyncio
async def test_get_saved_game_does_not_match_unlinked_visit_by_date_and_teams() -> None:
    visit: VisitResponse = sample_visit_response()
    visit_row = Visit(
        id=visit.id,
        user_id=uuid.uuid4(),
        arena_id=visit.arena.id,
        home_team_id=visit.home_team.id,
        away_team_id=visit.away_team.id,
        visit_date=visit.visit_date,
    )
    result = Mock()
    result.scalar_one_or_none.return_value = visit_row
    db = AsyncMock(spec=AsyncSession)
    db.execute.return_value = result

    saved = await lookup._get_saved_game(visit, db)

    assert saved is None
    db.execute.assert_awaited_once()
    db.get.assert_not_awaited()


@pytest.mark.asyncio
async def test_enrich_visits_reuses_saved_game_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    visit = sample_visit_response()
    db = AsyncMock(spec=AsyncSession)
    get_saved_game = AsyncMock(return_value=None)
    prefetch = AsyncMock()
    monkeypatch.setattr(lookup, "_get_saved_game", get_saved_game)
    monkeypatch.setattr(lookup, "prefetch_schedules_for_dates", prefetch)

    enriched = await lookup.enrich_visits_with_game_scores([visit], db)

    assert enriched[0].game == VisitGameResponse(matched=False)
    get_saved_game.assert_awaited_once_with(visit, db)
    prefetch.assert_awaited_once()
    assert prefetch.await_args.args[0] == {visit.visit_date}
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_lookup_refreshes_stale_game_by_nhl_game_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    visit = sample_visit_response()
    saved = Game(
        nhl_game_id=99,
        game_date=visit.visit_date,
        home_team_id=visit.home_team.id,
        away_team_id=visit.away_team.id,
        home_score=1,
        away_score=2,
        game_state="LIVE",
        fetched_at=datetime.now(timezone.utc) - timedelta(hours=1),
    )
    db = AsyncMock(spec=AsyncSession)
    get_saved_game = AsyncMock(return_value=saved)
    upsert_game = AsyncMock()

    async def fake_prefetch(
        dates: set[date],
        cache: dict[str, list],
    ) -> None:
        cache[visit.visit_date.isoformat()] = [{
            "id": 99,
            "gameState": "OFF",
            "homeTeam": {"abbrev": visit.home_team.abbreviation, "score": 3},
            "awayTeam": {"abbrev": visit.away_team.abbreviation, "score": 1},
        }]

    monkeypatch.setattr(lookup, "_get_saved_game", get_saved_game)
    monkeypatch.setattr(lookup, "prefetch_schedules_for_dates", fake_prefetch)
    monkeypatch.setattr(lookup, "_upsert_game", upsert_game)

    score = await lookup.lookup_game_for_visit(visit, db)

    assert score.matched is True
    assert score.nhl_game_id == 99
    assert score.home_score == 3
    assert score.away_score == 1
    upsert_game.assert_awaited_once()
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_prefetch_schedules_fetches_missing_dates_in_parallel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cache: dict[str, list] = {}
    calls: list[str] = []
    def fake_fetch(visit_date: date) -> list:
        calls.append(visit_date.isoformat())
        return [{"id": 1, "homeTeam": {"abbrev": "A"}}]

    monkeypatch.setattr(lookup, "_fetch_daily_schedule", fake_fetch)

    await lookup.prefetch_schedules_for_dates(
        {date(2024, 3, 12), date(2024, 3, 13)},
        cache,
    )
    assert len(calls) == 2
    assert "2024-03-12" in cache
    assert "2024-03-13" in cache


@pytest.mark.asyncio
async def test_fetch_schedule_for_date_uses_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    cache: dict[str, list] = {}
    calls = 0
    def fake_fetch(visit_date: date) -> list:
        nonlocal calls
        calls += 1
        return [{
            "id": 1,
            "homeTeam": {"abbrev": "BUF"},
            "awayTeam": {"abbrev": "DET"},
        }]

    monkeypatch.setattr(lookup, "_fetch_daily_schedule", fake_fetch)

    games1 = await lookup.fetch_schedule_for_date(date(2024, 3, 12), cache)
    games2 = await lookup.fetch_schedule_for_date(date(2024, 3, 12), cache)
    assert len(games1) == 1
    assert games1 == games2
    assert calls == 1
