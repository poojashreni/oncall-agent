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

**A real bug we found.** When a setting was missing, the start-up error also printed the other settings, including the database password. We noticed it by breaking the shop on purpose, wrote a test that failed, then fixed it (`hide_input_in_errors` in `config.py`). It is a good interview story: logs are a common place for secrets to leak.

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
| Released a version that does not exist | The new pod showed `ErrImagePull`, but customers noticed nothing, because the old pod stays until the new one is ready |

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
