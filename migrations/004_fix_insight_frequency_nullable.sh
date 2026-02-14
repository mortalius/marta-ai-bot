#!/bin/bash
# Migration 004: Fix insight_generation_frequency to be nullable
# SQLite doesn't support ALTER COLUMN, so we recreate the table.
#
# Usage: bash migrations/004_fix_insight_frequency_nullable.sh [path/to/database.db]

set -euo pipefail

DB_PATH="${1:-data/bot_database.db}"
BACKUP_PATH="${DB_PATH}.bak_$(date +%Y%m%d_%H%M%S)"

# --- Validation ---
if [ ! -f "$DB_PATH" ]; then
    echo "ERROR: Database not found at '$DB_PATH'"
    exit 1
fi

# Check if migration is needed
NEEDS_MIGRATION=$(sqlite3 "$DB_PATH" "
    SELECT COUNT(*) FROM pragma_table_info('users')
    WHERE name = 'insight_generation_frequency' AND \"notnull\" = 1;
")

if [ "$NEEDS_MIGRATION" = "0" ]; then
    echo "Migration not needed: insight_generation_frequency is already nullable."
    exit 0
fi

# --- Backup ---
echo "Creating backup: $BACKUP_PATH"
cp "$DB_PATH" "$BACKUP_PATH"

if [ ! -f "$BACKUP_PATH" ]; then
    echo "ERROR: Backup creation failed."
    exit 1
fi

echo "Backup created successfully."

# --- Migration ---
echo "Running migration: making insight_generation_frequency nullable..."

sqlite3 "$DB_PATH" <<'SQL'
PRAGMA foreign_keys = OFF;

BEGIN TRANSACTION;

-- 1. Create new table with correct schema
CREATE TABLE users_new (
    user_id INTEGER NOT NULL PRIMARY KEY,
    username VARCHAR(255),
    first_name VARCHAR(255),
    last_name VARCHAR(255),
    total_messages INTEGER NOT NULL DEFAULT 0,
    last_message_timestamp DATETIME,
    insight_generation_frequency INTEGER DEFAULT NULL,
    messages_since_last_insight INTEGER NOT NULL DEFAULT 0,
    is_approved BOOLEAN NOT NULL DEFAULT 0,
    is_blocked BOOLEAN NOT NULL DEFAULT 0,
    is_active BOOLEAN NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL
);

-- 2. Copy data (convert 0 to NULL for frequency since 0 is not a valid value)
INSERT INTO users_new (
    user_id, username, first_name, last_name,
    total_messages, last_message_timestamp,
    insight_generation_frequency, messages_since_last_insight,
    is_approved, is_blocked, is_active,
    created_at, updated_at
)
SELECT
    user_id, username, first_name, last_name,
    total_messages, last_message_timestamp,
    CASE WHEN insight_generation_frequency = 0 THEN NULL ELSE insight_generation_frequency END,
    messages_since_last_insight,
    is_approved, is_blocked, is_active,
    created_at, updated_at
FROM users;

-- 3. Drop old table
DROP TABLE users;

-- 4. Rename new table
ALTER TABLE users_new RENAME TO users;

-- 5. Recreate indexes
CREATE INDEX ix_users_user_id ON users (user_id);
CREATE INDEX ix_users_username ON users (username);
CREATE INDEX idx_user_active ON users (is_active);
CREATE INDEX idx_user_last_message ON users (last_message_timestamp);

COMMIT;

PRAGMA foreign_keys = ON;
SQL

MIGRATION_EXIT=$?

if [ $MIGRATION_EXIT -ne 0 ]; then
    echo "ERROR: Migration failed. Restoring from backup..."
    cp "$BACKUP_PATH" "$DB_PATH"
    echo "Database restored from backup."
    exit 1
fi

# --- Verify ---
IS_NULLABLE=$(sqlite3 "$DB_PATH" "
    SELECT COUNT(*) FROM pragma_table_info('users')
    WHERE name = 'insight_generation_frequency' AND \"notnull\" = 0;
")

ROW_COUNT=$(sqlite3 "$DB_PATH" "SELECT COUNT(*) FROM users;")

if [ "$IS_NULLABLE" = "1" ]; then
    echo "Migration successful!"
    echo "  - insight_generation_frequency is now nullable"
    echo "  - Users in table: $ROW_COUNT"
    echo "  - Backup kept at: $BACKUP_PATH"
else
    echo "ERROR: Verification failed. Restoring from backup..."
    cp "$BACKUP_PATH" "$DB_PATH"
    echo "Database restored from backup."
    exit 1
fi
