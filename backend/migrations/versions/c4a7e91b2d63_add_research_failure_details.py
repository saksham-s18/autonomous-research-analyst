"""add_research_failure_details

Revision ID: c4a7e91b2d63
Revises: d6b9dd2b40c1
Create Date: 2026-12-01 10:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'c4a7e91b2d63'
down_revision: str | Sequence[str] | None = 'd6b9dd2b40c1'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'research_sessions',
        sa.Column('error', sa.Text(), nullable=True),
    )
    op.add_column(
        'research_sessions',
        sa.Column('failure_reason', sa.String(length=64), nullable=True),
    )
    op.add_column(
        'research_sessions',
        sa.Column(
            'degradations',
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('research_sessions', 'degradations')
    op.drop_column('research_sessions', 'failure_reason')
    op.drop_column('research_sessions', 'error')
