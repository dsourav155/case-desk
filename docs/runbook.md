# Runbook

How to set up the live app, and what to do with it later.

## The live database

It runs on [Neon](https://neon.com), on the free plan. That needs no payment card.

**You need:** this repository after `make setup`, a filled-in `.env` with the real model and embeddings, and the three reports from `samples/manifest.json` in `samples/`.

1. In the Neon console, create a project: name `case-desk`, Postgres **17**, region **AWS US East 1 (N. Virginia)**. Leave Neon's own sign-in service off.
2. Open **Connect** and copy the connection string. It starts with `postgresql://`. Whether connection pooling is on makes no difference: the next command uses the direct address.
3. Set it up. The command asks for the address and keeps it hidden.

   ```
   make live-db
   ```

   It creates the tables, gives the two services a strong password each, saves three addresses in `.env.live`, and signs in as each service to check what it may do. Run it again at any time: it then only checks.

4. Load the sample case, with its answers written in advance. This takes about ten minutes over a long distance and uses about 140 of the model's free daily units.

   ```
   make live-sample
   ```

   If it stops halfway, run `make live-sample ID=…` with the id it printed. Without the id it would make a second sample case.

`.env.live` holds the keys to the live database. Git ignores it. Never send it to anyone.

| Name in `.env.live` | Who uses it | What it may do |
|---|---|---|
| `MIGRATION_DATABASE_URL` | The API, only while it starts | Change tables |
| `DATABASE_URL` | The API | Read and write its own tables |
| `WEB_DATABASE_URL` | The web app, as `DATABASE_URL` | Read and write the sign-in tables |

**If one of the addresses leaks:** delete `.env.live`, run `make live-db` again, and put the new addresses into both services. That replaces the passwords of the two services. The owner's password is replaced in the Neon console, before that.
