# CPU limit too low

## What you see

All requests of one service become slow, also simple ones. Starting takes much longer than usual, and health checks may time out. There are no error messages.

## How to confirm

- CPU use is flat and sits at the limit.
- In traces every step of the service is slow, not only one query.
- The CPU limit is very small, for example `20m`.

## How to fix

Raise the CPU limit or restore the earlier one.

## Easily confused with

Slow database query: there only one database step is slow, and the CPU of the service is not at its limit.
