-- Migration 002: Add last_name column to users table
-- Run: sqlite3 data/bot_database.db < migrations/002_add_last_name.sql

ALTER TABLE users ADD COLUMN last_name VARCHAR(255);
