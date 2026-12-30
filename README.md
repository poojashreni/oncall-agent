# On-call incident agent

[![Tests](https://github.com/poojashreni/oncall-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/poojashreni/oncall-agent/actions/workflows/tests.yml)

A small web shop runs on Kubernetes and gets broken on purpose. An AI agent finds the cause, shows its evidence and suggests a fix, and changes nothing until a person approves.

![The dashboard: a problem is reported, the agent finds a wrong database password, a person approves, and the shop is healthy again](docs/demo.gif)

*Five pictures from one real case, with the waiting time cut out.*

**Result.** On 20 new faults the agent named the right service and cause 17 times, and it raised no false alarm in 5 healthy cases. The same model without tools, given all the data and one question, did about as well (18 of 20, one false alarm). [More about this test](#how-often-is-it-right)

**Status.** Ready: the demo shop on a local Kubernetes with metrics and traces, a program that breaks and restores it, a read-only MCP server, a search over repair guides, the agent with approval and repair, a dashboard, the evaluation, and automatic tests on GitHub.

## The demo shop

```
traffic -> storefront -> catalog -> Postgres
                |                     ^
                +-----> orders -------+   (orders also asks catalog for the price)
```

Three FastAPI services, one Postgres database and a small program that plays the customers.

## Run it

Needs Docker and [uv](https://docs.astral.sh/uv/).

```bash
docker compose up --build -d              # start (or: docker-compose up --build -d)
curl localhost:8080/products              # browse
uv run pytest                             # unit tests
uv run pytest -m integration tests/integration/test_running_shop.py
docker compose down                       # stop
```

The default database password in `compose.yaml` is for local use only. Set `SHOP_DB_PASSWORD` to change it.

## Run it on Kubernetes

Tested with OrbStack on an M1 Mac. The scripts use the `orbstack` cluster unless you set `KUBE_CONTEXT`. Another cluster also needs the `oncall-shop:v1` image loaded into it, see `.github/workflows/tests.yml` for an example with kind.

```bash
./scripts/monitoring-up.sh          # Prometheus and Jaeger
./scripts/shop-up.sh                # build and start the shop
./scripts/agent-access.sh           # accounts for looking and for fixing, needed by the live tests
./scripts/agent-db-up.sh            # repair guides, needed by the live tests
./scripts/forward.sh                # leave this open
uv run pytest -m integration        # in a second terminal
./scripts/shop-down.sh              # remove the shop
```

`uv run pytest -m integration` also breaks and restores the shop five times, which takes a few minutes. Skip that part with `--ignore tests/integration/test_faults_live.py`.

While `forward.sh` runs: shop on http://localhost:8080/products, metrics on http://localhost:9090, traces on http://localhost:16686.

The shop sends OpenTelemetry data straight to Prometheus and Jaeger. Prometheus also reads memory and CPU from Kubernetes. Every log line of a request carries its `trace_id`.

## Break it

```bash
uv run python -m faults list
uv run python -m faults break wrong-password
uv run python -m faults restore
```

A fault counts only when customers feel it for at least 8 seconds. Nothing in the cluster says that it was planted. Only one fault can be active at a time.

## Investigate it with any MCP app

The MCP server gives an AI app seven read-only tools: `list_services`, `get_service_details`, `get_events`, `get_logs`, `get_metrics`, `get_traces` and `search_guides`.

```bash
./scripts/agent-access.sh               # create the accounts, renew every 24 hours
./scripts/agent-db-up.sh                # Postgres with pgvector, and the repair guides
uv run python -m oncall.server          # the command an MCP app starts, see .mcp.json
```

It uses its own Kubernetes account, which cannot read Secrets, change anything or run commands in a pod. Kubernetes enforces this, not only the code. Values that look secret are also removed from every answer.

### Searching the repair guides

`guides/` holds 15 short guides on how to confirm and fix common faults. They describe faults in general and never name a service of this shop. The search joins two rankings in one SQL query: matching words, where rare words count more, and embeddings from a small local model (`bge-small-en-v1.5`, 64 MB, downloaded on first use). It needs no API key.

Right guide found, on 15 questions that were not used to make choices:

| Search | First place | In the first three |
|---|---|---|
| Words only | 9 of 15 | 14 of 15 |
| Embeddings only | 7 of 15 | 11 of 15 |
| **Both (used)** | **10 of 15** | **14 of 15** |

Measure again with `uv run python -m evals.guide_search`. This is a small test, and the guides and the questions have the same author, so real questions may be harder. The numbers come from the second run on these questions. An earlier version without the weight for rare words had 12 and 15 of 15 here, but was worse on the 25 questions used for choosing, so it was not kept.

## Let the agent investigate

Put a [Gemini API key](https://aistudio.google.com/apikey) into `.env`, see `.env.example`. On Google's free plan, what the agent sends may be used to improve Google's products. It only sends data from this demo shop.

```bash
uv run python -m faults break wrong-password
uv run python -m oncall investigate "Customers cannot see any products"
uv run python -m oncall approve <incident> <change>     # or reject; both are printed for you
```

```
first look -> think <-> use a tool
                |
             diagnosis -> check the proof -> wait for a person -> repair -> check the shop
```

- **Limits.** At most 12 tool calls and about 300,000 tokens. After that the agent must answer. "Nothing is wrong" and "I don't know" are allowed answers.
- **Proof.** Every quote must appear in the tool result it names. The code checks this, and a wrong quote is sent back. This stops invented quotes, not wrong conclusions.
- **Approval.** It belongs to one exact change, shown as "from ... to ...". If the shop is different by then, nothing happens.
- **Fixes.** Only six kinds: restore a password or a setting, go back to the last version, change the number of copies or a limit, restart. The fix runner has its own Kubernetes account and the model cannot reach it. The model never sees a password.
- **Interruptions.** The state is saved in Postgres after every step. `uv run python -m oncall continue <incident>` goes on after a crash or a used-up quota.

The live test `tests/integration/test_agent_live.py` breaks and repairs the shop in all five ways through this whole path, with prepared answers in place of the model. It proves the path, not how clever the model is. That is measured separately, see [How often is it right?](#how-often-is-it-right)

## The dashboard

```bash
./scripts/dashboard.sh      # needs Node 22, then open http://localhost:8090
```

React and TypeScript, served by a small FastAPI program. It shows every step of the agent while it works. The quotes that prove the diagnosis are marked in yellow inside the original logs and measurements, and Approve sends the id of exactly the change on the screen.

It has no login, so it listens only on this computer. Requests that come from other websites or for another host name are refused. One incident is worked on at a time.

Web tests: `cd web && npm test`

## How often is it right?

35 cases: 30 faults and 5 healthy situations. 10 faults were used to improve the agent. The other 25 cases ran once, on 30 December 2026, after the last change to the agent. Model: `gemini-3.5-flash-lite`.

The comparison is the same model without tools. It gets everything the tools can show at once and one question.

| 25 test cases | Agent with tools | Same model, one question |
|---|---|---|
| Right service and right cause | 17 of 20 (64% to 95%) | 18 of 20 (70% to 97%) |
| Wrong answer | 2 of 20 | 1 of 20 |
| Said that it does not know | 1 of 20 | 1 of 20 |
| Healthy shop recognised | 5 of 5 (57% to 100%) | 4 of 5 (38% to 96%) |
| Suggested repair worked | 14 of 14 (78% to 100%) | not measured |
| Shop repaired, of all faults | 14 of 20 (48% to 85%) | not measured |
| Seconds per case, median | 28 | 9 |
| Tokens per case, median | 22,833 | 38,128 |

In brackets: where the true value probably lies (95%), because there are few cases.

**What this shows**

- **The tools did not make the diagnosis better.** Both were right in 22 of 25 cases. In a shop this small, everything fits into one question. A large system would not fit, but this test does not show how the agent would do there.
- **The agent read less and took longer.** It needed about 40% fewer tokens in the median case and about three times the time.
- **Repairs were safe but not complete.** Every repair it suggested worked. For three faults it named the right cause but suggested no repair.

**Where the agent was wrong**

| Fault | What happened |
|---|---|
| Wrong port, catalog | It said "healthy". The wrong port and a rising error rate were both in its results, and it overlooked them. |
| Wrong port, storefront | It said "healthy" because there were no errors. There were none because no request reached the shop any more. It never looked at the settings of the storefront. The comparison was wrong here too. |
| Too few database connections | It found the error in the log, but suggested a memory limit that was already set. The check refused its answers three times, so it ended with "I don't know". |

The check on quotes did not stop the two wrong "healthy" answers. Their quotes were real, but the conclusion was wrong. The agent was not changed after this test, because the score would then no longer be honest.

**Limits of this test.** The faults, the guides and the agent have the same author. The faults are clear and come one at a time. The shop replaces a service instead of updating it step by step, so it breaks more easily than a well-run shop. For this test the repairs were approved by the test program, not by a person.

```bash
uv run python -m evals.score test                 # the table above, from the saved answers
uv run python -m evals.run tuning --repair        # run the 10 tuning cases again, about 50 minutes
```

The saved answers are in `evals/results/test.jsonl`. The dashboard shows them under "How often is it right?".

## Automatic tests

After every upload, GitHub Actions runs three jobs. None of them needs an API key.

| Job | What it does |
|---|---|
| `python` | Code style and the unit tests |
| `web` | Web tests, type check and build |
| `repair` | Starts a new Kubernetes cluster with the shop, plants three real faults, and lets the agent program find, approve and repair each one. Also checks that the two accounts cannot do more than they should. |

In the `repair` job, prepared answers take the place of the model. It proves that the path works, not that the model is clever.

## Licence

MIT, see [LICENSE](LICENSE).
