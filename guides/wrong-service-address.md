# Wrong address of another service

## What you see

One service cannot reach another, although the other one is healthy and answers everybody else.

## How to confirm

- The log says `Name or service not known`, `could not resolve host` or a similar message.
- The address in the settings contains a wrong name.

## How to fix

Restore the address to its last working value.

## Easily confused with

Wrong port: there the name is found, but the connection is refused.
