"""universities: источник записи, ID панели мониторинга и головной вуз

source — откуда вуз в справочнике: «benefits» (есть таблица льгот) или «monitoring» (заведён из
панели «Мониторинг эффективности вузов» без таблицы льгот). panel_id — ID организации в панели.
head_id — головной вуз филиала.

Revision ID: 0020
Revises: 0019
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TEXT = sa.Text(collation="C")


def upgrade() -> None:
    op.add_column(
        "universities",
        sa.Column("source", TEXT, server_default=sa.text("'benefits'"), nullable=False),
    )
    op.add_column("universities", sa.Column("panel_id", sa.Integer(), nullable=True))
    op.add_column("universities", sa.Column("head_id", sa.Integer(), nullable=True))
    op.create_check_constraint(
        op.f("ck_universities_source"), "universities", "source IN ('benefits', 'monitoring')"
    )
    op.create_unique_constraint(op.f("uq_universities_panel_id"), "universities", ["panel_id"])
    op.create_foreign_key(
        op.f("fk_universities_head_id_universities"),
        "universities",
        "universities",
        ["head_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(op.f("ix_universities_head_id"), "universities", ["head_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_universities_head_id"), table_name="universities")
    op.drop_constraint(
        op.f("fk_universities_head_id_universities"), "universities", type_="foreignkey"
    )
    op.drop_constraint(op.f("uq_universities_panel_id"), "universities", type_="unique")
    op.drop_constraint(op.f("ck_universities_source"), "universities", type_="check")
    op.drop_column("universities", "head_id")
    op.drop_column("universities", "panel_id")
    op.drop_column("universities", "source")
