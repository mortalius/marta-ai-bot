"""Migration: convert existing insights to user_memory text format."""

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker


def migrate(database_url: str):
    """Convert insights table data to user_memory entries."""
    engine = create_engine(database_url)

    # Create user_memory table if not exists
    with engine.connect() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS user_memory (
                user_id INTEGER PRIMARY KEY REFERENCES users(user_id),
                memory_text TEXT NOT NULL DEFAULT '',
                updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """))
        conn.commit()

    # Add agent_session_id to users if not exists
    with engine.connect() as conn:
        try:
            conn.execute(text("ALTER TABLE users ADD COLUMN agent_session_id VARCHAR(255)"))
            conn.commit()
        except Exception:
            pass  # Column already exists

    # Migrate insights → memory_text
    Session = sessionmaker(bind=engine)
    session = Session()

    try:
        rows = session.execute(text(
            "SELECT DISTINCT user_id FROM insights WHERE is_active = 1"
        )).fetchall()

        for (user_id,) in rows:
            insights = session.execute(text(
                "SELECT category, insight_value FROM insights "
                "WHERE user_id = :uid AND is_active = 1 "
                "ORDER BY category, confidence_score DESC"
            ), {"uid": user_id}).fetchall()

            if not insights:
                continue

            lines = []
            for category, value in insights:
                lines.append(f"- [{category}] {value}")

            memory_text = "\n".join(lines)

            existing = session.execute(text(
                "SELECT user_id FROM user_memory WHERE user_id = :uid"
            ), {"uid": user_id}).fetchone()

            if existing:
                session.execute(text(
                    "UPDATE user_memory SET memory_text = :text, updated_at = CURRENT_TIMESTAMP "
                    "WHERE user_id = :uid"
                ), {"text": memory_text, "uid": user_id})
            else:
                session.execute(text(
                    "INSERT INTO user_memory (user_id, memory_text, updated_at) "
                    "VALUES (:uid, :text, CURRENT_TIMESTAMP)"
                ), {"uid": user_id, "text": memory_text})

        session.commit()
        print(f"Migrated {len(rows)} users' insights to user_memory")

    finally:
        session.close()


if __name__ == "__main__":
    import sys
    db_url = sys.argv[1] if len(sys.argv) > 1 else "sqlite:///data/bot_database.db"
    migrate(db_url)
