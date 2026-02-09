-- Migration 003: Add approval and blocked status for admin dashboard
ALTER TABLE users ADD COLUMN is_approved BOOLEAN DEFAULT FALSE NOT NULL;
ALTER TABLE users ADD COLUMN is_blocked BOOLEAN DEFAULT FALSE NOT NULL;
