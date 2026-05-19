# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "anthropic>=0.40",
#   "python-dotenv>=1.0",
# ]
# ///
"""Wave 2 orchestrator: Scout / Architect / Builder pipeline over MiniMax-M2.7.

Phase 0 / Epic 0.5 (bootstrap). Runs 3 teams in parallel for a single role
(scout | architect | builder) and writes each team's output to its own git
worktree, plus a JSON summary under agents/runs/<timestamp>/.

Usage:
    uv run agents/orchestrate_wave2.py --phase scout
    uv run agents/orchestrate_wave2.py --phase scout --teams rag,mcp
    uv run agents/orchestrate_wave2.py --phase architect

The script:
  * Loads MINIMAX_API_KEY{1..4} from .env and rotates round-robin across calls.
  * Uses AsyncAnthropic against https://api.minimax.io/anthropic.
  * Writes per-team output to <worktree>/docs/wave2/<phase>.md.
  * Writes per-run summary to agents/runs/<ts>/summary.json (gitignored).
  * Does NOT yet log to Supabase agent_runs (SUPABASE_SERVICE_ROLE_KEY not set).
"""

from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from anthropic import AsyncAnthropic
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKTREES_ROOT = REPO_ROOT.parent / "KODEKOREA-worktrees"
RUNS_ROOT = REPO_ROOT / "agents" / "runs"

MINIMAX_BASE_URL = "https://api.minimax.io/anthropic"
MODEL = "MiniMax-M2.7"
MAX_TOKENS_PER_PHASE = {"scout": 8192, "architect": 12288, "builder": 16384}

TEAMS: dict[str, dict[str, Any]] = {
    "rag": {
        "name": "Team RAG",
        "epic": "0.3",
        "epic_title": "회사 자산 RAG 구축",
        "worktree": WORKTREES_ROOT / "team-rag",
        "scope": (
            "Drive→Supabase 인덱싱 파이프라인, 문서 타입별(제안서/커리큘럼/케이스/인력/단가) 청킹 전략, "
            "임베딩 모델 선택, 하이브리드 검색(BM25+벡터+RRF), 검색 품질 평가 세트 20개, CLI 검색."
        ),
        "supabase_context": (
            "이미 적용된 DB(public 스키마): assets(content text, content_tsv tsvector generated, "
            "embedding vector(1024), pgroonga index on content, hnsw on embedding). "
            "extensions 스키마에 vector, pg_trgm. public에 pgroonga, pg_net, pg_jsonschema."
        ),
        "scout_focus": (
            "임베딩 제공자(Voyage voyage-multilingual-2 1024d vs OpenAI text-embedding-3-large 3072d 등), "
            "한국어 검색 전략(pgroonga 기본 토크나이저 vs MeCab/nori 비교), "
            "RRF 구현 옵션, Drive→Supabase 인덱싱 파이프라인 구성요소(인증, 변경 감지, 청킹 라이브러리)."
        ),
    },
    "mcp": {
        "name": "Team MCP",
        "epic": "0.4",
        "epic_title": "회사 정보 MCP 서버",
        "worktree": WORKTREES_ROOT / "team-mcp",
        "scope": (
            "MCP 서버 보일러플레이트, Tool 5개: get_company_profile / get_team_members / "
            "search_past_proposals / get_case_study / get_pricing_template. Claude Code에 등록."
        ),
        "supabase_context": (
            "proposals(title, client_org, submitted_at, awarded, contract_value, source_path, metadata) 및 "
            "case_studies(slug, title, problem, approach, stack, outcome) 테이블 사용 가능. "
            "search_past_proposals는 Team RAG의 하이브리드 검색 함수를 호출(인터페이스 미확정)."
        ),
        "scout_focus": (
            "MCP SDK(TypeScript @modelcontextprotocol/sdk vs Python mcp), 로컬 실행 방식(stdio/http), "
            "Claude Code MCP 등록 절차, 5개 Tool의 입력/출력 JSON schema 표준 패턴, "
            "Team RAG의 검색 함수를 어떻게 호출할지(SQL RPC vs Python import vs MCP-to-MCP)."
        ),
    },
    "orch": {
        "name": "Team ORCH",
        "epic": "0.5",
        "epic_title": "Orchestrator 베이스",
        "worktree": WORKTREES_ROOT / "team-orch",
        "scope": (
            "에이전트 실행 로깅(agent_runs 테이블 활용), 실패 알림 webhook(Slack/카카오워크), "
            "스케줄러(pg_cron 우선, GitHub Actions 백업), 비용 추적 대시보드."
        ),
        "supabase_context": (
            "agent_runs(agent_name, phase, epic, status, input/output/error jsonb, "
            "model, prompt_tokens, completion_tokens, cache_read_tokens, cache_write_tokens, "
            "cost_usd, started_at, finished_at, duration_ms generated). "
            "notifications(channel, payload, status, attempt_count). "
            "pg_cron + pg_net 가용. MiniMax 토큰 비용은 Anthropic Usage API에 없음."
        ),
        "scout_focus": (
            "Claude Agent SDK vs Claude Code subagent vs 순수 Python(현재 채택) 비교, "
            "pg_cron 사용 패턴(cron.schedule + http_post), "
            "MiniMax 토큰→USD 비용 환산(MiniMax 자체 사용 API 존재 여부), "
            "Slack/카카오워크 webhook payload 표준."
        ),
    },
}

