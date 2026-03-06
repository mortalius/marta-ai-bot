-- Migration: Change user_id from INTEGER to BIGINT
-- Reason: Telegram user IDs can exceed int32 range (max 2,147,483,647)
-- Example: user_id 5257291845 causes "value out of int32 range"

ALTER TABLE users ALTER COLUMN user_id TYPE BIGINT;
ALTER TABLE conversations ALTER COLUMN user_id TYPE BIGINT;
ALTER TABLE user_memory ALTER COLUMN user_id TYPE BIGINT;
ALTER TABLE events ALTER COLUMN user_id TYPE BIGINT;
ALTER TABLE scheduled_triggers ALTER COLUMN user_id TYPE BIGINT;
ALTER TABLE user_notes ALTER COLUMN user_id TYPE BIGINT;
ALTER TABLE agent_message_history ALTER COLUMN user_id TYPE BIGINT;
ALTER TABLE user_narrative ALTER COLUMN user_id TYPE BIGINT;
ALTER TABLE user_episodes ALTER COLUMN user_id TYPE BIGINT;
