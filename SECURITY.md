# Security

## Report a problem

Please report it privately: on this repository's **Security** tab, choose **Report a vulnerability**. Don't open a public issue. Say what you found, how to repeat it and what it could reach. You'll get an answer within a week. This is a project by one person, so there is no bounty.

Try things only on your own copy ([README](README.md#run-it-yourself)). Please don't run scans or load against the live app, and never try to read what isn't yours.

Only the newest release and `main` get fixes.

## What is protected, and how

| What could happen | What stops it |
|---|---|
| Someone reads another person's case | Every query goes through one object that is tied to one case. The role is read from the database for each request, so removing someone works at once. Another person's case looks exactly like one that doesn't exist. |
| Someone reads your questions | Only the person who asked sees them, not even the case's owner. They are never logged, and neither are document texts or file names. |
| A stolen sign-in | The API takes only tokens signed by the web app, for 5 minutes, with a fixed algorithm, issuer and audience. In the browser the token stays in memory; the session cookie can't be read by scripts. |
| A hostile file | It is opened in a separate process with limits on time and memory and no secrets in reach. The size limit counts while reading. Only the text is kept, not the file. |
| Hostile text in a document or a live item | See below. |
| Scripts in answers or documents | Everything is shown as plain text. The page's security policy allows no outside scripts or images. |
| SQL injection | All values are parameters. |
| One service is taken over | The API and the web app have a database user each, and neither can read the other's tables or change any table's shape. |
| Someone uses up the free AI | The cost is set aside before each call, with limits for each case and for the whole app. Visitors have limits for each person and each internet address. No payment card is stored anywhere, so the worst case is a pause until midnight UTC. |
| Covering tracks | The record of events can only be added to. A trigger in the database refuses changes. |
| A bad dependency | Exact versions in lockfiles, known weaknesses checked on every push, images and GitHub Actions pinned by their hash. |
| A leaked secret | gitleaks checks every commit and the whole history. The live secrets are only in the hosts' settings and in a file that Git ignores. |

## Text that gives orders

Prompt injection is not solved, here or anywhere. So nothing that matters depends on the model behaving well:

- Code decides which tools the model may use, before the model reads anything. All of them only read.
- The case, the person and the limits come from the request, never from the model.
- With live news switched on, the model that chooses the next step never sees a document. So no text from a private document can end up in a search sent elsewhere.
- Every sentence has to pass the citation check. No setting turns it off.

What hostile text **can** still do: make an answer empty, change its wording, or add a false half-sentence to a true one with a real quote. All of this happened in [a test with the real model](EXPERIMENTS.md#2027-01-01--ten-attacks-on-the-real-model).

## Good to know

- Uploaded text goes to Cloudflare's AI, and its database is at Neon, in the USA. Don't upload anything secret. The app's page "What happens to your data" has the details.
- Deleted data can stay in the database's own history for up to 6 hours.
- The record of events isn't deleted, and there is no button yet to delete an account.
- Attacks that only make the free servers slow or unreachable are not covered.

If a secret has leaked, the [runbook](docs/runbook.md#when-something-is-wrong) says what to do.
