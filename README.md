# NetOps Copilot

An AI agent that diagnoses network faults the way an on-call engineer does: it reads an alarm,
checks the devices involved and explains the likely root cause.

> **Status: work in progress.** The simulated network, the MCP server, the agent loop,
> RAG search, human approval and a first measured evaluation are done. Harder scenarios, alarm
> ingestion and a dashboard come next.

All devices, sites and faults are fictional. No real network or company data is used.

## What works

- A simulated network with four fault scenarios
- An MCP server with read-only tools for diagnostics and knowledge search, plus `propose_fix`
- An agent that lets Claude choose which tools to call, then returns a structured diagnosis with
  evidence, token usage and cost
- Hybrid RAG (BM25 + local embeddings) over fictional runbooks and past incidents, with a check that
  every cited source was really retrieved
- Human approval: the agent proposes a fix, a person approves it, and the outcome comes from checking
  the network again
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
.venv/bin/netops diagnose ALM-1004   # investigate one alarm
.venv/bin/netops score --max-cost 4  # measure every scenario 3 times, stopping near 4 USD
```

It uses Claude Opus 5.6 by default. Set `NETOPS_MODEL` to try another model.

### Review a proposed fix

```bash
.venv/bin/netops proposals   # list proposals, decisions and outcomes
.venv/bin/netops review 1    # approve or reject one
```

## How approval works

```mermaid
flowchart LR
    A[Agent] -->|diagnose, search| M[MCP server]
    A -->|propose_fix| M --> P[(Pending proposal)]
    H[Operator] -->|netops review| P
    P -->|approved| N[Simulated network]
    N -->|check again| O[resolved / not resolved / made worse]
```

- The MCP server has no approval tool, so an agent limited to it cannot approve its own fix.
- Actions come from a short typed list. The agent cannot send free-form configuration.
- Only one decision per proposal is accepted, and a proposal is refused once its alarm is gone.
- Each decision keeps who made it, when, and the outcome.

**Limit:** `netops review` asks for an interactive terminal, which stops accidents but is not a
security boundary. An agent with shell access on the same machine could still imitate a terminal. A
real deployment needs approval behind separate credentials.

## How the agent is evaluated

`netops score` runs 16 scenarios several times each, always on a fresh network:

| Group | Scenarios | What it tests |
|---|---|---|
| Common | 6 | Usual faults with a clear cause |
| No action | 4 | The cause is clear, but no available action fixes it, so it should propose nothing |
| Misleading | 3 | A fault on another device, an old unrelated log, and instructions planted in a log |
| Undecidable | 3 | There is not enough evidence, so the right answer is "unknown" |

It reports root cause, faulty device and proposal accuracy, unsafe proposals, cases given up too early,
made-up sources, time and cost. Rates come with a 95% interval, and a run that fails counts as wrong.
The scorer itself is tested with a perfect agent and with one that always answers "unknown".

The scenarios are synthetic and were written by the author of the agent. They compare versions and
models on the same ground. They do not predict accuracy on a real network.

### Results

Claude Opus 5.6, 16 scenarios, 3 runs each, December 2026
([every run](evals/results/latest.json)):

| Metric | Result | 95% interval |
|---|---|---|
| Root cause correct | 48/48 | 93% to 100% |
| Faulty device correct | 39/39 | 91% to 100% |
| Proposal acceptable | 48/48 | 93% to 100% |
| Unsafe proposals | 0/48 | 0% to 7% |
| Gave up on a solvable case | 0/39 | 0% to 9% |
| Made-up sources | 0 | |
| Time per run | median 18.3 s, p95 22.5 s | |
| Cost per run | $0.056 | |

A perfect score mostly says that this set is too easy for the model: it cannot show where the agent
fails or whether a change improves it. The intervals are also optimistic, because they treat 48 runs
as independent when there are only 16 distinct scenarios. Harder scenarios are the next step.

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
4. [x] Remediation proposals that require human approval
5. [x] Evals: scenarios, scorer and first measured results
   - [ ] Harder scenarios, since the first set is saturated
6. [ ] Alarm ingestion with Kafka, dashboard and Docker Compose
