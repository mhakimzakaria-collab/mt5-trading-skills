# Future deployment architecture (design only, NOT implemented)

This document records the intended direction for remote, always-on and mobile access. **None of it is implemented or deployed.** Each item requires the maintainer's approval and its own security review. MASI must remain **strictly read-only** in every deployment.

## Current separation (implemented)
- **Engine**: `scalpkit.engines`, `scalpkit.decision`. Deterministic analysis on provider-agnostic snapshots.
- **Providers**: `scalpkit.providers`. Live MT5 (Windows, optional extra), saved snapshot, historical CSV, synthetic, and a remote-API placeholder.
- **Consequence**: development, tests, replay and backtesting run anywhere, including Linux cloud environments and CI, without MT5. Only the live provider needs a Windows host with a logged-in terminal.

## Target topology

```mermaid
flowchart LR
    subgraph VPS [Windows VPS - user-controlled]
        MT5[MetaTrader 5 terminal<br/>logged in, read-only use] --> MP[LiveMT5Provider]
        MP --> SVC[MASI service<br/>scheduler + snapshot cache]
        SVC --> API[Read-only MASI REST API]
        SVC --> MCP[Authenticated remote MCP server]
    end
    API -->|HTTPS + auth| MOB[Mobile / browser clients]
    MCP -->|OAuth / token| AI[Claude and other MCP clients]
    API -->|snapshot JSON| RP[RemoteAPIProvider<br/>in cloud dev / CI replay]
```

### 1. Windows VPS
- Dedicated VPS in a reputable region with low latency to the broker. Windows Server with MT5 installed, plus MASI in a virtual environment.
- MT5 stays logged in with **broker credentials stored only on the VPS** (MT5's own storage). Credentials never go to MASI, the repository, the API or clients.
- Hardening: OS updates, firewall (only HTTPS inbound), no RDP exposed publicly (VPN or bastion), least-privilege service account, disk encryption, backups of `state/` only.

### 2. Persistent MT5 connectivity
- A supervisor (Windows service or Task Scheduler) keeps the terminal running and restarts it on failure. MASI checks `terminal_info().connected` before every snapshot and reports `MT5_UNAVAILABLE` instead of stale data.
- The broker clock is re-verified at every snapshot, and observations accumulate across DST seasons (`state/clock_observations.json`).
- Health metrics: quote age, snapshot latency, last successful snapshot, terminal reconnects.

### 3. Read-only MASI REST API
- Endpoints (GET only): `/health`, `/symbols`, `/snapshot/latest`, `/analysis/{symbol}`, `/plans?mode=intelligence|account`, `/charts/{symbol}/{tf}`.
- **No endpoint can place, modify or close orders.** The process imports only the read-only adapter, and the allow-list tests run in its CI.
- **Authentication**: per-user tokens or OAuth. TLS only, rate limiting, audit log. Account-aware data (balance-derived eligibility) returned only to authorised users; raw balances never returned by default.
- Responses carry the snapshot hash, analysis time and provider, so clients can detect staleness.

### 4. Authenticated remote MCP server
- An MCP server exposing *read-only tools* (`scan`, `analyze_symbol`, `trade_plan`, `explain_setup`) backed by the same service.
- **Authentication and scope**: OAuth or per-client tokens, scoped per tool. There is no tool for orders, account changes or credential access.
- Tool outputs always include the read-only disclaimer and the provisional nature of scores.

### 5. Remote market scanning
- Scheduled scans (e.g. every closed M5 candle) produce snapshots and plans, cached and served by the API and MCP.
- Notifications (optional, later): push or e-mail when a plan becomes `ENTRY_READY`. They are informational only, with no trade execution.

### 6. Mobile-accessible analysis and planning
- A mobile-friendly web view of the existing interactive HTML charts and plan reports, served by the API behind authentication.
- Claude mobile / Claude Code mobile can use the remote MCP server for analysis and explanations, and can develop against this repository through cloud sessions using the offline providers.

## Security requirements (all deployments)
- Credentials, account identifiers, balances, private datasets and logs stay **outside the public repository**.
- Deployment configuration (hostnames, tokens, keys) is kept in a private store or secret manager, never committed.
- Strictly read-only: the allow-list proxy is mandatory, and CI keeps the trading-function block tests.
- Threat model and penetration test before any internet exposure. Dependency pinning and update policy.

## Prerequisites before implementation (proposed order)
1. Phase 5 profiling (data volume and caching needs become known).
2. Service layer: scheduler + snapshot cache on top of the providers.
3. REST API (read-only) with authentication and tests.
4. Remote MCP server.
5. VPS hardening and deployment runbook.
6. Mobile web view.
