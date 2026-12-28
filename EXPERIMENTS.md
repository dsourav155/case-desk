# Experiments

Every measurement gets an entry, whether or not the numbers are good: what I expected, what
happened, and why the two differ. The prediction is written before the run.

## Template

```
### YYYY-MM-DD · short title

- **Question:** what am I trying to find out?
- **Setup:** where it ran, data and its size, versions, exact command.
- **Prediction:** the number or behaviour I expect, written before running.
- **Result:** what happened, with the numbers.
- **Why they differ:** the explanation, or "unknown yet" and the next check.
- **Decision:** what changes because of this.
```

## Entries

### 2026-12-28 · Do free models follow the answer format?

- **Question:** an answer must arrive as one JSON object per line, each with a sentence and an exact quote from a numbered source. How often do three free models manage that?
- **Setup:** Cloudflare Workers AI, free allowance; gpt-oss-120b, gpt-oss-20b, gemma-4-26b-a4b-it, temperature 0. The same 10 questions about a public accident report (NTSB AAR-20/01, 89 pages), 2 of them not answerable from it, each with 8 passages of up to 220 words found by a simple word search. One run.
- **Prediction:** valid lines: 120b 95%, 20b 85%, gemma 90%. Quotes really in the cited passage, among valid lines: 95%, 85%, 90%. All three say "not found" for both unanswerable questions, except 20b for one. An answer costs about 170, 90 and 50 neurons.
- **Result:** reasoning effort was set to low; at most 2,000 tokens out.

  | | gpt-oss-120b | gpt-oss-20b | gemma-4-26b-a4b-it |
  |---|---|---|---|
  | Valid lines | 17 of 18 | 10 of 10 | 3 of 3 |
  | Sentences whose quotes are all in the cited passage | 11 of 15 | 7 of 8 | 1 of 1 |
  | Sentences passing every check | 9 of 16 | 2 of 8 | 1 of 1 |
  | Answerable questions with at least one such sentence | 5 of 8 | 2 of 8 | 1 of 8 |
  | Unanswerable questions refused | 2 of 2 | 2 of 2 | 2 of 2 |
  | Neurons per answer | 100 | 54 | 71 |

- **Why they differ:** the format was the easy part. The most common failure was a quote over our 300-character limit, and most of those were copied correctly. Quotes not found had three causes: parts joined with "...", a footnote number glued to a word, and a page header in the middle of a sentence. gpt-oss-120b once leaked its internal control marks into the answer. gemma ignored the reasoning setting and used all its output on hidden reasoning in 7 of 10 answers.
- **Decision:** ask for short quotes, switch gemma's reasoning off, and try the alternative below.

### 2026-12-28 · Copy the quote, or point to a numbered sentence?

- **Question:** does it work better if the model gives the number of a source sentence, and our code fills in the quote?
- **Setup:** same questions, passages and models as above; gemma's hidden reasoning now switched off. **Copy:** as before, but asking for the shortest phrase, 5 to 25 words. **Point:** every source sentence has a label such as `S2.3`, and the model cites labels. One run each.
- **Prediction:** sentences passing every check. Copy: 120b 75%, 20b 70%, gemma 75%. Point: 95%, 90%, 95%.
- **Result:**

  | | gpt-oss-120b | gpt-oss-20b | gemma-4-26b-a4b-it |
  |---|---|---|---|
  | Copy: sentences passing | 17 of 19 (89%) | 3 of 8 (38%) | **24 of 26 (92%)** |
  | Copy: answerable questions with a passing sentence | 7 of 8 | 3 of 8 | **8 of 8** |
  | Point: sentences passing | 16 of 19 (84%) | 2 of 8 (25%) | 17 of 20 (85%) |
  | Point: answerable questions with a passing sentence | 5 of 8 | 2 of 8 | 6 of 8 |
  | Copy: neurons per answer | 101 | 54 | **31** |
  | Copy: median time to first text / whole answer | 1.7 s / 2.6 s | 0.7 s / 1.1 s | 0.8 s / 4.2 s |

  Every unanswerable question was refused and no answerable one was.
- **Why they differ:** I expected copying to be the weak point, but asking for "the shortest phrase that proves it" fixed most of it. Pointing failed for one reason only: more than 3 labels on a sentence, up to 15. A looser limit would pass more, but a sentence with 15 sources is hard for a reader to check. The cheapest model beat the largest, which I didn't expect.
- **What the numbers don't show:** passing means the quote is real and the numbers match, not that the sentence is right or useful. Reading the gemma and 120b answers: gemma repeats itself, giving the same fact once per source (4 times for one question), and it never plainly said where the helicopter was going. This is one run of 10 questions, and the prompt was improved on the same questions, so these figures are a first look, not a score.
- **Decision:** keep copied quotes. Start with gemma-4-26b-a4b-it, reasoning off, and compare it with gpt-oss-120b on a larger question set. Drop gpt-oss-20b. Repeated sentences have to be removed.

### 2026-12-28 · Are laptop and hosted embeddings the same?

- **Question:** can documents be embedded on the laptop (Ollama) and searched with vectors made by Cloudflare?
- **Setup:** bge-m3 in both places; 20 texts from the same report: 12 passages and 8 questions.
- **Prediction:** cosine similarity of at least 0.99 for each text, and the same nearest passage for each question.
- **Result:** lowest similarity 0.99997. The 3 nearest passages were the same, in the same order, for all 8 questions, also when hosted questions searched laptop passages.
- **Why they differ:** they don't.
- **Decision:** embed documents on the laptop for free and search them with hosted question vectors. Cloudflare reports the exact neurons for each chat answer but not for embeddings, so those have to be estimated.
