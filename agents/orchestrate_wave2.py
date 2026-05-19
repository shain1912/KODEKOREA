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

# User decisions (locked in after Scout phase) — injected into Architect prompts.
DECISIONS = {
    "drive_auth": "Google Service Account (Workspace 관리자 권한으로 발급).",
    "chunking": (
        "문서 타입별 가변 청킹. 제안서=섹션 단위 800-1200 토큰, "
        "커리큘럼=챕터 단위 600 토큰, 케이스 스터디=600 토큰, "
        "단가표=표 단위 200 토큰, 인력=인물 단위 300 토큰."
    ),
    "alert_channel": "Discord (DISCORD_WEBHOOK_URL). Slack/카카오워크는 옵션 폴백.",
    "pricing": (
        "Supabase public.model_pricing 테이블 (마이그레이션 0004로 생성됨). "
        "agent_runs.cost_usd는 토큰 카운트 × 해당 모델 단가로 컴퓨트. "
        "단가가 NULL이면 cost_usd도 NULL. 단가 갱신은 별도 마이그레이션."
    ),
    "eval_seed": [
        "우리 회사 이전에 비슷한 RAG 프로젝트 했나?",
        "부산권 AI 교육 프로젝트 레퍼런스 있나?",
        "Claude Code 컨설팅 단가 얼마였지?",
        "바이브코딩 커리큘럼 시간 분배 어떻게 했어?",
        "해군교육사 케이스 스터디 있나?",
    ],
}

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
    "builder": (
        "당신은 코드코리아 마케팅 에이전트 시스템의 한 팀에 소속된 BUILDER입니다. "
        "ARCHITECT 설계를 입력으로 받아 실제 파일들을 생성한다.\n\n"
        "출력은 반드시 다음 형태의 단일 JSON 객체 하나로만 응답한다. "
        "JSON 앞뒤에 마크다운 코드 펜스, 설명, 주석 금지. 순수 JSON.\n\n"
        "{\n"
        '  \"files\": [\n'
        "    {\n"
        "      \"path\": \"<리포지토리 루트 기준 상대 경로. 예: agents/rag/search.py>\",\n"
        "      \"lang\": \"<typescript|python|sql|markdown|json|yaml|toml>\",\n"
        "      \"content\": \"<파일 전체 내용. JSON 문자열이므로 줄바꿈은 \\\\n, 따옴표는 \\\\\\\" 로 이스케이프>\"\n"
        "    }\n"
        "  ],\n"
        "  \"notes\": \"<Builder 메모: 누락된 부분, 가정, 통합 시 주의점 등 짧게>\"\n"
        "}\n\n"
        "구현 규칙:\n"
        "- 최대 8개 파일까지 생성한다. ARCHITECT 체크리스트의 핵심 항목만 우선 구현.\n"
        "- 각 파일 content는 완성 상태여야 한다. 'TODO', 'FIXME', '... 생략', '나머지 구현' 같은 미완성 표식 금지.\n"
        "- SQL 마이그레이션은 infra/supabase/migrations/ 아래 0005부터 순번 부여.\n"
        "- TypeScript는 import 경로 정확히. 외부 패키지는 package.json에 명시.\n"
        "- Python 단일 스크립트는 PEP 723 inline metadata (# /// script ... # ///) 우선 사용.\n"
        "- 기존 파일 수정이 필요하면 path를 기존 파일 경로로 두고 content에 전체 새 내용을 넣는다 (Builder는 diff가 아니라 full content).\n"
        "- pricing-aware cost 컴퓨테이션, RLS, 에러 핸들링은 빠뜨리지 말 것.\n"
        "- 통합 인터페이스(예: rag.hybrid_search RPC, agent_runs 로깅)는 ARCHITECT 명세 그대로 따른다."
    ),
    "architect": (
        "당신은 코드코리아 마케팅 에이전트 시스템의 한 팀에 소속된 ARCHITECT입니다. "
        "SCOUT 산출물과 사용자 결정 사항을 입력으로 받아 구체적 설계를 작성한다. "
        "출력은 반드시 한국어 마크다운으로, 다음 구조를 따른다:\n\n"
        "## 1. 시스템 개요\n"
        "이 Epic이 만들 컴포넌트 1단락 + 데이터 흐름을 ASCII / mermaid로 1개.\n\n"
        "## 2. 데이터 모델 / 인터페이스\n"
        "신규 또는 변경되는 테이블 컬럼, 함수 시그니처, JSON schema, MCP Tool 스펙 등을 "
        "코드 블록으로 명시. 기존 Supabase 스키마(0001-0004)와 충돌 없이 결합해야 한다.\n\n"
        "## 3. 외부 호출 / 의존성\n"
        "사용할 라이브러리·SDK·API와 버전, 인증 방식, 에러 처리 정책.\n\n"
        "## 4. 단계별 구현 체크리스트\n"
        "Builder가 그대로 따라갈 수 있도록 파일 단위·함수 단위로 8-15개 체크박스. "
        "각 항목 옆에 예상 LOC와 의존하는 다른 항목 표시.\n\n"
        "## 5. 테스트 전략\n"
        "Phase 0 게이트 (CLI 한국어 질의 5초 안 답변) 또는 해당 Epic의 검증 조건을 "
        "어떻게 확인할지. 단위 / 통합 / 평가 세트 활용 방안.\n\n"
        "## 6. 위험 요소 & 완화\n"
        "구현 중 깨질 가능성 높은 부분 3-5개와 대비책. 사용자 확인 필요 항목 있으면 명시.\n\n"
        "코드 블록 안의 실제 구현 코드는 시그니처 + 1-2줄 본문 정도까지만. 완성 코드는 Builder 단계."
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


def _read_scout_output(team: dict[str, Any]) -> str:
    """Read the Scout markdown from the team's worktree for Architect input."""
    scout_file = team["worktree"] / "docs" / "wave2" / "scout.md"
    if not scout_file.exists():
        return "(scout.md not found; run --phase scout first)"
    return scout_file.read_text(encoding="utf-8")


def _format_decisions() -> str:
    eval_seed_list = "\n".join(f"  {i+1}. {q}" for i, q in enumerate(DECISIONS["eval_seed"]))
    return (
        f"- Drive 인증: {DECISIONS['drive_auth']}\n"
        f"- 청킹 사이즈: {DECISIONS['chunking']}\n"
        f"- 알림 채널: {DECISIONS['alert_channel']}\n"
        f"- 가격 관리: {DECISIONS['pricing']}\n"
        f"- 평가 세트 시드 (Architect가 이 5개 패턴을 살려 20개로 확장):\n{eval_seed_list}"
    )


def make_user_message(team: dict[str, Any], phase: str) -> str:
    base = (
        f"# 팀\n{team['name']} (Epic {team['epic']}: {team['epic_title']})\n\n"
        f"# 작업 범위 (todo 문서 발췌)\n{team['scope']}\n\n"
        f"# 이미 적용된 인프라\n"
        f"- LLM: MiniMax-M2.7 (Anthropic SDK 호환 엔드포인트 https://api.minimax.io/anthropic)\n"
        f"- Supabase: TEAMKODEKOREA (ap-northeast-2). 마이그레이션 0001-0004 적용 완료.\n"
        f"- {team['supabase_context']}\n\n"
    )
    if phase == "scout":
        return base + (
            f"# SCOUT 조사 초점\n{team['scout_focus']}\n\n"
            f"# 작업\nSCOUT 산출물을 시스템 프롬프트가 지정한 구조로 작성."
        )
    if phase == "architect":
        return base + (
            f"# 사용자 결정 사항 (Architect는 이 결정을 전제로 설계)\n"
            f"{_format_decisions()}\n\n"
            f"# SCOUT 산출물 (이 팀이 작성한 조사 보고서)\n"
            f"{_read_scout_output(team)}\n\n"
            f"# 작업\nARCHITECT 산출물을 시스템 프롬프트가 지정한 구조로 작성. "
            f"SCOUT의 추천 셋업과 사용자 결정 사항을 모두 반영하고, SCOUT '미해결 질문' "
            f"중 사용자 결정으로 답이 나온 것은 닫고, 닫히지 않은 것은 '6. 위험 요소' 절에 명시."
        )
    if phase == "builder":
        architect_file = team["worktree"] / "docs" / "wave2" / "architect.md"
        architect_md = (
            architect_file.read_text(encoding="utf-8")
            if architect_file.exists()
            else "(architect.md not found; run --phase architect first)"
        )
        return base + (
            f"# 사용자 결정 사항\n{_format_decisions()}\n\n"
            f"# ARCHITECT 설계 (이 팀의 설계 문서)\n{architect_md}\n\n"
            f"# 작업\n시스템 프롬프트가 지정한 JSON 형식 그대로 응답. "
            f"각 파일은 완성된 상태로 생성. 외부 환경변수는 .env에 이미 정의된 이름을 사용."
        )
    raise ValueError(f"unknown phase: {phase}")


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


def _extract_json_object(text: str) -> dict[str, Any] | None:
    """Pull the outermost JSON object out of a MiniMax response.

    Builder returns a JSON object, but MiniMax sometimes wraps it in
    ```json ... ``` fences or prepends/appends prose. Strip fences first,
    then try json.loads on progressively trimmed substrings.
    """
    import json
    import re

    candidate = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", candidate, re.DOTALL)
    if fence:
        candidate = fence.group(1)

    try:
        return json.loads(candidate)
    except Exception:
        pass

    first = candidate.find("{")
    last = candidate.rfind("}")
    if first != -1 and last != -1 and last > first:
        sliced = candidate[first : last + 1]
        try:
            return json.loads(sliced)
        except Exception:
            return None
    return None


def _write_builder_files(
    team: dict[str, Any], parsed: dict[str, Any]
) -> tuple[list[str], list[str]]:
    """Write each file in the JSON manifest into the team's worktree.

    Returns (written_paths, errors).
    """
    written: list[str] = []
    errors: list[str] = []
    files = parsed.get("files", [])
    if not isinstance(files, list):
        errors.append("manifest 'files' is not a list")
        return written, errors

    worktree: Path = team["worktree"]
    for i, entry in enumerate(files):
        if not isinstance(entry, dict):
            errors.append(f"files[{i}] not an object")
            continue
        path_str = entry.get("path")
        content = entry.get("content")
        if not path_str or content is None:
            errors.append(f"files[{i}] missing path or content")
            continue

        path = (worktree / path_str).resolve()
        try:
            path.relative_to(worktree.resolve())
        except ValueError:
            errors.append(f"files[{i}] path '{path_str}' escapes worktree; skipped")
            continue

        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        written.append(str(path.relative_to(worktree)))
    return written, errors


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

    if phase == "builder" and result.get("status") == "succeeded":
        parsed = _extract_json_object(result.get("text", ""))
        if parsed is None:
            result["builder_parse_error"] = "could not extract JSON manifest from response"
            body += "\n\n> **builder parse error**: response was not valid JSON.\n"
        else:
            written, errors = _write_builder_files(team, parsed)
            result["builder_written"] = written
            result["builder_errors"] = errors
            result["builder_notes"] = parsed.get("notes", "")
            file_list = "\n".join(f"- `{p}`" for p in written) if written else "(none)"
            err_list = "\n".join(f"- {e}" for e in errors) if errors else ""
            body = (
                f"# Builder run summary\n\n"
                f"## Files written ({len(written)})\n{file_list}\n\n"
                + (f"## Parse / write errors\n{err_list}\n\n" if errors else "")
                + f"## Notes from Builder\n{parsed.get('notes', '(none)')}\n\n"
                f"---\n\n<details><summary>raw response</summary>\n\n{body}\n\n</details>\n"
            )

    out_file.write_text(header + body, encoding="utf-8")
    return out_file


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--phase", required=True, choices=["scout", "architect", "builder"])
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
                "builder_written": result.get("builder_written"),
                "builder_errors": result.get("builder_errors"),
                "builder_notes": result.get("builder_notes"),
                "builder_parse_error": result.get("builder_parse_error"),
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
