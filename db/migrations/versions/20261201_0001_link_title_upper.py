"""Nome dei link sempre in MAIUSCOLO.

Migrazione dati (nessuna modifica allo schema): i titoli già salvati diventano maiuscoli.
Non è reversibile (il maiuscolo/minuscolo originale non è recuperabile): il rollback è lo snapshot
automatico del database fatto prima di ogni migrazione (cartella backups).

Revision ID: 20261201_0001
Revises: 20261117_0001
Create Date: 2026-12-01
"""
import sqlalchemy as sa
from alembic import op

revision = '20261201_0001'
down_revision = '20261117_0001'
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    # upper() di SQLite non gestisce le lettere accentate: si fa in Python.
    for link_id, title in conn.execute(sa.text("SELECT id, title FROM link")).fetchall():
        if title and title != title.upper():
            conn.execute(sa.text("UPDATE link SET title = :t WHERE id = :i"), {"t": title.upper(), "i": link_id})


def downgrade():
    pass   # i titoli restano maiuscoli: il testo originale è nello snapshot pre-migrazione
