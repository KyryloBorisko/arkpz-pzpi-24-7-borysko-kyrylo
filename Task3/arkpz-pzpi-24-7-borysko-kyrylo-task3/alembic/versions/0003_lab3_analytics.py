"""Знімки аналітики; параметри зберігаються в наявній system_settings."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0003_lab3_analytics"
down_revision = "0002_lab3_foundation"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('analysis_runs',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('farm_id', sa.Uuid(), nullable=False),
    sa.Column('requested_by', sa.Uuid(), nullable=False),
    sa.Column('pasture_id', sa.Uuid(), nullable=False),
    sa.Column('water_point_id', sa.Uuid(), nullable=True),
    sa.Column('metric_code', sa.String(length=32), nullable=False),
    sa.Column('as_of', sa.DateTime(timezone=True), nullable=False),
    sa.Column('watermark', sa.BigInteger(), nullable=False),
    sa.Column('settings_version', sa.BigInteger(), nullable=False),
    sa.Column('parameters', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('algorithm_version', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
    sa.CheckConstraint("jsonb_typeof(parameters) = 'object'", name=op.f('ck_analysis_runs_parameters_object')),
    sa.CheckConstraint('isfinite(as_of) AND isfinite(created_at)', name=op.f('ck_analysis_runs_finite_times')),
    sa.CheckConstraint('length(btrim(algorithm_version)) > 0', name=op.f('ck_analysis_runs_nonempty_algorithm')),
    sa.CheckConstraint('watermark >= 0 AND settings_version >= 0', name=op.f('ck_analysis_runs_nonnegative_versions')),
    sa.ForeignKeyConstraint(['farm_id', 'pasture_id', 'water_point_id'], ['public.water_points.farm_id', 'public.water_points.pasture_id', 'public.water_points.id'], name=op.f('fk_analysis_runs_farm_id_pasture_id_water_point_id_water_points'), onupdate='RESTRICT', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['farm_id', 'pasture_id'], ['public.pastures.farm_id', 'public.pastures.id'], name=op.f('fk_analysis_runs_farm_id_pasture_id_pastures'), onupdate='RESTRICT', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['farm_id', 'requested_by'], ['public.farm_memberships.farm_id', 'public.farm_memberships.user_id'], name=op.f('fk_analysis_runs_farm_id_requested_by_farm_memberships'), onupdate='RESTRICT', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['farm_id'], ['public.farms.id'], name=op.f('fk_analysis_runs_farm_id_farms'), onupdate='RESTRICT', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['metric_code'], ['public.measurement_types.code'], name=op.f('fk_analysis_runs_metric_code_measurement_types'), onupdate='RESTRICT', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['requested_by'], ['public.users.id'], name=op.f('fk_analysis_runs_requested_by_users'), onupdate='RESTRICT', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_analysis_runs')),
    sa.UniqueConstraint('farm_id', 'id', name=op.f('uq_analysis_runs_farm_id_id')),
    schema='public'
    )
    op.create_index('ix_analysis_runs_farm_created', 'analysis_runs', ['farm_id', 'created_at', 'id'], unique=False, schema='public')
    op.create_table('analysis_findings',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('farm_id', sa.Uuid(), nullable=False),
    sa.Column('run_id', sa.Uuid(), nullable=False),
    sa.Column('period', sa.String(length=8), nullable=False),
    sa.Column('window_start', sa.DateTime(timezone=True), nullable=False),
    sa.Column('window_end', sa.DateTime(timezone=True), nullable=False),
    sa.Column('usable_count', sa.Integer(), nullable=False),
    sa.Column('excluded_count', sa.Integer(), nullable=False),
    sa.Column('minimum', sa.Numeric(precision=14, scale=6), nullable=True),
    sa.Column('maximum', sa.Numeric(precision=14, scale=6), nullable=True),
    sa.Column('mean', sa.Numeric(precision=14, scale=6), nullable=True),
    sa.Column('slope_per_hour', sa.Numeric(precision=24, scale=9), nullable=True),
    sa.Column('trend_delta', sa.Numeric(precision=24, scale=9), nullable=True),
    sa.Column('trend', sa.String(length=24), nullable=False),
    sa.Column('state', sa.String(length=8), nullable=False),
    sa.Column('reason_codes', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('evidence', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.CheckConstraint("(trend = 'INSUFFICIENT_DATA' AND slope_per_hour IS NULL AND trend_delta IS NULL) OR (trend <> 'INSUFFICIENT_DATA' AND slope_per_hour IS NOT NULL AND trend_delta IS NOT NULL)", name=op.f('ck_analysis_findings_trend_shape')),
    sa.CheckConstraint("jsonb_typeof(reason_codes) = 'array' AND jsonb_typeof(evidence) = 'object'", name=op.f('ck_analysis_findings_json_shapes')),
    sa.CheckConstraint("period IN ('daily','weekly')", name=op.f('ck_analysis_findings_period_values')),
    sa.CheckConstraint("state IN ('NORMAL','WARNING','STALE','NO_DATA')", name=op.f('ck_analysis_findings_state_values')),
    sa.CheckConstraint("trend IN ('UP','DOWN','FLAT','INSUFFICIENT_DATA')", name=op.f('ck_analysis_findings_trend_values')),
    sa.CheckConstraint('(usable_count = 0 AND minimum IS NULL AND maximum IS NULL AND mean IS NULL) OR (usable_count > 0 AND minimum IS NOT NULL AND maximum IS NOT NULL AND mean IS NOT NULL AND minimum <= mean AND mean <= maximum)', name=op.f('ck_analysis_findings_statistics_shape')),
    sa.CheckConstraint('isfinite(window_start) AND isfinite(window_end) AND window_start < window_end', name=op.f('ck_analysis_findings_window_order')),
    sa.CheckConstraint('usable_count >= 0 AND excluded_count >= 0', name=op.f('ck_analysis_findings_nonnegative_counts')),
    sa.ForeignKeyConstraint(['farm_id', 'run_id'], ['public.analysis_runs.farm_id', 'public.analysis_runs.id'], name=op.f('fk_analysis_findings_farm_id_run_id_analysis_runs'), onupdate='RESTRICT', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_analysis_findings')),
    sa.UniqueConstraint('run_id', 'period', name=op.f('uq_analysis_findings_run_id_period')),
    schema='public'
    )
    op.create_index('ix_analysis_findings_farm_run', 'analysis_findings', ['farm_id', 'run_id'], unique=False, schema='public')


def downgrade():
    op.drop_table('analysis_findings', schema="public")
    op.drop_table('analysis_runs', schema="public")
