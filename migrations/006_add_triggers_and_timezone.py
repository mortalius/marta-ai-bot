"""Migration 006: Add scheduled_triggers table and timezone to users."""
from sqlalchemy import create_engine, text


def migrate(database_url: str):
    engine = create_engine(database_url)

    with engine.connect() as conn:
        try:
            conn.execute(text("ALTER TABLE users ADD COLUMN timezone VARCHAR(50)"))
            conn.commit()
        except Exception:
            pass  # Column already exists

    with engine.connect() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS scheduled_triggers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(user_id),
                name VARCHAR(255) NOT NULL,
                action_type VARCHAR(50) NOT NULL,
                action_payload TEXT NOT NULL,
                cron_expression VARCHAR(255),
                next_fire_at DATETIME NOT NULL,
                fire_status VARCHAR(20) NOT NULL DEFAULT 'pending',
                is_active BOOLEAN NOT NULL DEFAULT 1,
                last_fired_at DATETIME,
                fire_count INTEGER NOT NULL DEFAULT 0,
                last_error TEXT,
                max_fires INTEGER,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS idx_trigger_active_fire ON scheduled_triggers(is_active, next_fire_at)"
        ))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS idx_trigger_user_active ON scheduled_triggers(user_id, is_active)"
        ))
        conn.commit()


if __name__ == "__main__":
    import sys
    db_url = sys.argv[1] if len(sys.argv) > 1 else "sqlite:///data/bot_database.db"
    migrate(db_url)
