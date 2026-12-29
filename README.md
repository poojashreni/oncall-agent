# On-call incident agent

A small web shop runs on Kubernetes and gets broken on purpose. An AI agent finds the cause, shows its evidence and suggests a fix, and changes nothing until a person approves.

**Status: early build.** Ready now: the demo shop, running in Docker. Not built yet: Kubernetes, monitoring, planted faults, the agent and its evaluation.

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
uv run pytest -m integration              # tests against the running shop
docker compose down                       # stop
```

The default database password is for local use only. Set `SHOP_DB_PASSWORD` to change it.
