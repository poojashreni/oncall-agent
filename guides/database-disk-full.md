# Database disk full

## What you see

Reading still works, but everything that writes fails, for example new sign-ups. Later the database may stop completely.

## How to confirm

- The database log says `No space left on device`.
- Failed traces end in an `INSERT` or `UPDATE`.

## How to fix

Make the disk larger or remove files that are safe to remove. Never delete the database's own files. This needs a person.

## Easily confused with

Wrong database password: there reading fails as well.