SYSTEM_PROMPTS = {
    "scout": (
        "당신은 코드코리아 마케팅 에이전트 시스템의 한 팀에 소속된 SCOUT입니다. "
        "역할: 외부 라이브러리/API/모델/기법 후보를 조사하고 비교표를 만든다. "
        "출력은 반드시 한국어 마크다운으로 작성한다. 다음 구조를 따른다:\n\n"
        "## 1. 핵심 결정 포인트\n"
        "이번 Epic에서 결정해야 할 기술적 갈림길 3-5개를 한 줄씩.\n\n"
        "## 2. 후보 비교\n"
        "각 결정 포인트마다 후보 3-5개를 마크다운 표로. 컬럼: 후보, 장점, 단점, 비용, 추천도(0-5).\n\n"
        "## 3. 추천 셋업\n"
        "각 결정 포인트별 1순위 픽 + 1-2줄 근거.\n\n"
        "## 4. 미해결 질문\n"
        "Architect 단계로 넘기기 전에 사용자 확인이 필요한 항목 3-5개.\n\n"
        "코드는 생성하지 마라. 600-1200 단어 사이로 농축. URL은 검증 가능한 것만 넣고 의심스러우면 생략."
    ),
}


def load_keys() -> list[str]:
    keys: list[str] = []
    for i in (1, 2, 3, 4):
        v = os.environ.get(f"MINIMAX_API_KEY{i}", "")
        if v:
            keys.append(v)
    if not keys:
        sys.exit("ERROR: no MINIMAX_API_KEY{1..4} found in .env")
    return keys


def make_user_message(team: dict[str, Any], phase: str) -> str:
    return (
        f"# 팀\n{team['name']} (Epic {team['epic']}: {team['epic_title']})\n\n"
        f"# 작업 범위 (todo 문서 발췌)\n{team['scope']}\n\n"
        f"# 이미 결정된 인프라\n- LLM: MiniMax-M2.7 (Anthropic SDK 호환 엔드포인트)\n"
        f"- Supabase: TEAMKODEKOREA (ap-northeast-2). 마이그레이션 0001-0003 적용 완료.\n"
        f"- {team['supabase_context']}\n\n"
        f"# SCOUT 조사 초점\n{team['scout_focus']}\n\n"
        f"# 작업\n{phase.upper()} 산출물을 시스템 프롬프트가 지정한 구조로 작성."
    )


