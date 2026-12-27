"""Pydantic schemas for reference data (teams, arenas)."""

import uuid
from typing import Optional

from pydantic import ConfigDict, BaseModel

# TODO: Perhaps smaller response classes like TeamSummary and ArenaSummary
#   For only name and id being returned if only those get needed in the service.
class ArenaResponse(BaseModel):
    """Arena/venue response for API."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    city: Optional[str] = None
    capacity: Optional[int] = None


class TeamResponse(BaseModel):
    """Team response for API."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    abbreviation: str
    city: Optional[str] = None
    arena_id: Optional[uuid.UUID] = None
    nhl_team_id: Optional[int] = None
    logo_url: Optional[str] = None
    dark_logo_url: Optional[str] = None
