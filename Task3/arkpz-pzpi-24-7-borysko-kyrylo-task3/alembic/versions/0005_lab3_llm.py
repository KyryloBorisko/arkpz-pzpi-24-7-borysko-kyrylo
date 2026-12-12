"""Окремі LLM-доповнення; попередні плани та міграції незмінні."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
revision = "0005_lab3_llm"
down_revision = "0004_lab3_inspection_plans"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('llm_generations',
    sa.Column('farm_id', sa.Uuid(), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('plan_id', sa.Uuid(), nullable=False),
    sa.Column('requested_by', sa.Uuid(), nullable=False),
    sa.Column('language', sa.String(length=2), nullable=False),
    sa.Column('request_hash', sa.String(length=64), nullable=False),
    sa.Column('provider', sa.String(length=32), nullable=False),
    sa.Column('model', sa.String(length=100), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('context_version', sa.String(length=64), nullable=False),
    sa.Column('context_hash', sa.String(length=64), nullable=False),
    sa.Column('context', postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
    sa.Column('reference_items', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('validation', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('result', postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("(context IS NULL OR jsonb_typeof(context)='object') AND jsonb_typeof(reference_items)='array' AND jsonb_typeof(validation)='object' AND (result IS NULL OR jsonb_typeof(result)='object')", name=op.f('ck_llm_generations_json_shapes')),
    sa.CheckConstraint("(status='pending' AND completed_at IS NULL AND result IS NULL AND context IS NOT NULL) OR (status<>'pending' AND completed_at IS NOT NULL AND result IS NOT NULL)", name=op.f('ck_llm_generations_completion_consistent')),
    sa.CheckConstraint("language IN ('uk','en')", name=op.f('ck_llm_generations_language_values')),
    sa.CheckConstraint("provider IN ('disabled','mock','openai-compatible')", name=op.f('ck_llm_generations_provider_values')),
    sa.CheckConstraint("request_hash ~ '^[0-9a-f]{64}$' AND context_hash ~ '^[0-9a-f]{64}$'", name=op.f('ck_llm_generations_hashes_hex')),
    sa.CheckConstraint("status IN ('pending','succeeded','fallback')", name=op.f('ck_llm_generations_status_values')),
    sa.CheckConstraint('isfinite(created_at) AND isfinite(expires_at) AND isfinite(completed_at) AND expires_at > created_at', name=op.f('ck_llm_generations_finite_times')),
    sa.ForeignKeyConstraint(['farm_id', 'plan_id'], ['public.inspection_plans.farm_id', 'public.inspection_plans.id'], name=op.f('fk_llm_generations_farm_id_plan_id_inspection_plans'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['farm_id', 'requested_by'], ['public.farm_memberships.farm_id', 'public.farm_memberships.user_id'], name=op.f('fk_llm_generations_farm_id_requested_by_farm_memberships'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('farm_id', 'id', name=op.f('pk_llm_generations')),
    schema='public'
    )
    op.create_index('ix_llm_generations_farm_created', 'llm_generations', ['farm_id', 'created_at'], unique=False, schema='public')
    op.create_index('ix_llm_generations_plan_created', 'llm_generations', ['farm_id', 'plan_id', 'created_at'], unique=False, schema='public')
    op.create_index('uq_llm_generations_pending', 'llm_generations', ['farm_id', 'plan_id'], unique=True, schema='public', postgresql_where=sa.text("status='pending'"))



def downgrade():
    op.drop_table('llm_generations', schema='public')