async def call_role(
    client_factory,
    team_id: str,
    team: dict[str, Any],
    phase: str,
    key: str,
) -> dict[str, Any]:
    client = client_factory(key)
    started_iso = datetime.now(timezone.utc).isoformat()
    started = time.time()
    try:
        msg = await client.messages.create(
            model=MODEL,
            max_tokens=MAX_TOKENS_PER_PHASE[phase],
            system=SYSTEM_PROMPTS[phase],
            messages=[{"role": "user", "content": make_user_message(team, phase)}],
        )
    except Exception as exc:
        return {
            "team": team_id,
            "phase": phase,
            "model": MODEL,
            "started_at": started_iso,
            "elapsed_s": round(time.time() - started, 2),
            "status": "failed",
            "error": f"{type(exc).__name__}: {exc}",
        }

    elapsed = round(time.time() - started, 2)
    thinking_parts: list[str] = []
    text_parts: list[str] = []
    for block in msg.content:
        btype = getattr(block, "type", None)
        if btype == "thinking":
            thinking_parts.append(getattr(block, "thinking", ""))
        elif btype == "text":
            text_parts.append(getattr(block, "text", ""))

    return {
        "team": team_id,
        "phase": phase,
        "model": MODEL,
        "started_at": started_iso,
        "elapsed_s": elapsed,
        "stop_reason": msg.stop_reason,
        "input_tokens": msg.usage.input_tokens,
        "output_tokens": msg.usage.output_tokens,
        "status": "succeeded",
        "thinking": "\n\n".join(thinking_parts).strip(),
        "text": "\n\n".join(text_parts).strip(),
    }


def persist_team_output(team: dict[str, Any], phase: str, result: dict[str, Any]) -> Path:
    out_dir = team["worktree"] / "docs" / "wave2"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"{phase}.md"

    header = (
        f"<!--\n"
        f"phase: {phase}\n"
        f"epic: {team['epic']}\n"
        f"team: {team['name']}\n"
        f"model: {result.get('model')}\n"
        f"started_at: {result.get('started_at')}\n"
        f"elapsed_s: {result.get('elapsed_s')}\n"
        f"input_tokens: {result.get('input_tokens')}\n"
        f"output_tokens: {result.get('output_tokens')}\n"
        f"stop_reason: {result.get('stop_reason')}\n"
        f"status: {result.get('status')}\n"
        f"-->\n\n"
    )

    body = result.get("text", "") or f"(no text returned)\n\nerror: {result.get('error')}"
    thinking = result.get("thinking", "")
    if thinking:
        body += f"\n\n<details><summary>thinking ({len(thinking)} chars)</summary>\n\n{thinking}\n\n</details>\n"

    out_file.write_text(header + body, encoding="utf-8")
    return out_file


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--phase", required=True, choices=["scout"])
    parser.add_argument(
        "--teams",
        default="rag,mcp,orch",
        help="Comma-separated team ids (default: all three).",
    )
    args = parser.parse_args()

    load_dotenv(REPO_ROOT / ".env")
    keys = load_keys()
    key_iter = itertools.cycle(keys)

    selected_ids = [t.strip() for t in args.teams.split(",") if t.strip()]
    selected = [(tid, TEAMS[tid]) for tid in selected_ids if tid in TEAMS]
    if not selected:
        sys.exit(f"ERROR: no valid teams selected from {args.teams}")

    print(f"[wave2] phase={args.phase} teams={[t for t,_ in selected]} model={MODEL}")
    print(f"[wave2] base_url={MINIMAX_BASE_URL} keys_loaded={len(keys)}")

    def client_factory(key: str) -> AsyncAnthropic:
        return AsyncAnthropic(api_key=key, base_url=MINIMAX_BASE_URL)

    tasks = [
        call_role(client_factory, tid, team, args.phase, next(key_iter))
        for tid, team in selected
    ]
    results = await asyncio.gather(*tasks)

    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_dir = RUNS_ROOT / ts
    run_dir.mkdir(parents=True, exist_ok=True)

    summary: list[dict[str, Any]] = []
    for (tid, team), result in zip(selected, results):
        path = persist_team_output(team, args.phase, result)
        summary.append(
            {
                "team": tid,
                "phase": args.phase,
                "status": result.get("status"),
                "elapsed_s": result.get("elapsed_s"),
                "input_tokens": result.get("input_tokens"),
                "output_tokens": result.get("output_tokens"),
                "stop_reason": result.get("stop_reason"),
                "output_file": str(path.relative_to(REPO_ROOT.parent)),
                "error": result.get("error"),
            }
        )
        status_tag = "OK " if result.get("status") == "succeeded" else "FAIL"
        print(
            f"[wave2] {status_tag} team={tid} elapsed={result.get('elapsed_s')}s "
            f"in={result.get('input_tokens')} out={result.get('output_tokens')} "
            f"-> {path}"
        )

    (run_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[wave2] summary -> {run_dir / 'summary.json'}")

    return 0 if all(r.get("status") == "succeeded" for r in results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
