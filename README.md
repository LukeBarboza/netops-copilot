# NetOps Copilot

An AI agent that diagnoses network faults the way an on-call engineer does: it reads an alarm,
checks the devices involved and explains the likely root cause.

> **Status: work in progress.** The simulated network, the MCP server and the agent loop are
> built. RAG and the approval flow are not.

All devices, sites and faults are fictional. No real network or company data is used.

## What works

- A simulated network with four fault scenarios
- An MCP server with four read-only tools: `list_alarms`, `get_device`, `ping_device`, `run_diagnostic`
- An agent that lets Claude choose which tools to call, then returns a structured diagnosis with
  evidence, token usage and cost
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

## Roadmap

1. [x] Simulated network and MCP server
2. [x] Agent that investigates an alarm using the tools
3. [ ] RAG over runbooks and past incidents
4. [ ] Remediation proposals that require human approval
5. [ ] Evals: root-cause accuracy, cost and latency per alarm
6. [ ] Alarm ingestion with Kafka, dashboard and Docker Compose
