# Broken health check

## What you see

The program works, but Kubernetes thinks it does not. Either the pod never becomes ready and gets no traffic, or it is restarted regularly although its log shows no error.

## How to confirm

- Events show `Unhealthy` with `probe failed`, often with status 404 or a refused connection.
- The health check asks for a path or port that the program does not offer.

## How to fix

Correct the path or port of the health check.

## Easily confused with

A real failure behind the check: if the check reaches the right path and gets 503, the service reports a problem of its own, such as a lost database.
