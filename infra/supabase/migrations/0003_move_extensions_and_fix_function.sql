-- 0003_move_extensions_and_fix_function.sql
-- Resolves Supabase advisor warnings:
--   - extension_in_public (vector, pg_trgm)
--   - function_search_path_mutable (public.set_updated_at)
--
-- pgroonga, pg_net, and pg_jsonschema are intentionally left in `public`:
-- they do not support `ALTER EXTENSION ... SET SCHEMA` (SQLSTATE 0A000).
-- The advisor warnings for those three extensions are accepted as permanent.
--
-- Safe to run on the empty Phase-0 schema. Extension moves rewrite system
-- catalog references but do not touch user data; column types and indexes
-- continue to resolve through the relocated extension objects.

alter extension vector  set schema extensions;
alter extension pg_trgm set schema extensions;

create or replace function public.set_updated_at()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  new.updated_at := now();
  return new;
end;
$$;
