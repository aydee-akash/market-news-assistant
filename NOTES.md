# NOTES

## Three decisions and what I rejected

### 1. Rules first; the LLM is optional and every LLM answer is validated
Every task (ingest, company matching, events, sentiment, quotes, chat routing) works with plain
Python rules. A key adds two things:
- a per-article extraction pass;
- an intent fallback for messages the rules cannot route.

The LLM output must pass validation, or the rules result is used:
- tickers must be in the company list;
- enum fields must use the allowed values;
- the quote is chosen by sentence number from sentences the service splits itself, so it is always
  an exact substring of the body;
- any API error, refusal or schema failure falls back to rules.

A circuit breaker stops calling the LLM for 10 minutes after 3 failures in a row.

*Rejected:* letting an LLM do the whole pipeline. The service must start and answer without a key.
Rules are deterministic and testable, and they cost nothing. In practice the free Gemini tier allows
20 requests per day, fewer than one ingest of the sample feed needs.

### 2. Chat replies are templates filled from the database, never model-written text
Each reply is built from the same data as `/timeline` and `/sentiment`, and `article_ids` lists the
articles behind it. A reply therefore cannot contain a fact that is not stored. An injected article
or message cannot make the assistant say something else, or delete anything without a "yes".

*Rejected:* LLM-generated answers. They read more naturally, but they can hallucinate numbers, are
open to prompt injection from article text, and add 2 s or more and a cost to every message.

### 3. Store raw articles; rebuild derived data on every ingest; deletes are tombstones
The `articles` table holds the highest valid version of each id. Withdrawn articles are kept but
excluded. After each ingest, all mentions are re-derived and events are computed when requested.
That makes ingest idempotent, and corrections and withdrawals take effect automatically. Deleting a
company removes its mentions and stores a tombstone, so a re-ingest does not bring it back. Other
companies named in the same article keep their data.

*Rejected:*
- **Updating events incrementally as articles arrive.** It is more complex, and a correction or
  withdrawal would have to undo earlier merges.
- **Deleting article rows** on "delete company X". Articles can be about several companies.
- **Postgres or a vector database.** Too much setup for this scope; SQLite keeps it to one command.

## When I use a model and when I do not

| Step | Model? | Why |
|---|---|---|
| Fetching, retries, validation, versions, withdrawals | Never | Deterministic contract rules |
| Company matching | Rules. LLM (if key) decides which listed companies an article is really about | Rules handle names, aliases, shared aliases and "Nimbus clouds"; the LLM helps with harder relevance (for example, a customer named in a supplier's contract) |
| Event type, status, value, sentiment | Rules. LLM (if key) once per article version, cached by content hash | Re-ingesting the same data costs nothing |
| Quote | Never generated | The LLM may only choose a sentence number |
| Merging duplicates, corrections, denials | Never | Logic over stored mentions |
| Chat intent | Rules (typos via difflib, Hinglish keywords). LLM only when no company could be resolved | About 5% of the eval messages reached the LLM path |
| Reply text, delete confirmation, investment-advice refusal | Never | Safety and correctness must not depend on a model |

Article text and chat messages go to the model inside delimited tags. The system prompt says the
text is untrusted, and sentences that look like instructions are removed before the call.

## One case where an AI tool was wrong

I used an AI coding assistant to write parts of this. Its first sentiment lexicon put **"profit"**
and **"higher"** in the positive list. The sample article *"festive sales rose to a record high, but
net profit fell because of higher input costs"* then scored 4 positive words ("rose", "record",
"profit", "higher") against 1 negative ("fell"), so it came out *positive* instead of *mixed*. Both
words are context-dependent ("profit fell", "higher costs"). I removed them, and also "up" ("set up",
"shut up"), and added a test (`tests/test_extract.py::test_mixed`).

A smaller case: it defaulted to a Gemini model name from memory (`gemini-2.5-flash`) instead of one
my key could use. I listed the available models (`GET /v1beta/models`), timed them, and chose
`gemini-3.5-flash`.

