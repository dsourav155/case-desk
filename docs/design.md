# Design notes

What was decided, why, and what it costs. The numbers come from [EXPERIMENTS.md](../EXPERIMENTS.md).

The idea behind all of it: a language model is useful and can't be trusted. So it may suggest, and plain code decides what people see and what happens.

## A sentence needs a quote that code can find

The model writes one line of JSON for each sentence, with the quote before the sentence. Code then looks for the quote in the passage it names, evens out spaces, hyphens and quote marks, and maps the match back to its exact place in the document. Each number in the sentence must be in its quotes. What fails is dropped.

- **Why:** asking a second model whether an answer is right only moves the trust to another model. Searching for a text either finds it or not.
- **Why copied quotes:** letting the model point to numbered sentences was tried and did worse: 17 of 20 sentences passed, against 24 of 26.
- **Why lines, not one JSON object:** a broken line costs one sentence, not the answer, and each sentence can be shown as soon as it has passed.
- **Cost:** some right sentences are refused. And the check can't tell whether the sentence says what its quote means: of 50 judged sentences, 38 were fully supported, 11 partly, 1 not.

## Two searches, merged by place

BM25 finds words, embeddings find meaning. Only the places in the two lists are merged, because their scores can't be compared. A place in the meaning list counts double.

- **Why:** on 30 untouched questions the merged search had the right passage in the top 5 for 93%, meaning alone for 83%, words alone for 73%.
- **Why BM25 by hand:** Postgres's own ranking found 30%. The extensions that do better don't run on the free host, so the laptop, the tests and the live app would have ranked differently. Ours is one table and one query.
- **Tried and dropped:** another embedding model (no difference) and a reranker (clearly worse). Putting the document's title in front of each passage was the only one of three ideas that helped, and the one I expected nothing from.
- **Cost:** someone who searches for an exact code, such as `14 CFR 135.617`, is served better by words alone.

## Exact vector search, without the index

pgvector can use an index that looks at only some of the vectors. The app compares the question with every passage of the case instead.

- **Why:** the index is made for all cases together, and the filter for one case comes after it. In a small case beside large ones, it can come back with too few passages, or none. Exact search can't miss any, and a case holds only some thousand passages.
- **Cost:** the time grows with the case. With hundreds of thousands of passages in one case, this would have to change, for example to one part of the index per case.

## Postgres for everything

Texts, vectors, word statistics, the queue of uploads, usage, the record of events and the sign-ins are in one database.

- **Why:** a document, its passages and its job are saved together or not at all. Deleting it takes everything along, including saved answers that quoted it. And it is one service to run, secure and rebuild.
- **Cost:** the free database sleeps after five quiet minutes, so the first request after that takes a second or two longer.

## No transaction stays open while the model writes

A connection is taken for a query and given back. Answers take seconds, and a few slow ones would otherwise use up all connections.

- **Cost:** things can change in between. If a document is deleted while its answer is being written, the answer is not saved.

## The assistant chooses, but from a list it can't change

A loop of about a hundred lines, without a framework: at most four steps, with limits on time and size. The first step is always a search with the question itself. Which tools exist is fixed by code before anything is read, and each only reads.

- **Private text and outside searches are kept apart.** With live news on, the model that chooses sees the question and what the news gave, but never a document. Otherwise a hostile document could order it to put private text into a search.
- **Cost:** it can't take a name that is only in a document and look it up in the news.
- **How it is tested:** with a stand-in model that obeys every order it reads. So the tests show what the code stops, not how polite a model is that day.

## Two services, two database users

The web app signs people in and gives the browser a token for five minutes. The API checks the token with the web app's public key and knows only a user id. Each has its own database user and can't read the other's tables.

- **Why:** the part that opens strangers' files and talks to a model doesn't hold names, email addresses or sessions.
- **Cost:** two deploys for each release. `make smoke` notices if they run different versions.

## The allowance is set aside before it is spent

Before each call, the most it could cost is added to the day's count in the database, and the difference is given back afterwards. If that doesn't fit, the call isn't made.

- **Why:** two people asking at the same moment can't both use the last bit. If the server dies halfway, the count is too high, never too low.
- **Cost:** it stops a little early. Over 20 answers our count was 5% above the provider's.

## Saved answers

The same question on the same documents gets the saved answer, which is fast and free. The ready questions of the sample case work this way, also when the day's allowance is used up. Any change to the documents, the prompt or the model makes the saved answers useless, because all of them are part of the key.

- **Cost:** a weak answer stays weak until something changes.

## What I would do next

1. Judge the sentence against its quote, with a small second model that can only lower trust: mark a sentence as "check this", never approve it.
2. Show a longer quote. In 9 of the 11 partly supported sentences, the missing fact stood right beside it.
3. Test with other documents and with questions from real people.
