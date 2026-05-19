-- 0002_core_schema.sql
-- Phase 0 / Epic 0.2 — core tables for KODEKOREA agent system.
-- Depends on 0001_enable_extensions.sql (vector, pgroonga, pg_trgm, pg_jsonschema).
--
-- Embedding dim is parameterized via a single constant in the assets table.
-- Default 1024 matches Voyage AI voyage-3 / voyage-multilingual-2.
-- If switching to OpenAI text-embedding-3-large (3072), a follow-up migration
-- must `alter column embedding type vector(3072)` and rebuild the HNSW index.

------------------------------------------------------------------------
-- assets — RAG-indexed company knowledge chunks
--   one row per chunk. parent document tracked via source_path + chunk_index.
------------------------------------------------------------------------
create table public.assets (
  id              uuid primary key default gen_random_uuid(),
  source_path     text not null,
  source_kind     text not null check (source_kind in (
                    'proposal', 'curriculum', 'case_study',
                    'personnel', 'pricing', 'company_profile', 'other'
                  )),
  title           text,
  chunk_index     int  not null default 0,
  content         text not null,
  content_tsv     tsvector generated always as (to_tsvector('simple', coalesce(content, ''))) stored,
  embedding       vector(1024),
  metadata        jsonb not null default '{}'::jsonb,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  unique (source_path, chunk_index)
);

create index assets_embedding_hnsw_idx
  on public.assets using hnsw (embedding vector_cosine_ops);

create index assets_pgroonga_idx
  on public.assets using pgroonga (content);

create index assets_source_kind_idx on public.assets (source_kind);
create index assets_metadata_gin_idx on public.assets using gin (metadata);

------------------------------------------------------------------------
-- proposals — past proposals (RFP responses) we authored
------------------------------------------------------------------------
create table public.proposals (
  id              uuid primary key default gen_random_uuid(),
  title           text not null,
  client_org      text,
  submitted_at    date,
  awarded         boolean,
  contract_value  numeric(14, 2),
  source_path     text,
  metadata        jsonb not null default '{}'::jsonb,
  created_at      timestamptz not null default now()
);

create index proposals_submitted_at_idx on public.proposals (submitted_at desc);

------------------------------------------------------------------------
-- tenders — crawled public-tender notices (Phase 1 lead intelligence)
------------------------------------------------------------------------
create table public.tenders (
  id              uuid primary key default gen_random_uuid(),
  source_site     text not null,           -- e.g. 'g2b.go.kr', 's2b.kr'
  external_id     text,                    -- site-native notice id
  url             text not null,
  title           text not null,
  agency          text,
  region          text,
  budget          numeric(14, 2),
  deadline        timestamptz,
  posted_at       timestamptz,
  raw_payload     jsonb not null default '{}'::jsonb,
  fit_score       int check (fit_score between 0 and 100),
  fit_reason      text,
  recommended_action text,
  status          text not null default 'new' check (status in (
                    'new', 'reviewed', 'pursuing', 'submitted', 'won', 'lost', 'skipped'
                  )),
  url_hash        text generated always as (encode(digest(url, 'sha256'), 'hex')) stored,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  unique (source_site, external_id),
  unique (url_hash)
);

create index tenders_deadline_idx on public.tenders (deadline);
create index tenders_fit_score_idx on public.tenders (fit_score desc nulls last);
create index tenders_status_idx on public.tenders (status);
create index tenders_title_trgm_idx on public.tenders using gin (title gin_trgm_ops);
create index tenders_pgroonga_idx on public.tenders using pgroonga (title);

------------------------------------------------------------------------
-- case_studies — auto-generated reference cases (Phase 3)
------------------------------------------------------------------------
create table public.case_studies (
  id              uuid primary key default gen_random_uuid(),
  slug            text not null unique,
  title           text not null,
  client_org      text,
  problem         text,
  approach        text,
  stack           text[],
  outcome         text,
  metadata        jsonb not null default '{}'::jsonb,
  published_at    timestamptz,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now()
);

