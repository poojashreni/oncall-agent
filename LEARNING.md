# LEARNING.md: how to read this project

One section per stage. Read it, try the commands, then answer the questions aloud in your own words. Move on when you can.

## 1a. The shop in Docker

**Code:** `src/shop/` | **Setup:** `compose.yaml`, `docker/shop.Dockerfile`, `db/init.sql`

**What it is.** Three small programs that talk to each other. `storefront` is the only one customers reach. `catalog` knows the products. `orders` saves an order after asking `catalog` for the price. `traffic` pretends to be customers, so there is always something to measure.

**Why three services and not one?** With one program, finding a fault is easy. With several, the place where you *see* the error is often not where it *started*. If the database stops, customers see an error from `storefront`, which is perfectly healthy. Following that chain is the agent's job.

**Alive or ready?** Each service answers two questions. `/healthz` means "is the program running?". `/readyz` means "can it do its job now?". When the database is off, `catalog` is alive but not ready. Restarting it would not help, so the two must be separate. Kubernetes uses exactly these two checks.

**Reading the error codes.** 503 means "I have a problem with my database". 502 means "a service I depend on let me down". 404 means "that product does not exist", which is a normal answer and not a fault.

**Never wait forever.** A call to another service gives up after 2 seconds, and waiting for the database after 1.5. Without limits, one slow part would freeze the whole shop.

**One image, several commands.** All services use the same Docker image and differ only in the start command. That saves space on your Mac.

**A real bug we found.** When a setting was missing, the start-up error also printed the other settings, including the database password. We noticed it by breaking the shop on purpose, wrote a test that failed, then fixed it (`hide_input_in_errors` in `config.py`). Logs are a common place for secrets to leak.

**Try it**

```bash
docker-compose up --build -d
curl localhost:8080/products
docker-compose stop db
curl -i localhost:8080/products          # 502 from storefront
docker-compose logs --tail 5 catalog     # the real cause is here
docker-compose start db                  # it recovers by itself
docker-compose down
```

**Check yourself**
1. The database is off. Which service shows the customer an error, and which log tells you why?
2. Why must `/healthz` not check the database?
3. Why does `orders` ask `catalog` for the price instead of trusting the customer's price?

## 1b. The shop on Kubernetes

**Setup:** `k8s/shop/` | **Scripts:** `scripts/shop-up.sh`, `scripts/shop-down.sh`

**What Kubernetes does.** You describe what you want, for example "one copy of catalog, always". Kubernetes keeps comparing that wish with reality and repairs the difference.

**Five words to know**

| Word | Meaning |
|---|---|
| Pod | One running copy of a service |
| Deployment | The wish: which image, how many copies, which settings |
| Service | A fixed name, such as `catalog`, that always leads to a pod that is ready |
| Namespace | A folder inside the cluster. Everything here is in `shop` |
| Secret | Where a password is kept apart from the normal settings. It is not automatically encrypted, so who may read it matters |

**What the two health checks do now.** If `/healthz` keeps failing, Kubernetes restarts the pod. If `/readyz` fails, it only stops sending customers there. That is why a database outage does not make `catalog` restart again and again.

**What we saw when we broke it (one run each)**

| We did | What happened |
|---|---|
| Deleted the catalog pod | Kubernetes made a new one, back after about 6 seconds |
| Set the database to 0 copies | `catalog` and `orders` showed 0/1 ready, customers got 502. Back about 18 seconds after switching it on |
| Released a version that does not exist | The new pod showed `ErrImagePull`, but customers noticed nothing, because the old pod stays until the new one is ready. (Since stage 3 this is different, see section 3) |

**A trap we avoided.** Kubernetes can add a variable for every service. Ours is called `db`, so it would create `DB_PORT=tcp://...` and break our own `DB_PORT` setting. We switched that off with `enableServiceLinks: false`.

**Try it** (in `Projects/oncall-agent`)

