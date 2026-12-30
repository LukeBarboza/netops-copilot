# NetOps Copilot

An AI agent that diagnoses network faults the way an on-call engineer does: it reads an alarm,
checks the devices involved and explains the likely root cause.

![An alarm arrives, the agent investigates it, and a person approves the fix](docs/demo.gif)

All devices, sites and faults are fictional. No real network or company data is used.

## Try it

You need Docker. No API key and no account:

```bash
docker compose up --build
```

Open http://localhost:8000. Four alarms arrive over about 20 seconds and take under a minute to be
investigated. Approve the fix for `sw-dist-02` and watch the network recover. To start again:
`docker compose down -v`.

**What is recorded and what is live.** By default, Claude's decisions are replayed from four real
investigations, so the demo is free. Kafka, the MCP tool calls, the RAG search, the proposals and the
approval all run live. To let Claude decide for real, using the paid API:

```bash
NETOPS_AGENT=api ANTHROPIC_API_KEY=... docker compose up --build
```

## Architecture

```mermaid
flowchart LR
    F[Alarm feed] --> K[[Kafka]] --> W[Worker: Claude agent]
    W -->|tools and search| M[MCP server] --> N[Simulated network]
    M --> R[(Runbooks and incidents)]
    W -->|progress and diagnosis| D[(SQLite)]
    M -->|proposed fix| D
    D <--> B[Dashboard]
    H[Operator] -->|approve or reject| B
```

- **At-least-once delivery.** The worker commits an alarm only after its result is stored. If it
  crashes midway, the alarm is investigated again, without a second proposal. Repeated alarms are
  skipped.
- **Invalid messages** go to a dead-letter topic, so they cannot block the queue.
- **The dashboard** treats alarm and model text as plain text and refuses decisions sent by other
  websites.

## What works

- A simulated network with four fault scenarios
- An MCP server with read-only tools for diagnostics and knowledge search, plus `propose_fix`
- An agent that lets Claude choose which tools to call, then returns a structured diagnosis with
  evidence, token usage and cost
- Hybrid RAG (BM25 + local embeddings) over fictional runbooks and past incidents, with a check that
  every cited source was really retrieved
- Human approval: the agent proposes a fix, a person approves it, and the outcome comes from checking
  the network again
- Alarm ingestion through Kafka and a dashboard to follow the agent and decide on its fixes
- An allow-list that refuses any command that is not a known diagnostic

## Run it without Docker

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

The evaluation can also run through your own local Claude Code login, without the paid API:

```bash
.venv/bin/netops score --set hard --claude-code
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
    H[Operator] -->|dashboard or netops review| P
    P -->|approved| N[Simulated network]
    N -->|check again| O[resolved / not resolved / made worse]
```

- The MCP server has no approval tool, so an agent limited to it cannot approve its own fix.
- Actions come from a short typed list. The agent cannot send free-form configuration.
- Only one decision per proposal is accepted, and a proposal is refused once its alarm is gone.
- Each decision keeps who made it, when, and the outcome.

**Limit:** the dashboard has no login and listens only on this computer, and `netops review` asks for
an interactive terminal. Both stop accidents but are not a security boundary. An agent with shell access on
the same machine could still approve its own fix. A real deployment needs approval behind separate credentials.

## How the agent is evaluated

`netops score` runs a set of scenarios several times each, always on a fresh network. The basic set
has 16:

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

### Basic set

Claude Opus 5.6, 16 scenarios, 3 runs each, December 2026
([every run](evals/results/basic.json)):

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
as independent when there are only 16 distinct scenarios.

### Hard set

So I wrote 14 harder scenarios, where the most visible clue points to the wrong answer. The expected
answers were committed before the first measurement and have not changed since.

| Group | Scenarios | What it tests |
|---|---|---|
| Upstream | 4 | The alarm is on one device and the fault is on another |
| Two faults | 3 | A second, real problem is present but did not cause the alarm |
| Lookalike | 4 | The symptoms match the runbook of a different fault |
| Undecidable | 3 | A familiar story fits, but the evidence that would prove it is missing |

Before any change, 3 runs per scenario:

| Metric | Opus 5.6 | Haiku 5.5 |
|---|---|---|
| Root cause correct | 42/42 | 42/42 |
| Faulty device correct | 33/33 | 32/33 |
| Proposal acceptable | 42/42 | 38/42 |
| Unsafe proposals | 0/42 | 2/42 |

Haiku found the cause but sometimes chose the wrong fix. Twice it proposed a remote restart of a
radio that was unreachable. I then changed two things: remote actions on an unreachable device are
now refused, and the tool description says what each action can fix.

| Haiku 5.5, 3 runs per scenario | Before | After |
|---|---|---|
| Root cause correct | 42/42 | 39/42 |
| Faulty device correct | 32/33 | 28/33 |
| Proposal acceptable | 38/42 | 37/42 |
| Unsafe proposals | 2/42 | 0/42 |

**The change did not improve overall accuracy.** The rule in code makes that unsafe restart
impossible, but the clearer description did not measurably help. The lower cause and device scores
may be noise or a small regression: this sample cannot tell them apart. After the change, one more
run per scenario found no errors for Opus on the hard set (14/14) or Haiku on the basic set (16/16).

What I take from it: a safety rule belongs in code, not in a prompt, and a single good run proves
little. Opus still gets every scenario right, so this set separates models but does not yet show the
limits of the larger one.

The hard set ran through Claude Code, which has its own agent loop, so do not compare its times with
the API results above. Every run, including a first single-run pilot, is in
[evals/results](evals/results).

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
5. [x] Evals: basic and hard scenarios, scorer and measured results for two models
6. [x] Alarm ingestion with Kafka, dashboard and Docker Compose
