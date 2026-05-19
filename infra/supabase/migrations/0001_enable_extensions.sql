-- 0001_enable_extensions.sql
-- Phase 0 / Epic 0.2 — enable Postgres extensions required by Phase 0–1.
-- Idempotent: each statement is a no-op if the extension is already installed.
--
-- Rationale per extension:
--   vector         : embedding storage + HNSW/IVFFlat index (Epic 0.3 RAG)
--   pgroonga       : Korean-aware full-text search; native morphological
--                    tokenization avoids tsvector+mecab setup (Epic 0.3 hybrid search)
--   pg_trgm        : trigram similarity for duplicate-tender detection (Epic 1.2)
--   pg_cron        : in-database scheduler for daily crawl + digest (Phase 1)
--   pg_net         : async HTTP for Slack/KakaoWork webhooks (Epic 0.5)
--   pg_jsonschema  : JSON schema validation for agent_runs payloads (Epic 0.5)

create extension if not exists vector;
create extension if not exists pgroonga;
create extension if not exists pg_trgm;
create extension if not exists pg_cron;
create extension if not exists pg_net;
create extension if not exists pg_jsonschema;
