# Memory limit too low

## What you see

A service restarts again and again, often under load or during start. Requests fail for a short time around each restart.

## How to confirm

- The last stop has the reason `OOMKilled` and exit code 137.
- Memory use sits close to the limit.
- The limit was lowered recently, or it is far below what similar services get.

## How to fix

Raise the memory limit to a value clearly above normal use, or restore the earlier limit.

## Easily confused with

Memory leak: there memory climbs slowly for a long time, and a higher limit only delays the next stop.
