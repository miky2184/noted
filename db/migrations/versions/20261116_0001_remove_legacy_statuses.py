"""Rimozione degli stati "backlog" e "discuss".

Nessun task li usava, ma un database ripristinato da un vecchio backup potrebbe contenerli: le note
con quegli stati diventano "todo" (aprire lavoro non lo perde: resta tra i task da fare). Solo dati,
nessuna modifica allo schema. Prima della migrazione noted fa comunque una copia di sicurezza del database.

Revision ID: 20261116_0001
Revises: 20261115_0001
Create Date: 2026-11-16
"""
from alembic import op

revision = '20261116_0001'
down_revision = '20261115_0001'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("UPDATE note SET status = 'todo' WHERE status IN ('backlog', 'discuss')")


def downgrade():
    pass            # non è possibile ricostruire quali note fossero in backlog/discuss
