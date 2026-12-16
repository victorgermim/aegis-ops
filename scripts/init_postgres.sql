-- Initialize PostgreSQL extensions and isolated schemas for AegisOps
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- Dedicated schema for Google ADK DatabaseSessionService to avoid Alembic autogenerate conflicts
CREATE SCHEMA IF NOT EXISTS adk;