```bash
./scripts/shop-up.sh
kubectl -n shop get pods
kubectl -n shop delete pod -l app=catalog
kubectl -n shop get pods                        # a new name and a new age
kubectl -n shop scale deployment db --replicas=0
kubectl -n shop get pods                        # wait 20 seconds: who is 0/1?
kubectl -n shop logs deployment/catalog --tail 5
kubectl -n shop scale deployment db --replicas=1
```

**Check yourself**
1. You delete a pod and it comes back. Who did that, and why?
2. The database is off. Why is `catalog` "Running" but 0/1 ready?
3. Why did customers not notice the broken new version?

## 2. Metrics, traces and logs

**Code:** `src/shop/telemetry.py`, `src/shop/logs.py` | **Setup:** `k8s/monitoring/` | **Scripts:** `scripts/monitoring-up.sh`, `scripts/forward.sh`

**Three kinds of evidence**

| Kind | Question it answers | Where |
|---|---|---|
| Metrics | *Is* something wrong, and since when? | Prometheus |
| Traces | *Where* in the chain does it go wrong? | Jaeger |
| Logs | *Why*, in the words of the service | Kubernetes |

A good investigation usually goes in that order, and the agent will do the same.

**What OpenTelemetry does.** It is a common standard for sending this data. The shop does not know Prometheus or Jaeger, only two addresses. You could switch to another tool without changing the shop's code.

**How one request stays together.** The storefront gives each request a `trace_id` and passes it on in a header. Every service adds its part under the same number. Our log lines carry it too, so you can jump from a log line to the whole story of that request.

**What we saw with the database off (one run)**
- `catalog` and `storefront` went from no errors to 100% errors within about 30 seconds.
- `orders` had **no numbers at all**. It was "not ready", so Kubernetes sent it no requests. Silence is a clue too. An agent that reads "no errors" as "healthy" would be wrong.

**Percentiles.** "p95 = 40 ms" means 95 of 100 requests were faster than that. An average hides the few slow ones. Prometheus estimates it from ranges, so it is not exact: during the outage it said 2.4 seconds while requests really took about 1.5.

**Monitoring must never hurt the shop.** We switched Prometheus and Jaeger off, and the shop stayed just as fast and logged no warnings. My first try at this test was worthless, because the shop was still recovering from another fault. Always start a test from a healthy state.

**Try it** (in `Projects/oncall-agent`, keep `forward.sh` open in its own terminal)

```bash
./scripts/monitoring-up.sh
./scripts/shop-up.sh
./scripts/forward.sh
```

Open http://localhost:16686, choose `storefront`, and open a `POST /checkout`. Find the database call inside it. Then open http://localhost:9090 and try this, the share of failing requests per service:

```
sum by (job) (rate(http_server_request_duration_seconds_count{http_response_status_code=~"5.."}[1m]))
  / sum by (job) (rate(http_server_request_duration_seconds_count[1m]))
```

**Check yourself**
1. Customers complain. In which order would you look at metrics, traces and logs, and why?
2. The database is off and `orders` shows no errors. Why is that not good news?
3. How does a log line in `catalog` lead you to the customer's request in `storefront`?

## 3. Breaking the shop on purpose

**Code:** `faults/` | **Command:** `uv run python -m faults`

**Why plant faults?** To measure the agent we need problems with a known answer. With real outages, people often argue about the cause. Here we know it, because we did it.

| Fault | Where the cause is | What customers notice |
|---|---|---|
| `wrong-password` | catalog | Cannot browse or buy |
| `low-memory` | orders | Cannot buy |
| `missing-setting` | orders | Cannot buy |
| `service-off` | catalog | Cannot browse or buy |
| `slow-query` | catalog | Pages are slow or fail |

Two pairs look the same to a customer. Only the evidence tells them apart, and that is what makes them useful tests.

**Did customers feel it?** The program visits the shop like a customer and accepts a fault only if the problem lasts 8 seconds. We added this after `slow-query` was accepted for the wrong reason: every release causes a few seconds of errors, and the first version of the check mistook that for the fault.

