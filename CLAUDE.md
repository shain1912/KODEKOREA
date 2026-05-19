# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Repository status

This repository is **pre-implementation**. No source code, package manifest, build system, or tests exist yet. The repo currently contains:

- `kodekorea-marketing-agents-todo.md` — the full 12-week roadmap and source of truth for what to build, in Korean. Read it before suggesting architecture or scope.
- `skills-lock.json` + `.agents/skills/` — pinned `caveman` family skills (compression, review, commit, stats). Hashes are tracked; do not hand-edit installed skill files.

When the user asks to "start", "scaffold", or "kick off Phase 0", treat the todo doc as the spec. Do not invent additional epics or rename phases.

## Project intent

KODEKOREA marketing-agent system: a personal monorepo of Claude-powered agents to drive a Korean AI-education/consulting business. Five agent tracks, prioritized:

- **P1 — Lead intelligence** (🔴 revenue-critical): crawl ~30 Korean public-tender sites (나라장터, 학교장터, 부산권 진흥원 등), score fit, push daily TOP-5 to KakaoWork/Slack.
- **P2 — Proposal automation** (🔴): parse HWP/HWPX/PDF RFPs, generate proposal sections via RAG over past proposals, emit HWPX/DOCX/PDF.
- **P3 — AEO + case studies** (🟡): auto-generate case studies, publish with schema.org JSON-LD, monitor whether ChatGPT/Claude/Perplexity/Gemini cite the company.
- **P4 — Certification/bonus-point tracker** (🟢).
- **P5 — Multi-channel content** (optional, post-stabilization).

Phase 0 (Weeks 1–2) is shared infrastructure that all later phases depend on; it must land first.

## Planned architecture (not yet built — decide with user before committing)

Per the todo doc, these are proposed but **not finalized**. The user has marked them as decisions still to confirm — surface tradeoffs, don't pick silently:

- **Monorepo**: pnpm workspace or uv workspace. `apps/`, `packages/`, `agents/`, `mcp-servers/`, `infra/`.
- **Language split**: Python for agents, TypeScript for dashboard + MCP servers (open question — flag if mixing adds friction).
- **DB**: Supabase + `pgvector` (recommended in doc).
- **Agent framework**: Claude Agent SDK vs. Claude Code subagent — explicit open decision in Epic 0.5.
- **Scheduler**: cron / trigger.dev / GitHub Actions.
- **Dashboard**: Next.js + shadcn + Tailwind.
- **Embeddings**: Voyage AI vs. OpenAI `text-embedding-3-large`.
- **Retrieval**: hybrid BM25 + vector with RRF.

Cross-cutting infra defined in Phase 0:
- Company-asset RAG over past proposals, curricula, case studies, personnel pool, pricing.
- A **company-info MCP server** exposing `get_company_profile`, `get_team_members`, `search_past_proposals`, `get_case_study`, `get_pricing_template`. Later phases call this MCP rather than hard-coding company data.
- An `agent_runs` table for execution logging, plus failure webhooks (Slack/KakaoTalk) and an Anthropic Usage API cost dashboard.

## Phase 0 completion gate

CLI query "우리 회사 이전에 비슷한 RAG 프로젝트 했나?" returns answer + source document links in ≤5 seconds. Do not declare Phase 0 done without this.

## Working conventions specific to this project

- **Todo doc is authoritative.** When implementing, quote the specific Epic ID (e.g. `Epic 1.2`) in commits/PRs so progress maps back to the doc. Do not silently re-scope an Epic.
- **NOT-TODO list is binding** (see todo doc §🚫): no cold-email automation, no self-hosted course platform, no Twitter/X automation, no SEO abuse, no parallel build-out of all agents. Build P1 → P2 → P3 in order.
- **Korean-language artifacts.** Proposals, RFPs, tender notices, and many prompts are Korean. Preserve Korean text verbatim; do not translate filenames, schema field names that came from RFPs, or proposal section headings.
- **HWP/HWPX is a first-class output format** for Phase 2 (Korean government proposals require it). Treat it as a hard requirement, not a "nice-to-have export."
- **Solo operator.** The user works alone. Don't propose team processes (code review rotations, on-call) or multi-developer git workflows.

## Caveman skills

The `.agents/skills/` directory holds pinned versions of the `caveman` skill family. `skills-lock.json` records expected SHA-256 hashes. If a skill file's hash drifts from the lock, surface it before using the skill — don't auto-rewrite the lock.
