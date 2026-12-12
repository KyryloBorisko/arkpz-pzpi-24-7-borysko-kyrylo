"""Плани оглядів і ранжовані елементи, без зміни попередніх таблиць."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0004_lab3_inspection_plans"
down_revision = "0003_lab3_analytics"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('inspection_plans',
    sa.Column('farm_id', sa.Uuid(), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('requested_by', sa.Uuid(), nullable=False),
    sa.Column('request_hash', sa.String(length=64), nullable=False),
    sa.Column('as_of', sa.DateTime(timezone=True), nullable=False),
    sa.Column('issues_as_of', sa.DateTime(timezone=True), nullable=False),
    sa.Column('watermark', sa.BigInteger(), nullable=False),
    sa.Column('settings_version', sa.BigInteger(), nullable=False),
    sa.Column('parameters', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('algorithm_version', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
    sa.CheckConstraint("jsonb_typeof(parameters)='object'", name=op.f('ck_inspection_plans_parameters_object')),
    sa.CheckConstraint("request_hash ~ '^[0-9a-f]{64}$'", name=op.f('ck_inspection_plans_request_hash_hex')),
    sa.CheckConstraint('isfinite(as_of) AND isfinite(created_at) AND isfinite(issues_as_of)', name=op.f('ck_inspection_plans_finite_times')),
    sa.CheckConstraint('length(btrim(algorithm_version))>0', name=op.f('ck_inspection_plans_nonempty_algorithm')),
    sa.CheckConstraint('watermark >= 0 AND settings_version >= 0', name=op.f('ck_inspection_plans_nonnegative_versions')),
    sa.ForeignKeyConstraint(['farm_id', 'requested_by'], ['public.farm_memberships.farm_id', 'public.farm_memberships.user_id'], name=op.f('fk_inspection_plans_farm_id_requested_by_farm_memberships'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['farm_id'], ['public.farms.id'], name=op.f('fk_inspection_plans_farm_id_farms'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('farm_id', 'id', name=op.f('pk_inspection_plans')),
    schema='public'
    )
    op.create_index('ix_inspection_plans_farm_created', 'inspection_plans', ['farm_id', 'created_at', 'id'], unique=False, schema='public')
    op.create_table('inspection_plan_items',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('farm_id', sa.Uuid(), nullable=False),
    sa.Column('plan_id', sa.Uuid(), nullable=False),
    sa.Column('rank', sa.Integer(), nullable=False),
    sa.Column('pasture_id', sa.Uuid(), nullable=False),
    sa.Column('water_point_id', sa.Uuid(), nullable=True),
    sa.Column('object_snapshot', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('water_analysis_run_id', sa.Uuid(), nullable=False),
    sa.Column('soil_analysis_run_id', sa.Uuid(), nullable=False),
    sa.Column('temperature_analysis_run_id', sa.Uuid(), nullable=False),
    sa.Column('base_score', sa.Integer(), nullable=False),
    sa.Column('trend_bonus', sa.Integer(), nullable=False),
    sa.Column('issue_bonus', sa.Integer(), nullable=False),
    sa.Column('score', sa.Integer(), nullable=False),
    sa.Column('priority', sa.String(length=8), nullable=False),
    sa.Column('reasons', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('evidence', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('recommended_actions', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.CheckConstraint("jsonb_typeof(object_snapshot)='object' AND jsonb_typeof(reasons)='array' AND jsonb_typeof(evidence)='object' AND jsonb_typeof(recommended_actions)='array'", name=op.f('ck_inspection_plan_items_json_shapes')),
    sa.CheckConstraint("priority = CASE WHEN score=0 THEN 'NONE' WHEN score<30 THEN 'LOW' WHEN score<60 THEN 'MEDIUM' WHEN score<80 THEN 'HIGH' ELSE 'CRITICAL' END", name=op.f('ck_inspection_plan_items_priority_matches_score')),
    sa.CheckConstraint('base_score BETWEEN 0 AND 100 AND trend_bonus BETWEEN 0 AND 100 AND issue_bonus BETWEEN 0 AND 100', name=op.f('ck_inspection_plan_items_score_components')),
    sa.CheckConstraint('rank BETWEEN 1 AND 50', name=op.f('ck_inspection_plan_items_rank_range')),
    sa.CheckConstraint('score = LEAST(100, base_score + trend_bonus + issue_bonus)', name=op.f('ck_inspection_plan_items_score_formula')),
    sa.ForeignKeyConstraint(['farm_id', 'pasture_id', 'water_point_id'], ['public.water_points.farm_id', 'public.water_points.pasture_id', 'public.water_points.id'], name=op.f('fk_inspection_plan_items_farm_id_pasture_id_water_point_id_water_points'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['farm_id', 'pasture_id'], ['public.pastures.farm_id', 'public.pastures.id'], name=op.f('fk_inspection_plan_items_farm_id_pasture_id_pastures'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['farm_id', 'plan_id'], ['public.inspection_plans.farm_id', 'public.inspection_plans.id'], name=op.f('fk_inspection_plan_items_farm_id_plan_id_inspection_plans'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['farm_id', 'soil_analysis_run_id'], ['public.analysis_runs.farm_id', 'public.analysis_runs.id'], name=op.f('fk_inspection_plan_items_farm_id_soil_analysis_run_id_analysis_runs'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['farm_id', 'temperature_analysis_run_id'], ['public.analysis_runs.farm_id', 'public.analysis_runs.id'], name=op.f('fk_inspection_plan_items_farm_id_temperature_analysis_run_id_analysis_runs'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['farm_id', 'water_analysis_run_id'], ['public.analysis_runs.farm_id', 'public.analysis_runs.id'], name=op.f('fk_inspection_plan_items_farm_id_water_analysis_run_id_analysis_runs'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_inspection_plan_items')),
    sa.UniqueConstraint('farm_id', 'plan_id', 'pasture_id', 'water_point_id', name=op.f('uq_inspection_plan_items_farm_id_plan_id_pasture_id_water_point_id'), postgresql_nulls_not_distinct=True),
    sa.UniqueConstraint('farm_id', 'plan_id', 'rank', name=op.f('uq_inspection_plan_items_farm_id_plan_id_rank')),
    schema='public'
    )
    op.create_index('ix_inspection_plan_items_farm_plan', 'inspection_plan_items', ['farm_id', 'plan_id'], unique=False, schema='public')



def downgrade():
    op.drop_table('inspection_plan_items', schema='public')
    op.drop_table('inspection_plans', schema='public')