**The slow query.** Version 2 of the shop shows how many of each product were sold. The query reads a million old orders for every product. Requests arrive faster than they finish, so all database connections are soon taken, and then even *buying* fails. The log says "no database connection", which is true but is only a symptom. The cause is the query, and the trace shows it.

**A choice you should be able to defend.** Kubernetes normally keeps the old copy running until the new one is ready, which would hide nearly all of these faults. We use the `Recreate` strategy, where the old copy stops first. That makes the shop easier to break than a well-run one, and the README will say so.

**Restoring.** We do not remember what we broke. We simply apply the files in `k8s/shop/` again, because they describe the healthy shop. This works even if the program crashed halfway. Passwords are the exception, since they are not in the files: each service has its own copy, and we compare it with the correct one.

**No cheating.** A test searches everything the agent could read for words such as "fault" or "inject". An agent that can read the answer is not being tested.

**Try it** (in `Projects/oncall-agent`)

```bash
uv run python -m faults break missing-setting
kubectl -n shop get pods
kubectl -n shop logs deployment/orders --tail 10
uv run python -m faults restore
```

Then ask somebody to plant one for you without telling you which, and find it yourself. You are doing the agent's job.

**Check yourself**
1. `missing-setting` and `low-memory` look the same to customers. Which evidence tells them apart?
2. In `slow-query` the log says "no database connection". Why would adding more connections be the wrong fix?
3. Why must the fault leave no hint in the cluster?

## 4. The MCP server

**Code:** `oncall/` | **Account:** `k8s/access/reader.yaml`, `scripts/agent-access.sh`

**What MCP is.** A common plug between AI apps and tools. We write the tools once, and any app that speaks MCP can use them. Without it, every app would need its own connection. The app starts our server and asks "which tools do you have?". The server answers with names, descriptions and allowed inputs. The language model only ever sees those texts, so a clear description is part of the program.

**The six tools**

| Tool | Question it answers |
|---|---|
| `list_services` | Who is in trouble? A good first step |
| `get_service_details` | How is it set up, and why did it last stop? |
| `get_events` | What did Kubernetes do recently? |
| `get_logs` | What does the service itself say? |
| `get_metrics` | Since when, and how bad? |
| `get_traces` | Which step of a request is slow or fails? |

**Why not simply let the AI run commands?** It could delete things or read passwords, by mistake or because a log line tricked it. Six narrow questions are safer, and easier to test.

**Two locks, not one.** Our code offers only reading. But code has bugs, so the account itself may only read as well, and Kubernetes refuses everything else. A test tries to read a password, delete a pod and change a service, and expects to be refused each time. This idea is called *least privilege*.

**Small decisions that matter for an AI**
- "No data" comes with a note that it is *not the same as zero*. In stage 2 we saw that a dead service has no errors, because it gets no requests.
- A wrong service name gets an answer that lists the right names, so the AI can correct itself.
- Answers are short. Long logs cost money and hide the important line.
- The healthy settings, which Kubernetes keeps in an annotation, are never shown. Comparing them would be cheating.

**A surprise.** The current Jaeger version no longer has the search address that many guides still describe. We found out by trying it before writing the code.

**Try it** (in `Projects/oncall-agent`)

```bash
./scripts/agent-access.sh
uv run python -m faults break low-memory
uv run python -c "from oncall.access import connect; from oncall.tools import Tools; print(Tools(connect()).list_services())"
uv run python -m faults restore
```

**Check yourself**
1. What does MCP give you that a normal Python function does not?
2. The code only reads. Why does the account need to be read-only too?
3. Why is "no data" a dangerous answer for an AI?

## 5. Repair guides and search (RAG)

**Code:** `oncall/guides.py` | **Guides:** `guides/` | **Measurement:** `evals/`

