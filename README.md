# kodekorea-agents

코드코리아 마케팅 에이전트 모노레포. 12주 로드맵은 [`kodekorea-marketing-agents-todo.md`](./kodekorea-marketing-agents-todo.md) 참조 (이 문서가 스펙의 단일 진실 소스).

## 모노레포 구조

```
.
├── apps/          # Next.js 대시보드 (Phase 1 후반)
├── packages/      # 공유 라이브러리 (RAG, schema, types)
├── agents/        # Python 에이전트 (크롤러, 스코어링, 제안서)
├── mcp-servers/   # MCP 서버 (company-info, supabase 등)
└── infra/
    └── supabase/
        └── migrations/   # SQL 마이그레이션 (적용 순서대로)
```

## Phase 0 아키텍처

```mermaid
flowchart LR
    subgraph Sources["회사 자산 원본"]
        GD[Google Drive<br/>제안서/커리큘럼/케이스]
    end

    subgraph Supabase["Supabase TEAMKODEKOREA"]
        ASSETS[(assets<br/>+pgvector+pgroonga)]
        PROPS[(proposals)]
        TEND[(tenders)]
        RUNS[(agent_runs)]
        NOTIF[(notifications)]
    end

    subgraph Agents["에이전트 레이어"]
        RAG[Epic 0.3<br/>Hybrid Search<br/>BM25+Vector+RRF]
        MCP[Epic 0.4<br/>company-info MCP<br/>5 tools]
        ORCH[Epic 0.5<br/>Orchestrator<br/>logging + scheduler]
    end

    subgraph Surfaces["인터페이스"]
        CLI[CLI 질의]
        CC[Claude Code]
        FUTURE[Phase 1+<br/>크롤러 / 제안서]
    end

    GD -->|인덱싱 파이프라인| ASSETS
    RAG --> ASSETS
    MCP --> RAG
    MCP --> PROPS
    CLI --> RAG
    CC -->|MCP 프로토콜| MCP
    FUTURE --> ORCH
    ORCH --> RUNS
    ORCH --> NOTIF
```

## 빠른 시작

```bash
# 의존성 (Wave 2부터 실제 설치)
pnpm install

# Supabase 마이그레이션은 Claude Code의 supabase MCP를 통해 적용
# (수동 적용 시: supabase db push --linked --project-ref hpdnfhfpobmrwgxprrhb)
```

## 환경 변수

`.env.example` 복사 후 채움. 필수:

- `ANTHROPIC_API_KEY`
- `SUPABASE_SERVICE_ROLE_KEY` (서버 측 에이전트용)
- `SUPABASE_ANON_KEY` (대시보드용)
- `VOYAGE_API_KEY` 또는 `OPENAI_API_KEY` (Epic 0.3에서 결정)

## Phase 0 완료 게이트

CLI에서 "우리 회사 이전에 비슷한 RAG 프로젝트 했나?" 질의 시 5초 이내에 답변 + 출처 문서 링크 반환. 게이트 미통과 → Phase 1 진입 금지.

## 진행 상황

Epic ID(예: `Epic 1.2`)를 커밋/PR 제목에 포함시켜 todo 문서와 매핑.
