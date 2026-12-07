"""v2_m25b_dual_broll_quota_and_account_balance

Revision ID: 527b1e5a9598
Revises: d329f55fefbd
Create Date: 2026-12-07 01:10:26.281919
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import pgvector.sqlalchemy


revision: str = '527b1e5a9598'
down_revision: Union[str, None] = 'd329f55fefbd'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('ad_accounts', sa.Column('balance_yuan', sa.Float(), server_default='0', nullable=False))
    op.add_column('ad_accounts', sa.Column('daily_order_cap', sa.Integer(), server_default='0', nullable=False))
    op.add_column('shared_broll_clips', sa.Column('library_type', sa.String(length=32), server_default='product_public', nullable=False))
    op.add_column('shared_broll_clips', sa.Column('owner_id', sa.Integer(), nullable=True))
    op.create_index(op.f('ix_shared_broll_clips_owner_id'), 'shared_broll_clips', ['owner_id'], unique=False)
    op.create_index('ix_shared_broll_team_lib_owner', 'shared_broll_clips', ['team_id', 'library_type', 'owner_id'], unique=False)
    op.create_foreign_key('fk_shared_broll_owner_id', 'shared_broll_clips', 'users', ['owner_id'], ['id'])
    op.add_column('users', sa.Column('ai_daily_quota_limit', sa.Integer(), server_default='30', nullable=False))


def downgrade() -> None:
    op.drop_column('users', 'ai_daily_quota_limit')
    op.drop_constraint('fk_shared_broll_owner_id', 'shared_broll_clips', type_='foreignkey')
    op.drop_index('ix_shared_broll_team_lib_owner', table_name='shared_broll_clips')
    op.drop_index(op.f('ix_shared_broll_clips_owner_id'), table_name='shared_broll_clips')
    op.drop_column('shared_broll_clips', 'owner_id')
    op.drop_column('shared_broll_clips', 'library_type')
    op.drop_column('ad_accounts', 'daily_order_cap')
    op.drop_column('ad_accounts', 'balance_yuan')
    # ### end Alembic commands ###