**What this adds.** So far the agent can look at the shop, but it has no experience. The guides are that experience: "if you see this, check that, then fix it like this". *RAG* (retrieval-augmented generation) means: first find the fitting text, then give it to the language model. This stage builds the finding. The model comes in stage 6.

**Two ways to search**

| | Finds | Weak when |
|---|---|---|
| **Words** | Exact terms such as `OOMKilled` | You use other words: "cannot log in" instead of "authentication failed" |
| **Embeddings** | Similar meaning | Exact technical terms matter |

An *embedding* turns a text into 384 numbers. Texts with a similar meaning get similar numbers. *pgvector* is a Postgres extension that stores such numbers and sorts by distance.

**Joining both.** The scores have different scales, so adding them makes no sense. We use only the *places*: a guide gets 1 / (60 + place) from each list. This is called *reciprocal rank fusion*.

**The bug that taught us most.** "The pod was OOMKilled" found the wrong guide. Postgres' own ranking gives the common word "pod" as much weight as the rare word "oomkilled". Now a word counts more the fewer guides contain it. This idea is called *IDF*, and it is part of the well-known BM25 method.

**Measuring honestly.** 25 questions were for choosing between versions, 15 only for reporting. The new version won clearly on the first group (24 instead of 22 in first place) but lost a little on the second (10 instead of 12). We kept it, because choosing by the report group would make that number worthless. With 15 questions, a difference of two is mostly chance.

**Small decisions**
- No vector index: with 15 guides, comparing all of them is instant and exact. An index pays off with many thousands of rows.
- Guides are not cut into pieces. Each one is short enough for the model to read whole.
- The database is outside Kubernetes, so the guides still work when the shop is broken.
- The search always returns three guides, even if none fits. The answer therefore says that guides are advice, not evidence.

**Try it** (in `Projects/oncall-agent`)

```bash
./scripts/agent-db-up.sh
uv run python -c "from oncall.guides import search; print([g['title'] for g in search('requests are slow since the release')])"
uv run python -m evals.guide_search
```

**Check yourself**
1. Give one question where word search wins and one where embeddings win.
2. Why do we add places and not scores?
3. Why did we keep a version that scored lower on the report questions?

## 6. The agent, approval and fixes

**Code:** `oncall/agent.py` (the graph), `oncall/fixes.py` (repairs), `oncall/run.py` (connections), `oncall/__main__.py` (terminal) | **Tests:** `tests/oncall/test_agent.py`, `test_fixes.py`

**What makes it an agent.** A normal program has fixed steps. Here the language model decides after every result what to look at next. Our code decides everything around it: which tools exist, when it must stop, what counts as proof and who may change something.

**The graph (LangGraph)**

| Step | What happens |
|---|---|
| begin | Collects three facts, always the same |
| think | The model chooses a tool or gives its diagnosis |
| look | Our code runs the tool and numbers the result: E4, E5, ... |
| check | Our code checks the diagnosis |
| approve | Stops and waits for a person |
| repair | Makes the change, then watches the shop for up to four minutes |

**Do not trust, check.** A model can invent a log line that sounds right. So each piece of evidence needs a result number and a quote, and the code searches for the quote in that result. After three refused answers the outcome is "unknown". An honest "I don't know" is better than a confident guess. The check has a limit: a real quote can still support a wrong conclusion. Stage 8 measures that.

**Approval for one exact change.** The model only asks for a *kind* of fix. Our code turns it into "memory limit, from 48Mi to 160Mi" and computes an id from it. A person approves this id. If someone has changed the shop since, the repair refuses.

**Why the fix runner is not a tool.** If it were one, a clever text in a log could talk the model into using it. This attack is called *prompt injection*. Now the model has no way to change anything, whatever it reads.

**Waiting without a running program.** `interrupt()` saves the state in Postgres and ends the program. The approval starts a new one, which reads the state and goes on. The same trick helps when the free quota is used up.

**Safe to repeat.** If the program dies in the middle of a repair, it does the step again. That is fine, because each repair *sets* a value and does not *add* something. The word for this is *idempotent*.

