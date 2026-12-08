"""result batch delivery: one email covering several assignments

A ``result_batch`` job has no single assignment. Each of its packages lists the
assignments it contains in ``items``.

Revision ID: 004
Revises: 003
Create Date: 2026-12-08
"""

from alembic import op
import sqlalchemy as sa


revision = "004"
down_revision = "003"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(sa.text("""
        ALTER TABLE email_jobs
            DROP CONSTRAINT ck_email_jobs_kind,
            ADD CONSTRAINT ck_email_jobs_kind
                CHECK (kind IN ('account', 'result_package', 'result_batch'))
    """))
    op.execute(sa.text("""
        CREATE UNIQUE INDEX uq_email_jobs_active_result_batch
            ON email_jobs (created_by_id)
            WHERE kind = 'result_batch' AND state IN ('queued', 'running')
    """))
    op.execute(sa.text("""
        ALTER TABLE result_packages
            ADD COLUMN items JSONB,
            ADD CONSTRAINT ck_result_packages_items_array
                CHECK (items IS NULL OR jsonb_typeof(items) = 'array')
    """))


def downgrade():
    # Batch jobs cannot be represented in the previous schema.
    op.execute(sa.text("DELETE FROM email_jobs WHERE kind = 'result_batch'"))
    op.execute(sa.text("""
        ALTER TABLE result_packages
            DROP CONSTRAINT IF EXISTS ck_result_packages_items_array,
            DROP COLUMN IF EXISTS items
    """))
    op.execute(sa.text("DROP INDEX IF EXISTS uq_email_jobs_active_result_batch"))
    op.execute(sa.text("""
        ALTER TABLE email_jobs
            DROP CONSTRAINT ck_email_jobs_kind,
            ADD CONSTRAINT ck_email_jobs_kind
                CHECK (kind IN ('account', 'result_package'))
    """))
