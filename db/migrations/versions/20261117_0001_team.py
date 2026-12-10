"""Team: persone, assegnazione ai progetti e assenze legate alla persona.

- nuove tabelle `person` e `personproject`;
- `absence` riceve `person_id` e `description` (ALTER TABLE ADD COLUMN, senza ricreare la tabella;
  il vincolo di chiave esterna è solo nel modello: SQLite non lo imporrebbe comunque);
- le colonne storiche `absence.person` e `absence.color` NON vengono toccate né cancellate.

Migrazione dei dati esistenti: il vecchio campo `person` conteneva nome e descrizione insieme
("michele.micunco - zurigo"). Per ogni nome (testo prima di " - ") nasce una Persona e il resto
diventa la descrizione dell'assenza. Se in un contesto c'è UNA sola persona, lavora su tutti i
progetti (è chi gestisce); con più persone l'assegnazione la fai tu dal tab Team.

Revision ID: 20261117_0001
Revises: 20261116_0001
Create Date: 2026-11-17
"""
import sqlalchemy as sa
from alembic import op

revision = '20261117_0001'
down_revision = '20261116_0001'
branch_labels = None
depends_on = None

PALETTE = ["#8b93d6", "#5fa8a0", "#c9a25f", "#c47a8a", "#8a7fc4", "#7da66a", "#6f9fc4"]


def _split(text: str) -> tuple[str, str | None]:
    name, sep, desc = (text or "").partition(" - ")
    return (name.strip() or text.strip() or "?"), (desc.strip() or None)


def upgrade():
    op.create_table(
        "person",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("color", sa.String(), nullable=True),
        sa.Column("all_projects", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("context", sa.String(), nullable=False, server_default="default"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_person_context", "person", ["context"])
    op.create_table(
        "personproject",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("person_id", sa.Integer(), sa.ForeignKey("person.id"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("ganttproject.id"), nullable=False),
    )
    op.create_index("ix_personproject_person_id", "personproject", ["person_id"])
    op.create_index("ix_personproject_project_id", "personproject", ["project_id"])
    op.add_column("absence", sa.Column("person_id", sa.Integer(), nullable=True))
    op.add_column("absence", sa.Column("description", sa.String(), nullable=True))
    op.create_index("ix_absence_person_id", "absence", ["person_id"])

    # ── dati esistenti ──
    bind = op.get_bind()
    rows = bind.execute(sa.text("SELECT id, person, context FROM absence ORDER BY id")).fetchall()
    by_ctx: dict[str, dict[str, list]] = {}
    for abs_id, person, ctx in rows:
        name, desc = _split(person)
        by_ctx.setdefault(ctx, {}).setdefault(name.lower(), []).append((abs_id, name, desc))
    now = sa.func.now()
    for ctx, people in by_ctx.items():
        for index, (key, items) in enumerate(people.items()):
            display = items[0][1]
            bind.execute(sa.text(
                "INSERT INTO person (name, color, all_projects, context, created_at) "
                "VALUES (:n, :c, :a, :x, CURRENT_TIMESTAMP)"),
                {"n": display, "c": PALETTE[index % len(PALETTE)], "a": len(people) == 1, "x": ctx})
            pid = bind.execute(sa.text("SELECT id FROM person WHERE name = :n AND context = :x ORDER BY id DESC LIMIT 1"),
                               {"n": display, "x": ctx}).scalar()
            for abs_id, _, desc in items:
                bind.execute(sa.text("UPDATE absence SET person_id = :p, description = :d WHERE id = :i"),
                             {"p": pid, "d": desc, "i": abs_id})


def downgrade():
    op.drop_index("ix_absence_person_id", table_name="absence")
    op.execute("ALTER TABLE absence DROP COLUMN description")
    op.execute("ALTER TABLE absence DROP COLUMN person_id")
    op.drop_table("personproject")
    op.drop_table("person")