**Testing without the model.** `ScriptedModel` plays back prepared answers, also bad ones: invented quotes, unknown services, only talk. So the tests are free, fast and always the same.

**What the first real runs with Gemini taught us.** It named the right cause for all five faults, with 3 to 7 requests each. But three problems appeared that prepared answers had not shown:

| What went wrong | Whose mistake | Fix |
|---|---|---|
| It wanted to restore `catalog_url`, and our code only knew `CATALOG_URL` | Ours | Ignore capital letters |
| It said "healthy", but the form was refused three times, each time for another reason | Ours | Name everything that is missing at once |
| It blamed memory in a shop that was fine again | Partly ours: the tool added the old and the new copy during a restart, 229 MiB with a limit of 160 | Show the copy that uses most, and explain "healthy" better |

**The first approval by a person.** The agent wanted to raise a memory limit from 48Mi to 64Mi. The cause was right, and the repair worked. But afterwards the service used about 60 of its 64 MiB, so the next busy hour could have stopped it again. "Healthy after two minutes" is not the same as "well repaired". Now the agent also sees earlier limits, and in the next run it suggested 160Mi, the value that had worked before.

The lesson: read the saved steps before you blame the model. A misleading number from a tool leads to a wrong diagnosis with a real quote, and the evidence check cannot notice that.

**Check yourself**
1. What does the model decide, and what does our code decide?
2. The agent quotes a real log line but names the wrong cause. Does the check notice?
3. Why does an approval contain an id and not only "yes"?
4. Why is "set copies to 1" safe to repeat, and "add one copy" not?

## 7. The dashboard

**Code:** `oncall/api.py` (API), `oncall/view.py` (what the page shows), `web/src/` (React and TypeScript) | **Tests:** `tests/oncall/test_api.py`, `web/src/App.test.tsx`

**How the parts talk**

```
browser (React) -> API (FastAPI) -> Agent -> Postgres
```

An investigation takes about 30 seconds, too long for one web request. So the API answers at once with "202, accepted" and works in the background. The page asks for news every 1.5 seconds while something is going on. This is called *polling*. A live connection (WebSocket) would be faster, but polling is simpler and good enough here. Everything shown comes from the saved state, so a reload loses nothing.

**React in three sentences.** A *component* is a function that turns data into a piece of page. When the *state* changes, React draws the page again, and we never change the page by hand. `useEffect` is for things outside the page, such as asking the API again after a while.

**What TypeScript adds.** `web/src/api.ts` describes the data. If the code uses a field that does not exist, or forgets that a value can be `null`, the build fails, not the page in front of a user.

**The approve button must be safe**

| Danger | Protection |
|---|---|
| Double click | The second request gets "busy" |
| An old tab shows an old change | The change id does not match, nothing happens |
| Another website in the same browser sends "approve" to localhost (*CSRF*) | The API checks where a request comes from |
| A log line contains HTML | React shows it as text |

**The bug that only a real run showed.** All tests passed, but the first click gave "Error 500". The agent was saving its steps while the page was reading, both over the same database connection, and one connection can do only one thing at a time. The tests used a pretend agent without a database. Now there is a *connection pool* with up to five connections, and a live test that reads while the agent saves.

**Check yourself**
1. Why does the API answer before the investigation is finished?
2. What would happen if Approve sent only the incident and not the change id?
3. Why did the tests not find the database problem?
4. When would a WebSocket be better than polling?

## 8. The evaluation

**Code:** `faults/cases.py` (the 35 cases), `evals/run.py` (runs them), `evals/score.py` (counts) | **Tests:** `tests/evals/test_evals.py`, `tests/integration/test_faults_live.py`

**Why it matters.** A demo shows that the agent *can* find a fault. Only many cases show how *often* it does. Interviewers ask "how do you know that it works?", and this is the answer.

