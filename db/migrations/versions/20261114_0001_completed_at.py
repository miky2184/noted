"""Note.completed_at: data di completamento del task (per i report di avanzamento).

Colonna nullable aggiunta con ALTER TABLE ADD COLUMN (la tabella `note` non viene ricreata,
i trigger FTS5 restano intatti). I task già "done" ricevono come data di completamento il
loro ultimo aggiornamento: è la migliore stima disponibile per i dati esistenti.

Revision ID: 20261114_0001
Revises: 20261113_0001
Create Date: 2026-11-14
"""
import sqlalchemy as sa
from alembic import op

revision = '20261114_0001'
down_revision = '20261113_0001'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("note", sa.Column("completed_at", sa.DateTime(), nullable=True))
    op.execute("UPDATE note SET completed_at = updated_at WHERE status = 'done'")


def downgrade():
    op.execute("ALTER TABLE note DROP COLUMN completed_at")
