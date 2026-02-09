-- Migration 001: Add first_name column to users table
-- Run: sqlite3 data/bot_database.db < migrations/001_add_first_name.sql

ALTER TABLE users ADD COLUMN first_name VARCHAR(255);