**Tuning set and test set.** I improve the agent with 10 cases. The other 25 stay untouched until the agent is finished, and then they run once. If I looked at them and changed the agent, the score would only show that I had adapted it to these cases (*overfitting*). The program refuses to use the test set for a second version.

**What makes a case fair**

| Danger | What we do |
|---|---|
| A clue from the case before is still visible | Every case gets a new shop with new logs, metrics and traces |
| The alert gives the answer away | All cases have the same text, also the healthy ones |
| The fault hurts nobody, or cannot be seen | A live test checks each case: customers feel it, the tools show it, the right repair works |
| An AI judges the AI | Code compares the service and the kind of fault |

**The comparison.** The same model gets everything the tools can show at once and one question, without choosing where to look. If it is as good as the agent, the agent is not worth its complexity. Such a simple competitor is called a *baseline*.

**Few cases, wide range.** 14 of 20 is 70%, but with 20 cases the true value may lie anywhere from 48% to 85%. So the README shows counts and the range, never only a percentage.

**False alarms are counted apart.** An agent that always reports a fault would be right in all broken cases, and useless.

**The result (30 December 2026, run once).** The agent was right for 17 of 20 faults and all 5 healthy cases. One question without tools was right for 18 of 20 and 4 of 5. Both have 22 of 25, so there is **no measurable difference** in finding the cause. The agent read about 40% fewer tokens, but took 28 seconds instead of 9.

**Why this is still a good result to show.** Most portfolio projects never compare with something simpler. Here all data of the shop fits into one question, so choosing where to look brings little. A big system would not fit, but that is an idea I have not tested. What the agent adds here is not better answers but a path: every step can be followed, and a repair waits for approval.

**The best mistake.** With a wrong port on the storefront, the agent saw "0 errors" and said "healthy". But no request arrived any more, so there was nothing that could fail. *No errors* and *no traffic* look the same if you only watch the error rate. Real teams therefore also watch the number of requests.

**A number that looked too good.** "14 of 14 repairs worked" is true, but three right diagnoses came without any repair. So a second line counts all faults: 14 of 20.

**A case that would not break.** One database connection was enough for this shop, so "too few connections" hurt nobody. Now each service keeps one connection open to hear about price changes, as real services do. With a pool of one, nothing is left for customers.

**Check yourself**
1. Why may I not improve the agent after seeing the test results, and then run the test set again?
2. Why are there healthy cases?
3. What would it mean if the baseline were as good as the agent?
4. Why is "14 of 20" more honest than "70%"?
5. An interviewer asks: "One question was as good as your agent. Why build an agent?" What do you answer?
6. Why can an error rate of 0 be a bad sign?

## 9. Automatic tests on GitHub

**Code:** `.github/workflows/tests.yml` | **See it:** the "Actions" tab of the project on GitHub

**Why it matters.** Tests help only if they really run. On my Mac I can forget them, or they pass only because something is already installed. GitHub starts with an empty computer after every upload. This is called *continuous integration* (CI).

**Three jobs at the same time.** `python` and `web` are quick. `repair` is slow, because it starts a whole Kubernetes cluster with *kind* (Kubernetes in Docker), plants three faults and repairs them. If one job fails, the others still show their result.

**Why no real model?** Its answers change a little each time, it costs quota, and the key would have to be on GitHub. A test must give the same answer for the same code. So prepared answers take its place, and the evaluation in section 8 measures the real model.

**Small safety choices**

| Choice | Why |
|---|---|
| `permissions: contents: read` | The jobs can read the code but not change the project |
| Every action is fixed to a long commit number | A version name can later point to other code, a commit number cannot |
| A time limit for every job | A stuck job stops by itself |

**CI is not CD.** *Continuous delivery* would also put each new version online. This project does not do that.

**Check yourself**
1. What can go wrong if tests run only on your own computer?
2. Why does the `repair` job not use Gemini?
3. A green check on GitHub: what does it prove about this agent, and what not?
4. What is the difference between CI and CD?
