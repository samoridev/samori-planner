"""push unseen count

Revision ID: 3c7d2a9e51b4
Revises: e5ab736db96f
Create Date: 2026-12-27 12:00:00
"""

from alembic import op
import sqlalchemy as sa


revision = '3c7d2a9e51b4'
down_revision = 'e5ab736db96f'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('push_subscriptions', schema=None) as batch_op:
        batch_op.add_column(sa.Column('unseen', sa.Integer(), server_default='0', nullable=False))


def downgrade() -> None:
    with op.batch_alter_table('push_subscriptions', schema=None) as batch_op:
        batch_op.drop_column('unseen')
