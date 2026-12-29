# Memory leak

## What you see

A service works well after each start and gets worse over hours. Then it stops and the pattern repeats.

## How to confirm

- Memory climbs steadily, also when traffic stays the same, and never falls back.
- The stops come at fairly regular intervals.
- The memory limit was not changed.

## How to fix

Restart the service for quick relief and roll back if a new version brought the leak. The real repair is in the code.

## Easily confused with

Memory limit too low: there the service stops soon after start or as soon as traffic arrives.
