-- 0004_model_pricing.sql
-- Phase 0 / Epic 0.5 — pricing table for cost tracking in agent_runs.
--
-- MiniMax does not expose an Anthropic-Usage-API-equivalent endpoint
-- (confirmed in Team ORCH Scout report). Cost per call must therefore be
-- computed locally from token counts × the rates stored here.
--
-- Schema is provider-agnostic so Voyage / OpenAI embedding pricing can live
-- in the same table later if needed.

create table public.model_pricing (
  model                       text          primary key,
  provider                    text          not null,
  input_per_million_tokens    numeric(10,4),
  output_per_million_tokens   numeric(10,4),
  cache_read_per_million      numeric(10,4),
  cache_write_per_million     numeric(10,4),
  currency                    text          not null default 'USD',
  effective_from              timestamptz   not null default now(),
  notes                       text
);

alter table public.model_pricing enable row level security;

create policy service_role_all_model_pricing
  on public.model_pricing for all
  to service_role using (true) with check (true);

create policy authenticated_read_model_pricing
  on public.model_pricing for select
  to authenticated using (true);

-- Seed rows. NULL prices mean "rate unknown — fill before relying on
-- agent_runs.cost_usd". The orchestrator can still log token counts without
-- a price, and a follow-up migration / update statement can fill these in.

insert into public.model_pricing
  (model, provider, input_per_million_tokens, output_per_million_tokens, notes)
values
  ('MiniMax-M2.7',           'minimax', null, null, 'verify on platform.minimax.io console; fill via migration 0005 or higher'),
  ('MiniMax-M2.7-highspeed', 'minimax', null, null, 'verify on platform.minimax.io console'),
  ('voyage-multilingual-2',  'voyage',  null, null, 'embedding model for Epic 0.3; verify on voyageai.com'),
  ('text-embedding-3-large', 'openai',  null, null, 'embedding model alt; verify on openai.com');
