# Too few database connections

## What you see

Some requests succeed quickly and others wait and then fail. It gets worse with more traffic.

## How to confirm

- The log says `too many clients`, `remaining connection slots` or that waiting for a connection from the pool took too long.
- Traces show time spent waiting before the query. The queries themselves are fast.
- The allowed number of connections was lowered.

## How to fix

Restore the earlier limit for connections or the earlier pool size.

## Easily confused with

Slow database query: there the query itself takes long and blocks the connections.
