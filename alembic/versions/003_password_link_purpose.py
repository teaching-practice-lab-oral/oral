"""password links: purpose and issuing administrator

Accounts no longer receive plaintext passwords by email. Every password is
set through a one-time link, which is either a first-time account setup link
or a reset link, and may be sent by the student (self-service) or an admin.

Revision ID: 003
Revises: 002
Create Date: 2026-11-30
"""

from alembic import op
import sqlalchemy as sa


revision = "003"
down_revision = "002"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(sa.text("""
        ALTER TABLE password_reset_tokens
            ADD COLUMN purpose VARCHAR(16) DEFAULT 'reset' NOT NULL,
            ADD COLUMN issued_by_admin_id INTEGER
                REFERENCES users (id) ON DELETE SET NULL,
            ADD CONSTRAINT ck_password_reset_tokens_purpose
                CHECK (purpose IN ('reset', 'setup'))
    """))


def downgrade():
    op.execute(sa.text("""
        ALTER TABLE password_reset_tokens
            DROP CONSTRAINT IF EXISTS ck_password_reset_tokens_purpose,
            DROP COLUMN IF EXISTS issued_by_admin_id,
            DROP COLUMN IF EXISTS purpose
    """))