------------------------------------------------------------------------
-- agent_runs — execution log for every agent invocation
------------------------------------------------------------------------
create table public.agent_runs (
  id              uuid primary key default gen_random_uuid(),
  agent_name      text not null,            -- e.g. 'lead.crawler.g2b', 'proposal.section.budget'
  phase           text,                     -- 'phase-0', 'phase-1', ...
  epic            text,                     -- e.g. 'epic-1.3'
  status          text not null default 'started' check (status in (
                    'started', 'succeeded', 'failed', 'cancelled'
                  )),
  input           jsonb not null default '{}'::jsonb,
  output          jsonb,
  error           text,
  model           text,                     -- e.g. 'claude-opus-4-7'
  prompt_tokens   int,
  completion_tokens int,
  cache_read_tokens int,
  cache_write_tokens int,
  cost_usd        numeric(10, 6),
  started_at      timestamptz not null default now(),
  finished_at     timestamptz,
  duration_ms     int generated always as
                    (case when finished_at is not null
                          then (extract(epoch from (finished_at - started_at)) * 1000)::int
                          else null end) stored
);

create index agent_runs_agent_name_idx on public.agent_runs (agent_name, started_at desc);
create index agent_runs_status_idx on public.agent_runs (status, started_at desc);
create index agent_runs_started_at_idx on public.agent_runs (started_at desc);

------------------------------------------------------------------------
-- notifications — outbound messages to KakaoWork / Slack / KakaoTalk
------------------------------------------------------------------------
create table public.notifications (
  id              uuid primary key default gen_random_uuid(),
  channel         text not null check (channel in ('slack', 'kakaowork', 'kakaotalk', 'email')),
  payload         jsonb not null,
  related_table   text,                     -- 'tenders' | 'agent_runs' | ...
  related_id      uuid,
  status          text not null default 'pending' check (status in (
                    'pending', 'sent', 'failed'
                  )),
  attempt_count   int not null default 0,
  last_error      text,
  sent_at         timestamptz,
  created_at      timestamptz not null default now()
);

create index notifications_status_idx on public.notifications (status, created_at);

------------------------------------------------------------------------
-- updated_at trigger helper
------------------------------------------------------------------------
create or replace function public.set_updated_at()
returns trigger language plpgsql as $$
begin
  new.updated_at := now();
  return new;
end;
$$;

create trigger assets_set_updated_at
  before update on public.assets
  for each row execute function public.set_updated_at();

create trigger tenders_set_updated_at
  before update on public.tenders
  for each row execute function public.set_updated_at();

create trigger case_studies_set_updated_at
  before update on public.case_studies
  for each row execute function public.set_updated_at();

------------------------------------------------------------------------
-- RLS — solo operator, but enable defensively per CLAUDE.md.
-- Default: deny anon, allow service_role (used by agents) and authenticated owner.
------------------------------------------------------------------------
alter table public.assets         enable row level security;
alter table public.proposals      enable row level security;
alter table public.tenders        enable row level security;
alter table public.case_studies   enable row level security;
alter table public.agent_runs     enable row level security;
alter table public.notifications  enable row level security;

create policy service_role_all_assets        on public.assets        for all to service_role using (true) with check (true);
create policy service_role_all_proposals     on public.proposals     for all to service_role using (true) with check (true);
create policy service_role_all_tenders       on public.tenders       for all to service_role using (true) with check (true);
create policy service_role_all_case_studies  on public.case_studies  for all to service_role using (true) with check (true);
create policy service_role_all_agent_runs    on public.agent_runs    for all to service_role using (true) with check (true);
create policy service_role_all_notifications on public.notifications for all to service_role using (true) with check (true);

create policy authenticated_read_assets        on public.assets        for select to authenticated using (true);
create policy authenticated_read_proposals     on public.proposals     for select to authenticated using (true);
create policy authenticated_read_tenders       on public.tenders       for select to authenticated using (true);
create policy authenticated_read_case_studies  on public.case_studies  for select to authenticated using (true);
create policy authenticated_read_agent_runs    on public.agent_runs    for select to authenticated using (true);
create policy authenticated_read_notifications on public.notifications for select to authenticated using (true);
