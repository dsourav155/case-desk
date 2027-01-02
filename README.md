# case-desk

[![ci](https://github.com/dsourav155/case-desk/actions/workflows/ci.yml/badge.svg)](https://github.com/dsourav155/case-desk/actions/workflows/ci.yml) [![smoke](https://github.com/dsourav155/case-desk/actions/workflows/smoke.yml/badge.svg)](https://github.com/dsourav155/case-desk/actions/workflows/smoke.yml)

Ask questions about your documents. Every sentence of the answer comes with an exact quote, and the quote opens on the page it came from. If a quote isn't really in the document, code throws the sentence away before anyone sees it. If nothing is left, the app says that it found no answer.

**[Try the sample case](https://case-desk-xi.vercel.app)**: three public air accident reports, 595 pages, no account needed. The free server sleeps when nobody uses it, so the first visit can take about a minute.

![A question, its answer in two sentences, and beside it the report page with the first sentence's quote highlighted](docs/images/answer.webp)

**Read next:** [design notes](docs/design.md) · [experiments](EXPERIMENTS.md) · [security](SECURITY.md) · [runbook](docs/runbook.md)

## How it works

```mermaid
flowchart LR
    U[Browser] -- sign-in --> W[Next.js on Vercel]
    U -- question + 5-minute token --> A[FastAPI on Render]
    A --> S{{Search: words + meaning}}
    S --> P[(Postgres + pgvector on Neon)]
    S -- best passages --> M[Open model on Cloudflare]
    M -- sentences with quotes --> C{{Citation check}}
    C -- only what passed --> U
    A -. assistant: read-only tools .-> H[mcp-integration-hub]
```

1. **Search.** BM25, written by hand in SQL, finds words. Embeddings find meaning. The two lists are merged by place.
2. **Answer.** The model writes one line of JSON for each sentence: the quote first, then the sentence. Sentences appear one by one.
3. **Check.** Plain code looks for each quote in the passage it names, and for each number of the sentence in its quotes. What fails is dropped.
4. **Assistant (optional).** The model may look up to four times, also in live tech news from [mcp-integration-hub](https://github.com/dsourav155/mcp-integration-hub). Code decides what it may use before it reads anything.

## Numbers

Every measurement has a prediction written before the run, and a note on why the two differ: [EXPERIMENTS.md](EXPERIMENTS.md).

**Search**, on 30 questions that played no part in choosing it:

| | Right passage in the top 5 | nDCG@10 |
|---|---|---|
| Postgres's own ranking | 30% | 0.323 |
| Words (BM25) | 73% | 0.644 |
| Meaning | 83% | 0.684 |
| **Both merged, as in the app** | **93%** (83 to 100) | **0.786** (0.670 to 0.888) |

In brackets: 95% intervals. They are wide, because 30 questions are few. Merging clearly beats meaning alone on nDCG@10; on the top 5 that is likely but not certain.

**Answers** by the chosen model, gemma-4-26b:

| | |
|---|---|
| Questions the reports answer: answered | 18 of 20 |
| Questions the reports don't answer: refused | 9 of 10 |
| Sentences fully supported by their quotes | **38 of 50**; 11 partly, 1 not |

**Speed and cost:**

| | |
|---|---|
| Search on the live app, without the way there and back | 188 ms at the median, 95% within 368 ms |
| First checked sentence on the live app | 1.6 s at the median (9 answers) |
| 1,000 answers at list price | about $0.35 |
| Paid so far | $0. Every service is on a free plan, with no payment card |

**Where the questions come from:** all 70 were drafted by AI. To reduce bias, they came from models of other providers than the one that writes the answers (Google's gemma), so the app's model wasn't tested on its own questions. They may still differ from what real people ask. A script matched every quote to the source text. I reviewed the 30 final ones and spot-checked 2 of the 30 for tuning. For the 50 sentences, AI suggested the verdicts and I checked each one.

## Known limits

- **A real quote is not proof that the sentence is right.** The check proves that the quote exists and that the numbers match. About a quarter of the judged sentences said more than their quote shows. That is why every quote is one click away.
- **Hostile text can spoil an answer.** In a test with the real model, attacks in a document emptied 6 of 10 answers, and one in a live item got a false claim shown behind a real quote. It can't make the app act, reach another case or invent a source: [what was tried](EXPERIMENTS.md#2027-01-01--ten-attacks-on-the-real-model).
- **It misses simple facts at times.** "How many people were on board the helicopter?" finds no answer, although that is a fair question. An answer can also miss the point of a question.
- **The check is strict.** It refuses some right sentences, for example when the model writes a source's label into them.
- **Only tested on three aviation reports in English.** Other documents may do better or worse. Scanned pages without text can't be read.
- **Free plans.** The server needs about a minute to wake up, and about 270 new answers a day are possible for everyone together. The ready questions always work.
- **Missing:** deleting an account or a whole case, and changing someone's role.

## Run it yourself

You need Docker, [uv](https://docs.astral.sh/uv/), Node 22 and pnpm, and [gitleaks](https://github.com/gitleaks/gitleaks) if you want to commit. No account and no model: stand-ins play their part.

```
git clone https://github.com/dsourav155/case-desk.git
cd case-desk
make setup setup-web db-up migrate
make test          # the API's tests, about 4 minutes
make check-web     # the web app's
make e2e           # the whole path in a real browser
make eval          # the search numbers for the tuning questions, from saved vectors
```

To see it in the browser, load the sample case:

```
cp .env.example .env
sed "s/^BETTER_AUTH_SECRET=/&$(openssl rand -hex 32)/" web/.env.example > web/.env.local
grep -o 'https://.*\.pdf' samples/manifest.json | xargs -n 1 curl -fsSL --output-dir samples -O
id=$(uv run --project api --frozen --env-file .env casedesk workspace create "Sample case" --sample)
uv run --project api --frozen --env-file .env casedesk ingest samples --workspace "$id"
```

Then `make api` and, in another terminal, `make web`, and open http://localhost:3000. The stand-in model always says that there is no answer, and the app shows the closest passages. For real answers, put a free Cloudflare Workers AI account into `.env` and load the documents again with real embeddings. Putting it online is described in the [runbook](docs/runbook.md).

## What is tested

About 1,900 tests for the API, 300 for the web app and 28 in a real browser run on every push, against a real Postgres. Some of them:

- Every query is tried from another person's case, and must find nothing.
- `make attack` uses a model that obeys every order hidden in a text. The tests pass because the code refuses, not because the model behaves.
- Deleting a document also removes every saved answer that used it.
- `make smoke` visits the live app as a stranger would, after each release and once a week.
- Practised on the live system or an empty copy: back to the release before in under two minutes; everything rebuilt from nothing in 12 minutes.

## Credits

The sample documents are reports by the US [National Transportation Safety Board](https://www.ntsb.gov) (NTSB): [AAR-10/01](https://www.ntsb.gov/investigations/AccidentReports/Reports/AAR1001.pdf), [AAR-14/01](https://www.ntsb.gov/investigations/AccidentReports/Reports/AAR1401.pdf) and [AAR-20/01](https://www.ntsb.gov/investigations/AccidentReports/Reports/AAR2001.pdf). The app shows their text only and links to the originals. The NTSB has nothing to do with this project.
