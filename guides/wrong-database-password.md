# Wrong database password

## What you see

A service runs but never becomes ready. Everything that needs the database fails, and callers get 502 or 503. It often starts right after a password was changed in only one place.

## How to confirm

- The log of the service says `password authentication failed for user`.
- The database itself is healthy, and other services can still use it.

## How to fix

Restore the last working password in the service's secret, then restart the service. Never print the password.

## Easily confused with

Too few database connections: there the log talks about connections or a timeout, not about authentication.
