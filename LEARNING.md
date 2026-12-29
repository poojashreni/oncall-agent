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
