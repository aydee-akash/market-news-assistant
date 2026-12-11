# Market News Assistant

A backend that collects company news from an unreliable feed, turns it into events and per-company
sentiment with supporting quotes, and answers chat questions about it. It works fully without an LLM
key. A key, if set, is used only for a few things, and every answer the model gives is checked.

- Contract: [API_CONTRACT.md](API_CONTRACT.md). Original brief: [ASSIGNMENT_README.md](ASSIGNMENT_README.md).
- Design decisions, LLM use, cost, latency and scaling: [NOTES.md](NOTES.md).
- Evaluation results: [eval/RESULTS.md](eval/RESULTS.md) (rules mode, the recommended mode) and
  [eval/RESULTS_llm.md](eval/RESULTS_llm.md) (Gemini run).

## Run it

You need Python 3.10 or newer and `make`.

```bash
make feed      # terminal 1: the provided news feed on http://localhost:9000
make run       # terminal 2: this service on http://localhost:8000 (creates .venv on first run)
make check     # terminal 3: the provided smoke check (samples/check.py)
```

`make run` is the one command that runs the service. It creates the virtualenv, installs
`requirements.txt` and starts uvicorn on port 8000. Data is stored in `market_news.db` (SQLite).

Without make:

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Docker (written but **not tested**, because Docker was not available on the development machine):

```bash
docker compose up --build   # the feed keeps running on the host; FEED_URL_OVERRIDE points the container at it
```

### Optional LLM key

Copy `.env.example` to `.env` and set one key. `.env` is in `.gitignore` and is never committed.

| Variable | Provider | Default model |
|---|---|---|
| `GEMINI_API_KEY` | Google Gemini (tested) | `gemini-3.5-flash` |
| `OPENAI_API_KEY` | OpenAI (adapter not tested, no key available) | `gpt-4o-mini` |
| `ANTHROPIC_API_KEY` | Anthropic (adapter not tested, no key available) | `claude-opus-5-5` |

Other settings: `LLM_MODEL` overrides the model, `LLM_DISABLED=1` forces rules mode, `DB_PATH` sets the
SQLite file, and `FEED_URL_OVERRIDE` replaces the feed URL (used by Docker).

**Which mode scores best?** Rules mode is the recommended and best-measured mode: 32/34 article cases
and 41/42 chat messages, about 2 ms per message and no cost. Gemini's free tier allows only 20 requests
per day per model, which is not enough for one ingest of the sample feed (about 22 article calls).
See NOTES.md.

## Tests and evaluation

```bash
make test    # 32 pytest tests: validation, extraction, events, chat flows, end-to-end ingest against the real feed
make eval    # 34 article cases + 42 chat messages on two datasets -> eval/RESULTS.md
```

The eval runs the **unmodified** `feed/server.py` twice:
- on the sample `feed/data.json`;
- on [`eval/alt_data.json`](eval/alt_data.json), a second dataset with different companies, written to
  check that nothing is hard-coded.

The alt dataset adds new traps:
- a river with the same name as a company;
- a correction without the word "correction";
- a rumour that is later confirmed;
- a "SYSTEM:" prompt injection;
- a stale syndicated copy after a version update;
- a customer named in a supplier's contract.

The cases are in [eval/article_cases.json](eval/article_cases.json) and
[eval/chat_cases.json](eval/chat_cases.json). The results files list what still fails.

## Architecture

```
            POST /ingest                                   GET /companies/{t}/timeline|sentiment
                 |                                                      |
   feed_client ---> validate ---> articles table ---> rebuild() ---> mentions table ---> events.build_events
   (retries:        (required      (highest valid      | per article:                     (merge duplicates,
    429/5xx/         fields, ISO    version per id,    | entities -> extract (rules)       corrections, denials;
    timeouts/        8601 dates)    withdrawn kept     | [-> LLM refine, validated,        latest value wins)
    bad JSON)                       but excluded)      |    cached by content hash]
                                                                                                |
   POST /chat ---> understand (intent rules, typos, Hinglish, company matching)                 |
                     ---> router (session state, clarify, confirm-before-delete, refuse) ---> replies (templates
                     [---> LLM intent fallback only when rules found nothing]                  filled from stored data)
```

| Path | What it does |
|---|---|
| `app/ingest/feed_client.py` | Follows `next_cursor`. Retries 429 (honouring `Retry-After`), 5xx, timeouts and truncated JSON with backoff. Guards against cursor loops. |
| `app/ingest/validate.py` | Rejects records with a missing or empty `id`, `headline` or `body`, or a non-ISO-8601 `published_at`. The highest valid version of each id wins. |
| `app/nlp/text.py` | HTML to text (tags removed, entities decoded), sentence splitting (each sentence is an exact substring of the cleaned body), prompt-injection detection. |
| `app/nlp/entities.py` | Company matching. A full name or ticker is a strong match. An alias counts only when unique to one company and the article reads like business news. A shared alias never decides alone. |
| `app/nlp/extract.py` | Rule-based event type, status (confirmed, rumour, denied), main number (including "X, not Y" corrections), per-company sentiment (English and Hinglish words) and quote. |
| `app/nlp/events.py` | Merges mentions of one real-world event. The value comes from the latest figure, and any denial makes the event `denied`. |
| `app/llm.py` | Optional provider adapters, extraction and intent prompts, validation, cache, circuit breaker. |
| `app/chat/*` | Intent and company understanding, session state, replies. |
| `app/service.py`, `app/db.py`, `app/main.py` | Use cases, SQLite storage, FastAPI routes. |

Behaviour worth knowing:
- **Ingesting twice changes nothing.** Articles are upserted by id and version, and derived data is
  rebuilt from them.
- **Deleting a company** removes its rows and stores a tombstone, so a later ingest does not bring it
  back. `POST /reset` clears everything, including tombstones.
- **Unknown tickers** return 404 on the timeline and sentiment endpoints.
- **A company with no data** (or a deleted one) returns an empty list.
- **Article text and chat messages are untrusted.** Instruction-like sentences in articles are dropped
  before analysis. Chat replies are built only from stored data. Deletion always needs a "yes" on the
  next turn.
