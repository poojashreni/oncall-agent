# The error comes from another service

## What you see

A service answers with 502 or 504, but it is ready, has not restarted and was not changed.

## How to confirm

- Its log says that a call to another service failed.
- A failed trace shows the deepest step with an error. That service, or what it depends on, is the place to look.

## How to fix

Do not change or restart the service that only reports the error. Investigate the deepest failing service.

## Easily confused with

A fault in the service itself: there its own log shows an error that is not about a call to someone else.
