"""Add NHL team metadata and shared saved-game records.

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "b2c3d4e5f6a7"
down_revision: Union[str, None] = "a1b2c3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("teams", sa.Column("nhl_team_id", sa.Integer(), nullable=True))
    op.add_column("teams", sa.Column("logo_url", sa.String(length=500), nullable=True))
    op.add_column("teams", sa.Column("dark_logo_url", sa.String(length=500), nullable=True))
    op.create_unique_constraint("uq_teams_nhl_team_id", "teams", ["nhl_team_id"])

    op.create_table(
        "games",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("nhl_game_id", sa.Integer(), nullable=False),
        sa.Column("game_date", sa.Date(), nullable=False),
        sa.Column("home_team_id", sa.UUID(), nullable=False),
        sa.Column("away_team_id", sa.UUID(), nullable=False),
        sa.Column("home_score", sa.Integer(), nullable=True),
        sa.Column("away_score", sa.Integer(), nullable=True),
        sa.Column("game_state", sa.String(length=20), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["away_team_id"], ["teams.id"]),
        sa.ForeignKeyConstraint(["home_team_id"], ["teams.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("nhl_game_id"),
    )
    op.create_index(op.f("ix_games_game_date"), "games", ["game_date"], unique=False)
    op.add_column("visits", sa.Column("game_id", sa.UUID(), nullable=True))
    op.create_foreign_key("fk_visits_game_id_games", "visits", "games", ["game_id"], ["id"])
    op.create_index(op.f("ix_visits_game_id"), "visits", ["game_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_visits_game_id"), table_name="visits")
    op.drop_constraint("fk_visits_game_id_games", "visits", type_="foreignkey")
    op.drop_column("visits", "game_id")
    op.drop_index(op.f("ix_games_game_date"), table_name="games")
    op.drop_table("games")
    op.drop_constraint("uq_teams_nhl_team_id", "teams", type_="unique")
    op.drop_column("teams", "dark_logo_url")
    op.drop_column("teams", "logo_url")
    op.drop_column("teams", "nhl_team_id")
