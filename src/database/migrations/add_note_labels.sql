-- Migration: Add labels JSONB column to user_notes
-- Date: 2026-03-04

ALTER TABLE user_notes ADD COLUMN labels JSONB NOT NULL DEFAULT '[]';
