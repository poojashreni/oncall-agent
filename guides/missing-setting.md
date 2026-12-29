# Missing or invalid setting

## What you see

A service stops within seconds of every start and ends in `CrashLoopBackOff`. It often begins with a change of the configuration.

## How to confirm

- The log from before the restart names a required value that is missing or has the wrong format, for example `Field required`.
- The setting is absent from the service details.
- Exit code 1, not 137.

## How to fix

Restore the setting to its last working value.

## Easily confused with

Memory limit too low: it also restarts again and again, but the reason is `OOMKilled`.
