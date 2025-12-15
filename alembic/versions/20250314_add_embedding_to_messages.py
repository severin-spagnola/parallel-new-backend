"""add embedding to messages

Revision ID: 20250314_add_embedding
Revises:
Create Date: 2025-03-14

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = '20250314_add_embedding'
down_revision = None  # Update this to the latest migration ID if you have one
branch_labels = None
depends_on = None


def upgrade():
    # Add embedding column to messages table
    op.add_column('messages', sa.Column('embedding', sa.JSON(), nullable=True))


def downgrade():
    # Remove embedding column from messages table
    op.drop_column('messages', 'embedding')
