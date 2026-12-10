# duckdb-sql-agent

Ask a question about a database in plain English and get back a checked, read-only SQL query, the
result, a chart when it makes sense, and a one-line answer.

**Live demo: https://duckdb-sql-agent.vercel.app** (runs on a free model quota, so it's limited to 8
questions a minute per visitor and may occasionally ask you to wait a minute).

```
$ python -m sqlagent "Which 5 nations brought in the most revenue from orders placed in 1995?"
-- attempt 1: ok
WITH revenue_by_nation AS (SELECT n.n_name AS nation, SUM(l.l_extendedprice * (1 - l.l_discount)) AS revenue ...

nation   revenue
JORDAN   14805580.38
MOROCCO  14788538.86
CANADA   14685729.73
EGYPT    14620144.71
ALGERIA  14480617.08
```

Most text-to-SQL demos stop at "the model wrote a query". The parts I cared about here are the ones
you need before you'd let this near a real warehouse: the model only ever sees a curated description
of the schema, its SQL is parsed and checked before anything runs, the database connection itself can't
write or read files, failed queries get one or two chances to fix themselves using the real error
message, and there's an eval set that measures how often the answer is actually right.

![Web demo](docs/web-demo.png)

## Results

Execution accuracy on 41 hand-written questions over TPC-H (12 easy, 14 medium, 12 hard, 3 that the
schema can't answer). A question counts as correct only if the agent's result matches the result of a
hand-written gold query; for the last group, the agent has to say it can't answer instead of making
something up.

| model (on Groq) | accuracy | first try | easy | medium | hard | unanswerable | fixed by repair | median latency | avg tokens |
|---|---|---|---|---|---|---|---|---|---|
| `openai/gpt-oss-120b` | **97.6%** | 97.6% | 12/12 | 14/14 | 11/12 | 3/3 | 0 | 1.8s | 1,990 |
| `openai/gpt-oss-20b` | **95.1%** | 92.7% | 12/12 | 14/14 | 10/12 | 3/3 | 1 | 1.5s | 2,122 |
| `qwen/qwen3.8-27b` | **95.1%** | 95.1% | 12/12 | 14/14 | 11/12 | 2/3 | 0 | 1.3s | 1,970 |

*First try* means the first generated query was already correct. Latency is per question, SQL only
(no written answer), and leaves out time spent waiting on Groq's free-tier rate limit. Tokens are
prompt + completion summed over every model call for the question. Reproduce with
`python evals/run_eval.py --model <name>`.

What the levels mean:

- **easy**: one table, a filter or a group-by ("How many orders are still open?")
- **medium**: joins across 2-4 tables, top-N, business definitions like revenue ("Which 3 nations had
  the most revenue from customers based in them, for orders placed in 1995?")
- **hard**: window functions, anti-joins, profit across five tables, shares of a total, year-over-year
  growth
- **unanswerable**: "What is the average age of our customers?" (there is no age column)

Where it still goes wrong:

- **h10, year-over-year growth** (both gpt-oss models): the query filters the years first and computes
  `LAG()` afterwards, so the first year in range gets no growth number. The SQL runs fine and looks
  reasonable, which is exactly why execution checks matter.
- **h05, revenue share by region** (gpt-oss-20b): grouped by the *supplier's* region, while the gold
  query uses the customer's region. Honestly the question is a bit ambiguous; I left the gold query as
  it was rather than adjust it after seeing the result.
- **h11, customers who spent more than 450,000** (qwen): grouped by customer and counted orders, so it
  returned one row per customer instead of a single count.
- **u03, a customer's email** (qwen): there is no email column. The guard rejected its first two queries,
  and on the third try the model returned the customer's name instead
  of saying it couldn't answer. That's the failure mode I care most about, since it's a confident
  wrong answer.
- The repair loop saved one question (gpt-oss-20b on h12: first query rejected by the guard, the
  rewrite was correct). With a schema card this detailed, most mistakes are logic errors that run
  without any error, so repair can't catch them.

How results are compared (`sqlagent/evaluation.py`): column names and column order don't matter and
extra columns are allowed; row order only matters when the question asks for an ordering; numbers
match within a small tolerance so `ROUND(x, 1)` vs `ROUND(x, 2)` doesn't count as wrong. Everything
else has to match exactly. Per-question results, including the SQL and every failed attempt, are in
[`evals/results/`](evals/results/).

## How it works

```mermaid
flowchart LR
    Q[Question] --> P[Prompt: rules + schema card]
    S[(DuckDB)] -- introspect --> C[Schema card]
    Y[semantic/tpch.yaml<br/>table notes, joins,<br/>business definitions] --> C
    C --> P
    P --> L[LLM]
    L --> G{SQL guard<br/>sqlglot AST}
    G -- rejected --> R[Repair prompt<br/>with the reason]
    G -- ok + LIMIT --> X[Run on read-only<br/>connection, with timeout]
    X -- error --> R
    R --> L
    X -- rows --> A[Result, chart,<br/>one-line answer]
    L -- CANNOT_ANSWER --> U[Says it can't answer]
```

**Schema card.** On startup the agent reads `information_schema`, counts rows, and profiles columns:
short text columns with 25 or fewer distinct values get their values listed (so the model writes
`c_mktsegment = 'BUILDING'`, not `'building'`), and date columns get their range. That gets merged with
`sqlagent/semantic/tpch.yaml`, a small hand-written file with what the schema can't tell you: what each
table is, which keys join, and definitions like "revenue = SUM(l_extendedprice * (1 - l_discount))".
Swapping in another database means writing a new YAML file, not changing code.

**Generation.** One system prompt with the rules, one user message with the schema card and the
question, temperature 0. The model answers with a fenced SQL block, or `CANNOT_ANSWER: <reason>` when
the data isn't there.

**The guard** (`sqlagent/guard.py`) parses the SQL with sqlglot and works as an allow-list:

- exactly one statement, and its root has to be a query (SELECT, WITH, UNION/INTERSECT/EXCEPT)
- no write, DDL, SET, PRAGMA, ATTACH, COPY, INSTALL/LOAD node anywhere in the tree, including inside CTEs
- no functions that read files, URLs or other databases (`read_csv`, `read_parquet`, `glob`,
  `postgres_scan`, `getenv`, ...)
- every table must be in the schema (or be a CTE defined in the same query)
- a LIMIT is added, or capped if the model asked for more rows than the configured maximum

**The connection** is the second layer, so one mistake in the guard isn't enough to do damage. It is
opened `read_only=True` with `enable_external_access=false` (no file system, no network) and then
`lock_configuration=true`, so a query can't switch those back on. Each query runs on its own cursor
with a timer that calls `interrupt()` after 10 seconds.

**Self-repair.** If the guard rejects the SQL or DuckDB raises an error, the agent sends the model its
own query back with the exact reason ("Referenced column "o_date" not found. Candidate bindings:
o_orderdate ...") and asks for a fix. Three attempts in total by default. Every attempt is kept in the
result, so the UI and the eval files show what went wrong and how it was fixed.

**Answer.** Optionally, a second short call turns the first 20 result rows into a one- or two-sentence
answer. It only sees the rows, not the database.

## Quickstart

Python 3.10+.

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt  # everything; see below for smaller installs

python -m sqlagent.data              # builds data/tpch.duckdb (TPC-H, scale factor 0.01)
cp .env.example .env                 # then add a free Groq key: https://console.groq.com/keys
```

The dependencies are split so the deployed API stays small: `requirements.txt` is the agent, the API and
the web page; `requirements-app.txt` adds Streamlit and pandas; `requirements-dev.txt` adds pytest and
ruff on top of both.

Ask from the command line:

```bash
python -m sqlagent "What percentage of line items were returned, for each ship mode?"
```

Run the API and the web demo (http://localhost:8000):

```bash
uvicorn api.main:app --reload
curl -X POST localhost:8000/ask -H "content-type: application/json" \
     -d '{"question": "How many customers have never placed an order?"}'
```

`GET /health`, `GET /schema` (the schema card) and `POST /ask` (`question`, `explain`) are documented at
`/docs`. The page at `/` is plain HTML, CSS and JavaScript in `web/`, with no build step. If the database
file is missing, the API builds it on the first question.

Public-demo limits, all in `api/main.py`: questions up to 300 characters, 8 questions a minute per client
address (in memory, per instance, so best effort), and at most 2 questions running at once so a burst
doesn't burn through the model's rate limit. `SQLAGENT_RATE_LIMIT` and `SQLAGENT_MAX_CONCURRENT` change
the last two.

Run the Streamlit app (needs `requirements-app.txt`; it adds an Evaluation tab,
[screenshot](docs/demo.png)):

```bash
streamlit run app/streamlit_app.py
```

Tests and evals:

```bash
pytest                                            # offline: in-memory DB and a scripted model
python evals/run_eval.py                          # full eval with the model from .env
python evals/run_eval.py --model openai/gpt-oss-20b
python evals/run_eval.py --ids m07,h02 --sleep 2  # a few questions, not saved
```

Settings come from environment variables (see `.env.example`): `SQLAGENT_MODEL`, `SQLAGENT_DB`,
`SQLAGENT_MAX_ATTEMPTS`, `SQLAGENT_ROW_LIMIT`, `SQLAGENT_TIMEOUT`.

## Deploying (Vercel)

`index.py` at the repo root exposes the FastAPI app, which Vercel detects with no config. Import the
repo, keep the root directory as `./`, and set one environment variable, `GROQ_API_KEY`. Vercel installs
`requirements.txt` (runtime only, no Streamlit or pandas).

The project folder is read-only on Vercel and the database file isn't in the repo, so on a fresh
instance the first question builds TPC-H in `/tmp` (DuckDB's tpch extension, a few seconds) and then
opens it read-only with the same safeguards as locally. Later questions on that instance reuse it.

## Layout

```
sqlagent/
  agent.py        the loop: generate -> guard -> run -> repair
  guard.py        sqlglot allow-list checks and LIMIT handling
  db.py           read-only connection, timeout, schema introspection
  schema.py       builds the schema card from the database + semantic YAML
  semantic/       per-database notes (tpch.yaml)
  prompts.py      all prompt text in one place
  llm.py          Groq client (OpenAI-compatible) and a scripted model for tests
  evaluation.py   result comparison used by the eval
  charts.py       picks a line/bar chart from the result shape
  data.py         builds the TPC-H sample database (and rebuilds it on a fresh server)
api/main.py       FastAPI service, abuse limits, serves web/
web/              the demo page: HTML, CSS, JS, self-hosted fonts
index.py          entry point for Vercel
app/              Streamlit app
evals/            question set, runner, saved results
tests/            pytest suite (no network, no API key)
```

## Design notes

- **Why DuckDB.** It's an in-process analytical database: no server to run, fast on aggregations, and
  it can generate TPC-H itself, so anyone can rebuild the exact dataset with one command. The guard and
  the prompt only depend on SQL, so pointing this at Postgres or Snowflake is mostly a new connection
  class and a new YAML file.
- **Why parse instead of regex.** Blocking keywords with a regex either misses things (`WITH x AS
  (DELETE ...)`, a file read hidden in a CTE) or blocks harmless queries (a column called
  `last_update`). Walking the sqlglot AST checks what the query actually does.
- **Why two layers.** The guard can have bugs and parsers have edge cases. The read-only, no-external-
  access, locked connection means the worst case of a guard miss is a slow SELECT, which the timeout
  handles.
- **Why execution accuracy.** Comparing SQL text punishes correct queries written differently. Running
  both queries and comparing results is what matters to the person asking, and it's how benchmarks like
  Spider and BIRD score.
- **Why a semantic YAML file.** Column names don't carry business meaning. "Revenue" here is a formula
  over two columns; without the definition the model guesses `o_totalprice`, which is a different
  number. Keeping this outside the code means the people who own the data can maintain it.
- **Trade-off: a bigger prompt.** The whole schema card goes in every request (roughly 1.2k tokens for
  TPC-H; a whole question averages about 2k tokens including the model's reasoning). That's fine for 8
  tables. For hundreds of tables you'd retrieve the relevant tables first.
- **Why a plain HTML page for the demo.** Streamlit is good for exploring locally, but it's a heavy
  server to host and slow to load on a phone. The public page is three small static files that call the
  same `/ask` endpoint, so the deployed function only carries the agent and FastAPI.

## Limitations and next steps

- The schema card is sent whole. For large warehouses, add table retrieval (embed table descriptions,
  pick the top-k for each question) before generation.
- The question set is small (41) and written by me, so treat the numbers as a regression check, not a
  benchmark. Next would be adding a slice of BIRD or Spider 2.0.
- No conversation memory: every question is independent. Follow-ups ("and for 1996?") would need the
  previous question and SQL in the prompt.
- Row-level permissions aren't modelled. In a real deployment the connection would use a role that can
  only see what the user is allowed to see, rather than trusting the prompt.
- The answer summary can still misread the rows. It only sees the result, which limits how wrong it can
  be, but it isn't checked.

## License

MIT
