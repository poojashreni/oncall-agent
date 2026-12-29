# Slow database query

## What you see

Pages take seconds instead of milliseconds, and some requests end in a timeout. It often begins with a new version.

## How to confirm

- Traces show one database step that takes nearly all of the time.
- CPU use of the database rises.
- The image version changed shortly before.

## How to fix

Roll back to the previous version. Later, improve the query or add an index.

## Easily confused with

Too few database connections: slow queries also use up connections. If a trace shows a long query, the query is the cause.
