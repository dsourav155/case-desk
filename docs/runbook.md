# Runbook

How to set up the live app, and what to do with it later.

## The live database

It runs on [Neon](https://neon.com), on the free plan. That needs no payment card.

**You need:** this repository after `make setup`, a filled-in `.env` with the real model and embeddings, and the three reports in `samples/`:

```
grep -o 'https://.*\.pdf' samples/manifest.json | xargs -n 1 curl -fsSL --output-dir samples -O
```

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

## Put it online

The API runs on [Render](https://render.com) and the web app on [Vercel](https://vercel.com), both on their free plans. Neither needs a payment card. If one asks for it, stop.

Each needs the other's address, so the web app's address is filled in last. Until then both use `https://not-set-yet.invalid`, which can never belong to anyone. Don't guess an address instead: the API trusts the sign-ins of the address it is given, and a guessed one may be someone else's.

To copy a value without showing it, run this with the name and the file it is in, then paste:

```
copy() { grep "^$1=" "$2" | cut -d= -f2- | tr -d '\n' | pbcopy; }
copy DATABASE_URL .env.live
```

### 1. Choose the release

Wait until the checks on `main` are green, then give that commit a tag:

```
git tag v1.0-rc1
git push origin v1.0-rc1
```

### 2. The API on Render

1. **New → Blueprint**, and choose this repository. Render reads `render.yaml` and asks for the values that aren't in it:

   | Name | Value |
   |---|---|
   | `MIGRATION_DATABASE_URL` | from `.env.live` |
   | `DATABASE_URL` | from `.env.live` |
   | `CASE_WEB_ORIGIN` | `https://not-set-yet.invalid` |
   | `CASE_LLM_BASE_URL` | from `.env` |
   | `CASE_LLM_API_KEY` | from `.env` |
   | `CASE_HUB_KEY` | from `.env` |

2. Create it and wait for **Live**. Note its address. `/health` behind it must answer.
3. Open the Blueprint's **Settings** and set **Auto Sync** to **No**. Otherwise a pushed change to `render.yaml` goes live by itself.

### 3. The web app on Vercel

1. **Add New → Project**, and import this repository. Set **Root Directory** to `web`. Leave the build settings as they are: `web/vercel.json` has them.
2. Add these for **Production** only, and mark the secret ones as sensitive:

   | Name | Value | Secret |
   |---|---|---|
   | `NEXT_PUBLIC_API_URL` | the API's address, without a `/` at the end | no |
   | `DATABASE_URL` | `WEB_DATABASE_URL` from `.env.live` | yes |
   | `BETTER_AUTH_URL` | `https://not-set-yet.invalid` | no |
   | `BETTER_AUTH_SECRET` | a new one: `openssl rand -base64 32 \| tr -d '\n' \| pbcopy` | yes |

   Or paste all four at once into the first name field, after this command:

   ```
   { echo NEXT_PUBLIC_API_URL=https://case-desk-api.onrender.com; grep '^WEB_DATABASE_URL=' .env.live | cut -c5-; echo BETTER_AUTH_URL=https://not-set-yet.invalid; echo "BETTER_AUTH_SECRET=$(openssl rand -base64 32)"; } | pbcopy
   ```

3. Deploy. Note the address under **Domains**, not the longer one of this single deployment.

### 4. Sign-in with GitHub

On GitHub, **Settings → Developer settings → OAuth Apps → New OAuth App**. The homepage is the web app's address, and the callback is that address followed by `/api/auth/callback/github`. Create a client secret.

### 5. Introduce them to each other

1. Vercel, **Settings → Environment Variables**: set `BETTER_AUTH_URL` to the web app's address without a `/` at the end, and add `GITHUB_CLIENT_ID` and `GITHUB_CLIENT_SECRET`. Then **Deployments → Redeploy**: a change counts only from the next deployment.
2. Render, **Environment**: set `CASE_WEB_ORIGIN` to the same address, and choose **Save and deploy**.

### A new release later

Pushing deploys nothing. Tag a commit with green checks, then start both by hand: on Render **Manual Deploy → Deploy a specific commit**, on Vercel **Deployments → Create Deployment** with the same commit. The API goes first.

Then check it:

    make smoke

It visits the live app the way a visitor does, in about ten seconds (up to two and a half minutes more if the API is asleep), and prints a line for each thing it tried: both run the same version, a visitor can sign in, a ready answer and a new one have their quotes on the page they name, search works, the original reports are still online. It needs no password and costs one question to the AI model. GitHub runs it every Monday too, and by hand under **Actions → smoke → Run workflow**.

| It says | What to do |
| --- | --- |
| `both run the same version` failed | One of the two still runs the older commit. Deploy that one. |
| `not told by: web app` | On Vercel, turn on **Settings → Environment Variables → Enable access to System Environment Variables**, then deploy again. |
| `the API wakes up` failed | Look at the service's log on Render. |
| `a new question` failed with `BUDGET_EXCEEDED` | The day's free amount is used up. It starts again at 00:00 UTC. |
| `a ready answer` was not saved in advance | Prepare the sample case again: `make live-sample ID=…` with its id. |
| an original report has status 404 | The publisher moved it. The new address belongs in `samples/manifest.json` and in the live documents. |

Then look at the log on Render for errors for ten minutes.

## When something is wrong

| What | First | Then |
| --- | --- | --- |
| A new release is broken | [Go back to the release before](#go-back-to-the-release-before) | Repeat the fault in a test, then fix it |
| A key has leaked | Make it invalid where it came from: Cloudflare, GitHub, Neon or the hub | Put a new one into the service that uses it, deploy, and look at the usage for strange calls |
| `BETTER_AUTH_SECRET` has leaked | Put a new one into Vercel, empty the table `auth.jwks`, and deploy | Everyone has to sign in again |
| Someone saw another person's case | Suspend the service on Render | Find it with a failing test, fix it, and tell those concerned |
| The free AI is used up | Nothing. It starts again at 00:00 UTC; the ready questions still work | Look at who used it, and lower the limits if needed |
| Asking must stop now | On Render, set `CASE_APP_DAILY_NEURONS` to `0` and deploy | Ready answers, search by words and reading still work |
| The model is gone | On Render, set `CASE_LLM_MODEL` to the second-best one in `EXPERIMENTS.md` | Prepare the ready answers again and run `make smoke` |
| The database is lost | [Build the database again](#build-the-database-again-from-nothing) | |

## Go back to the release before

Do this first when a new release is broken, and look for the cause afterwards. Nothing is built again, so it is quick. The database stays as it is: changes to the tables only ever add something, so the older version still works with them.

1. **The web app, on Vercel:** the project's overview → **Instant Rollback** → the deployment before → **Confirm Rollback**.
2. **The API, on Render:** **Events** → **Rollback** next to the older commit → **Rollback to this deploy**.
3. `make smoke`

The web app goes first, because a newer one may need something the older API doesn't have yet. To go forward again, turn the order around: on Render **Rollback** next to the newer commit, then on Vercel **Manage** → the newer deployment → **Confirm**.

- Vercel's free plan goes back one deployment only. For an older one: **Create Deployment** with its commit.
- Render's free plan keeps a build for 7 days. After that: **Manual Deploy → Deploy a specific commit**, which builds it again.
- Both bring back the settings of that time too, such as passwords. If one has been replaced since, deploy the older commit anew instead.

**Practised on 2 January 2027** on the live app, from `v1.0-rc3` to `v1.0-rc2` and back:

| | Back | Forward | Failed requests |
| --- | --- | --- | --- |
| Web app | 8 s | 8 s | 0 |
| API | at most 83 s | at most 54 s | 0 |

For the API, Render shows only the minute it started, so these are the longest times possible.

## Build the database again from nothing

Neon keeps the last 6 hours, so look there first: **Restore** in its console. There are no other copies, on purpose: a copy would keep documents that people have deleted. If Neon can't help, accounts, uploads and saved answers are gone, and their owners must be told. The sample case can be made again:

1. Keep the old addresses out of the way: `mv .env.live .env.live.old`.
2. Follow [The live database](#the-live-database) from step 1: a new project, `make live-db`, the three reports, `make live-sample`.
3. Put the new addresses into both services: `MIGRATION_DATABASE_URL` and `DATABASE_URL` on Render, `WEB_DATABASE_URL` as `DATABASE_URL` on Vercel. Deploy both again.
4. `make smoke`. If it passes, delete `.env.live.old`.

**Practised on 2 January 2027** with a new, empty Neon project and a fresh copy of this repository, never with the live database:

| | After |
| --- | --- |
| Empty database | 3 s |
| Code and the three reports | 16 s |
| Tables and passwords, both services can sign in | 45 s |
| Sample case loaded, its questions answered | 11 min 54 s |

Nearly all of it is the long way from a laptop to a database on another continent: with a database on the laptop, everything took 2 min 55 s. Step 3 was not part of it.
