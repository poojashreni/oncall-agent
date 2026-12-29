# Service switched off

## What you see

Every request that needs the service fails at once. The service has no log and no recent metrics.

## How to confirm

- Zero copies are wanted and no pod exists.
- Events show that the service was scaled down to 0.
- There is no crash and no error in the service itself.

## How to fix

Set the number of copies back to the earlier value, usually 1 or more.

## Easily confused with

Wrong image version: there a copy is wanted, but it cannot start.