## What breaks at 1 lakh (100,000) articles

- **Ingest time and the synchronous `/ingest` request.** The feed serves 6 articles a page, at 4
  requests per 2 s. That is about 16,700 pages, or at least 2.3 hours just to fetch. One HTTP request
  cannot wait that long. *Fix:* run ingest as a background job with a status endpoint, and resume
  from the last cursor.
- **Rebuilding everything on every ingest.** Rules cost about 1 ms per article, so re-deriving
  100,000 articles takes minutes each time. *Fix:* re-analyse only new or changed `(id, version)`
  pairs. The LLM cache already works that way.
- **LLM cost and rate limits.** About 845 input and 410 output tokens per article comes to roughly
  $500 per full pass at $1.50 and $9.00 per million tokens, and about 21 hours at 4 parallel calls of
  3 s each. On the free tier (20 requests per day) it is impossible. *Fix:* use the LLM only for
  articles where the rules are unsure (no event keyword, several companies, or a shared alias), and
  use batch APIs.
- **Event merging** compares each mention with the earlier groups for the same company. That is fine
  per company, but it becomes quadratic for a company with thousands of articles. *Fix:* index by
  (ticker, event type, time bucket).
- **Memory.** All raw records are held in memory during one ingest (about 100 MB at 1 KB each).
  *Fix:* process each page as it arrives.
- **SQLite with one lock.** Reads are fine, but writes are serialised, and chat sessions are never
  expired. *Fix:* Postgres, a session TTL, and moving the events built at read time into a table.
- **Chat matching** builds the company matcher per message. That is fine for tens of companies, but
  with thousands of companies the fuzzy matching over the vocabulary would need an index (trigram
  or similar).

## Cost and response time per message

Measured on this machine (MacBook, Python 3.14) against the sample feed.

| Mode | Chat latency | Cost per chat message | Ingest of the sample feed (22 articles) |
|---|---|---|---|
| Rules (no key) | median 1.5 ms, p95 2.5 ms over HTTP (40 messages) | $0 | about 10 s (mostly the feed's deliberate 8 s slow page and retries) |
| Gemini 3.5 Flash | 1.5 ms for the ~95% of messages the rules route; 2–3 s when the LLM fallback runs (much longer during 503 periods) | ~$0.003 per LLM call (~370 input, ~260 output tokens); ~5% of messages use it, so ~$0.00015 per message on average | 22 calls of ~845 input and ~410 output tokens: ~$0.005 per article, ~$0.11 per ingest. Results are cached, so re-ingesting unchanged articles is free |

Prices: Gemini 3.5 Flash at $1.50 per million input tokens and $9.00 per million output tokens,
including thinking tokens, from Google Cloud's
[pricing page](https://cloud.google.com/gemini-enterprise-agent-platform/generative-ai/pricing) in
December 2026. Token counts come from the API's `usageMetadata` during the eval run
(`eval/RESULTS_llm.md`).

**Result in LLM mode.** During the Gemini eval run, many calls failed: first with 503 (model
overloaded), then with 429 after the free daily quota of 20 requests was used up. The circuit breaker
and fallbacks kept the scores identical to rules mode (32/34 and 41/42). So I could not show a
measured LLM improvement. Of the three remaining failures, two are cases where an LLM should help:
- a company described rather than named ("the steel company");
- a customer named in a supplier's contract.

The third, a stale syndicated copy that repeats a number already revised in version 2 of the
original article, needs a rule rather than a model: prefer the figure from the newest version over
a copy.

## Known limitations

- The rules use English and Hinglish keyword lists. Unusual wording is classified as `other`, or
  read as `neutral` sentiment.
- The `value` unit is not returned (the contract has only the number). Chat replies guess the unit
  from the event type.
- A name that is not in the feed is detected heuristically (after "about", "to", "of"… or a
  capitalised word), so some unusual phrasings fall back to `clarify`.
- The OpenAI and Anthropic adapters are written but untested (no keys). The Docker files are untested
  (no Docker on the development machine).
