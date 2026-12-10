"""Aggiornamenti datati sui task: tabella noteupdate + riepilogo sulla nota.

Solo aggiunte (nuova tabella e colonne con default su `note` via ALTER TABLE ADD COLUMN):
nessun dato esistente cambia e la tabella `note` non viene ricreata (trigger FTS5 intatti).

Revision ID: 20261115_0001
Revises: 20261114_0001
Create Date: 2026-11-15
"""
import sqlalchemy as sa
from alembic import op

revision = '20261115_0001'
down_revision = '20261114_0001'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "noteupdate",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("note_id", sa.Integer(), sa.ForeignKey("note.id"), nullable=False),
        sa.Column("content", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_noteupdate_note_id", "noteupdate", ["note_id"])
    op.create_index("ix_noteupdate_created_at", "noteupdate", ["created_at"])
    op.add_column("note", sa.Column("update_count", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("note", sa.Column("last_update", sa.String(), nullable=True))
    op.add_column("note", sa.Column("last_update_at", sa.DateTime(), nullable=True))


def downgrade():
    op.execute("ALTER TABLE note DROP COLUMN last_update_at")
    op.execute("ALTER TABLE note DROP COLUMN last_update")
    op.execute("ALTER TABLE note DROP COLUMN update_count")
    op.drop_table("noteupdate")
