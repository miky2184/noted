"""Note.recurrence: regola di ricorrenza del task (v. db/recurrence.py).

Solo una colonna nullable (ALTER TABLE ADD COLUMN): nessun dato esistente cambia e la
tabella `note` non viene ricreata (i trigger FTS5 restano intatti).

Revision ID: 20261113_0001
Revises: 20261112_0001
Create Date: 2026-11-13
"""
import sqlalchemy as sa
from alembic import op

revision = '20261113_0001'
down_revision = '20261112_0001'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("note", sa.Column("recurrence", sa.String(), nullable=True))


def downgrade():
    op.execute("ALTER TABLE note DROP COLUMN recurrence")
