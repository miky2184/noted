"""Note.followup_date: data di sollecito per i task in attesa ("ricordamelo il…").

Solo aggiunta di una colonna nullable (ALTER TABLE ADD COLUMN): nessun dato
esistente cambia e — a differenza del batch mode — la tabella `note` non viene
ricreata, quindi i trigger FTS5 restano intatti.

Revision ID: 20261112_0001
Revises: 20261111_0001
Create Date: 2026-11-12
"""
import sqlalchemy as sa
from alembic import op

revision = '20261112_0001'
down_revision = '20261111_0001'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("note", sa.Column("followup_date", sa.Date(), nullable=True))


def downgrade():
    # DROP COLUMN nativo (SQLite >= 3.35): evita il batch mode che ricreerebbe
    # la tabella note e perderebbe i trigger FTS5.
    op.execute("ALTER TABLE note DROP COLUMN followup_date")
