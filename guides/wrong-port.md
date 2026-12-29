# Wrong port

## What you see

A service looks healthy and its pod is ready, but callers get `connection refused`. The service itself receives no requests.

## How to confirm

- Compare the port the network service sends traffic to with the port the container listens on. They differ.
- The log of the called service shows a normal start and no requests.

## How to fix

Correct the target port, so that it matches the port the program listens on.

## Easily confused with

Service switched off: there no pod exists at all.
