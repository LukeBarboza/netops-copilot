# NetOps Copilot

An AI agent that diagnoses network faults the way an on-call engineer does: it reads an alarm,
checks the devices involved and explains the likely root cause.

> **Status: work in progress.** The simulated network, the MCP server, the agent loop and
> RAG search are built. The approval flow is not.

All devices, sites and faults are fictional. No real network or company data is used.

## What works

- A simulated network with four fault scenarios
- An MCP server with five read-only tools: `list_alarms`, `get_device`, `ping_device`, `run_diagnostic`
  and `search_knowledge`
- An agent that lets Claude choose which tools to call, then returns a structured diagnosis with
  evidence, token usage and cost
- Hybrid RAG (BM25 + local embeddings) over fictional runbooks and past incidents, with a check that
  every cited source was really retrieved
- An allow-list that refuses any command that is not a known diagnostic

## Run it

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
.venv/bin/netops-mcp        # starts the MCP server over stdio
```

### With Claude Code

The repository includes an `.mcp.json`, so Claude Code can use the tools directly. Start `claude` in
this folder, approve the `netops` server and ask it to investigate `ALM-1004`.

### With the built-in agent

The agent calls the Claude API, which is paid:

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
.venv/bin/netops ALM-1004   # diagnose one alarm
.venv/bin/netops --all      # run every scenario and score the root cause
```

It uses Claude Opus 5.6 by default. Set `NETOPS_MODEL` to try another model.

## Retrieval results

`python evals/retrieval.py` compares three search modes on 14 labelled questions:

| Mode | hit@1 | hit@3 | MRR |
|---|---|---|---|
| Keyword (BM25) | 0.93 | 1.00 | 0.96 |
| Vector (bge-small) | 1.00 | 1.00 | 1.00 |
| Hybrid | 0.93 | 1.00 | 0.96 |

The set is small and was written together with the documents, so it is close to saturated. It does
not show that hybrid is better here. Hybrid stays the default because exact terms such as error
codes matter more as the knowledge base grows, and that still has to be measured.

## Roadmap

1. [x] Simulated network and MCP server
2. [x] Agent that investigates an alarm using the tools
3. [x] RAG over runbooks and past incidents
4. [ ] Remediation proposals that require human approval
5. [ ] Evals: root-cause accuracy, cost and latency per alarm
6. [ ] Alarm ingestion with Kafka, dashboard and Docker Compose
