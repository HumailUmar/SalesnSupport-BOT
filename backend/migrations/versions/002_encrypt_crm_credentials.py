"""Encrypt CRM credentials in IntegrationConfig

Revision ID: 002_encrypt_crm_credentials
Revises: 001_engine_room

"""
from typing import Sequence, Union
import json
from alembic import op
import sqlalchemy as sa

from src.services.security.crypto_service import CryptoService

# revision identifiers, used by Alembic.
revision: str = '002_encrypt_crm_credentials'
down_revision: Union[str, None] = '001_engine_room'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Set up DB connection
    connection = op.get_bind()
    crypto = CryptoService()
    
    # Check if integration_configs table exists before querying
    # This migration is meant for future data migration when the table exists
    table_exists = connection.execute(
        sa.text("""
            SELECT EXISTS (
                SELECT FROM information_schema.tables 
                WHERE table_schema = 'public' 
                AND table_name = 'integration_configs'
            );
        """)
    ).scalar()
    
    if not table_exists:
        # Table doesn't exist yet, skip this migration
        return
    
    # Select integration_configs where provider is crm (or similar)
    # We will iterate through all of them and encrypt any plain text credentials
    results = connection.execute(
        sa.text("SELECT id, config_data FROM integration_configs")
    ).fetchall()
    
    for row in results:
        config_id, config_data_str = row
        if not config_data_str:
            continue
            
        try:
            data = json.loads(config_data_str)
            updated = False
            
            # Common credential fields to encrypt
            for field in ['password', 'secret', 'token', 'api_key']:
                if field in data and data[field] and not data[field].startswith('gAAAAAB'): # Fernet tokens usually start with gAAAAAB
                    data[field] = crypto.encrypt(data[field])
                    updated = True
                    
            if updated:
                connection.execute(
                    sa.text("UPDATE integration_configs SET config_data = :data WHERE id = :id"),
                    {"data": json.dumps(data), "id": config_id}
                )
        except Exception:
            pass


def downgrade() -> None:
    # Decrypt the credentials
    connection = op.get_bind()
    crypto = CryptoService()
    
    # Check if integration_configs table exists before querying
    table_exists = connection.execute(
        sa.text("""
            SELECT EXISTS (
                SELECT FROM information_schema.tables 
                WHERE table_schema = 'public' 
                AND table_name = 'integration_configs'
            );
        """)
    ).scalar()
    
    if not table_exists:
        # Table doesn't exist, skip this downgrade
        return
    
    results = connection.execute(
        sa.text("SELECT id, config_data FROM integration_configs")
    ).fetchall()
    
    for row in results:
        config_id, config_data_str = row
        if not config_data_str:
            continue
            
        try:
            data = json.loads(config_data_str)
            updated = False
            
            for field in ['password', 'secret', 'token', 'api_key']:
                if field in data and data[field] and data[field].startswith('gAAAAAB'):
                    data[field] = crypto.decrypt(data[field])
                    updated = True
                    
            if updated:
                connection.execute(
                    sa.text("UPDATE integration_configs SET config_data = :data WHERE id = :id"),
                    {"data": json.dumps(data), "id": config_id}
                )
        except Exception:
            pass
