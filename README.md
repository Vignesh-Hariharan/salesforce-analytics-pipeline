# Salesforce Opportunity Analytics Pipeline

[![CI](https://github.com/Vignesh-Hariharan/salesforce-analytics-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/Vignesh-Hariharan/salesforce-analytics-pipeline/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](https://www.python.org/)
[![Snowflake](https://img.shields.io/badge/Snowflake-29B5E8.svg)](https://www.snowflake.com/)
[![dbt](https://img.shields.io/badge/dbt-FF694B.svg)](https://www.getdbt.com/)
[![Kestra](https://img.shields.io/badge/Kestra-6667AB.svg)](https://kestra.io/)

A request-driven reporting pipeline for Salesforce opportunity data. Tagging an
Asana task queues a run, picked up by a 6-hourly Kestra poller (or a manual
trigger). The workflow extracts opportunities from the Salesforce API, loads
raw tables in Snowflake, transforms them with dbt into analytics marts,
renders four charts with matplotlib, and delivers the results to Slack and
back to the Asana task.

Built as a proof of concept to show end-to-end pipeline design: batched API
extraction, idempotent `MERGE` loads into a raw landing layer, governed metric
derivation in dbt (funnel, time-in-stage, forecast weights), a single
parameterized Kestra subflow with a scheduled poller and a failure handler, plus
unit tests and CI.

**What this demonstrates:** orchestration (Kestra), ELT with dbt on Snowflake,
API extraction with batching, idempotent loads, metric derivation in SQL, and a
tested, CI-checked codebase.

An optional final step asks an LLM for a short written read of the charts: a
headline, then one finding per chart with its impact, a next step, and a
severity. It is a thin enrichment layer — the numbers come from SQL, and the
pipeline runs fine without it (see [Optional LLM commentary](#optional-llm-commentary)).

## Demo

**1. Request a report.** Create an Asana task and tag it with the workflow to run.

<img src="docs/images/asana-task-creation.gif" alt="Creating an Asana task and tagging it sales-pipeline-health" width="900"/>

**2. Run and deliver.** The Kestra poller picks up the tagged task and runs the
pipeline. The report lands in Slack with each chart under its finding, and the
Asana task is closed with the charts attached.

<img src="docs/images/kestra-workflow-slack.gif" alt="Kestra running the poller, the Slack report scrolling through findings and charts, then the completed Asana task" width="900"/>

<details>
<summary><b>The completed Asana task</b></summary>
<br>
<img src="docs/images/asana-completed-task.png" alt="Completed Asana task with the tag, four chart attachments and the formatted summary comment" width="450"/>
</details>

## Architecture

<p align="center">
  <img src="docs/images/architecture.svg" alt="Architecture: Asana request, Kestra poller and parameterized subflow, Python extract and MERGE load from the Salesforce API, dbt staging, intermediate and marts in Snowflake, charts delivered to Slack and Asana, with a failure handler and CI" width="100%"/>
</p>

## Failed requests and retries

After execution retries are exhausted, the failure handler posts an Asana failure comment and alerts Slack. The scheduled poller checks task history and skips failed requests until a newer comment containing exactly `Retry analytics` is added. A failure to read task history also blocks dispatch. Tasks stay open for investigation. Manual triggers remain available. If posting the failure comment itself fails, investigate before resuming scheduled polling.

## Workflows

| Asana tag                | Charts produced                                                                                                  | Use case                       |
|--------------------------|-------------------------------------------------------------------------------------------------------------------|--------------------------------|
| `sales-pipeline-health`  | Stage distribution · forward progression by stage (from `OpportunityHistory`) · time per stage · 12-week new-opp trend | Identifying bottlenecks        |
| `rep-performance`        | Close rate by rep · avg deal size by rep · activities vs. outcome · activity distribution                          | Coaching, performance reviews  |
| `revenue-forecast`       | Pipeline waterfall · stage win-probability (historical with default fallback) · revenue trend · pipeline age      | Forecast review, board prep    |

### How funnel progression is computed

Funnel progression uses `OpportunityHistory` rows from Salesforce
(loaded to `raw_stage_history`, modeled through dbt into `fct_stage_conversion`)
and is computed as a cohort: of the opportunities that reached a stage, the share
that later moved further down the funnel. Skipping a stage counts as moving on,
and opportunities still open in that stage are left out until they move or close.

Salesforce also writes an `OpportunityHistory` row when the amount, probability or
close date changes, so time in stage collapses repeat rows for the same stage and
counts only finished stints.

### How the forecast weights are computed

Win probability per stage is modeled in dbt (`fct_stage_win_probability`) as
`won / closed` from historical opportunities that ever entered that stage.
Stages with fewer than ten closed opportunities fall back to documented defaults
from the `default_stage_weights` seed; the chart and Slack message both flag
which stages used the fallback so the number is never confused with a fitted
estimate.

### Optional LLM commentary

After the charts are rendered, an optional step sends them plus the SQL metric
summary to the Gemini API (`gemini-3.5-flash-lite`). The response is constrained
to a JSON schema (`clients/gemini_client.py`): a one-line headline, one finding
per chart with impact, action and a high/medium/low severity, and a list of data
caveats for charts that look like a data problem rather than a business result.
Slack and Asana render that same structure. This is the only part of the
pipeline that touches a model, and it is deliberately non-critical:

- If `GEMINI_API_KEY` is unset, the step is skipped.
- If the API call fails, the run logs a warning and continues.
- A typical run costs well under a cent; tokens and cost are logged to `pipeline_runs`.

Either way the metrics, charts, Slack message, and Asana delivery are unaffected
— the commentary is narrative on top of numbers that are already final.

## Design decisions

- **Request-driven, not scheduled reporting.** Reports run when someone asks for
  one, from the tool they already work in. Polling Asana every 6 hours avoids
  exposing a public webhook endpoint; the cost is up to 6 hours of latency, and
  the manual trigger covers urgent requests.
- **Python extracts and loads; dbt transforms.** The loader does no derivation.
  Every metric lives in versioned SQL with schema tests, so a definition change is
  a reviewed diff rather than an edit buried in Python.
- **MERGE on natural keys.** Loads are idempotent: rerunning a workflow, or
  retrying a failed one, updates rows instead of duplicating them.
- **One parameterized subflow.** The poller and the manual trigger call the same
  `analytics-workflow`, and failures go to one handler through Kestra's `errors`
  branch, so all three workflows share a single code path.
- **Business rules as seeds.** Stage order and default win probabilities are
  seed files, reviewable in one place instead of hard-coded in SQL or Python.
- **Historical weights with a minimum sample.** A stage uses its own won / closed
  rate once it has 10 closed opportunities (`min_stage_sample`); below that it
  falls back to the seeded default, and every output row says which one was used.
- **LLM commentary is non-critical.** It runs after the metrics and charts are
  final. A missing key or an API error is logged and the run continues.

What I'd change for production volume: incremental extraction on `SystemModstamp`
with a periodic full reconciliation, Asana webhooks instead of polling, a prebuilt
runtime image instead of installing dependencies at task start, and running the
dbt tests inside the pipeline so a failed test blocks delivery.

## Tech stack

- **Kestra** — orchestration (subflow + ForEach + failure handler)
- **Salesforce REST/SOQL** — `Opportunity`, `Task`, `OpportunityHistory`
- **Snowflake** — raw landing tables + dbt marts + `pipeline_runs`
- **dbt** — staging, intermediate, and mart models with schema tests
- **Python 3.11** — pandas, matplotlib, simple-salesforce, snowflake-connector-python
- **Slack** — Block Kit report with the charts inline (bot token), or text-only via an incoming webhook
- **Asana** — request intake (tag-based) and result delivery
- *Optional* — LLM chart commentary via the Gemini API (`google-genai`); skipped cleanly when no key is set

## Setup

### 1. Prerequisites

- Docker Desktop
- Salesforce org with `OpportunityHistory` enabled (default for standard editions; a free Developer Edition org works)
- Snowflake account
- Slack: a bot token with `chat:write` and `files:write` plus a channel ID (charts inline), or an incoming-webhook URL (text only)
- Optional: Asana account + PAT + project GID
- Optional: Gemini API key (enables the LLM chart commentary)

### 2. Configure secrets

There are two `.env` files because there are two execution paths:

| File                | Used by               | Format                                            |
|---------------------|-----------------------|---------------------------------------------------|
| `.env`              | local `python main.py`| Plain values, no prefix                           |
| `.env.docker`       | docker-compose / Kestra | Base64-encoded values prefixed `KESTRA_SECRET_*` |

```bash
cp .env.example         .env          # local Python
cp .env.docker.example  .env.docker   # docker-compose
```

Then fill them in. The Kestra flows decode the base64 values at task start.
Base64 is encoding, not encryption — both files are gitignored, but the
`.env.docker` form is no more secure than `.env`.

`.env.docker` also carries three plain (non-base64) values that configure the
local stack rather than the pipeline: `KESTRA_BASIC_AUTH_USERNAME` (a valid
email), `KESTRA_BASIC_AUTH_PASSWORD`, and `KESTRA_DB_PASSWORD`. The compose
file falls back to weak defaults when they are unset, so set them before
exposing the stack beyond localhost.

Access notes:
- **Salesforce:** set `SALESFORCE_CONSUMER_KEY` / `SALESFORCE_CONSUMER_SECRET`
  from an External Client App with the client credentials flow enabled and a
  run-as user. Newer orgs disable SOAP username/password login, which the
  username, password and security token variables fall back to.
- **Snowflake:** `SNOWFLAKE_PRIVATE_KEY_PATH` enables key-pair auth; the
  password is only needed without it.
- **Slack:** invite the bot to the channel. Without a bot token the report goes
  to the webhook as text, because webhooks cannot carry files.

### 3. Create Snowflake objects

```bash
snowsql -f sql/setup_snowflake.sql
# or paste it into the Snowflake UI
```

Re-run this script when upgrading from the pre-dbt layout (`fact_opportunities`,
`dim_activities`, `dim_stage_history`). It drops those legacy tables and creates
the `raw_*` landing tables the loader writes to today.

### 4. Create the three Asana tags

`sales-pipeline-health`, `rep-performance`, `revenue-forecast` (lowercase, exact).

### 5. Start Kestra

```bash
cd docker
docker compose --env-file ../.env.docker up -d --build
open http://localhost:8080
```

Kestra requires Basic Authentication; log in with the
`KESTRA_BASIC_AUTH_USERNAME` / `KESTRA_BASIC_AUTH_PASSWORD` values from
`.env.docker`. The UI and API are bound to `127.0.0.1` only — put the stack
behind an authenticating reverse proxy before exposing it to a network.

In the Kestra UI, create the four flows under the `salesforce.analytics`
namespace:

- `kestra/flows/analytics-workflow.yml`
- `kestra/flows/analytics-failure-handler.yml`
- `kestra/flows/asana-poller.yml`
- `kestra/flows/manual-trigger-workflow.yml`

## Usage

### Scheduled (every 6 hours)

Tag any incomplete Asana task in the configured project with one of the three
workflow tags. The next poll picks it up, runs the analysis, attaches the four
charts, posts the structured Slack message, and marks the task complete.

### Manual

In the Kestra UI run `manual-trigger-workflow`, pick one or more workflow
types, optionally pass an Asana task GID + URL, and execute.

### From a developer's machine

```bash
cd python
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python main.py sales-pipeline-health           # no Asana side-effects
python main.py revenue-forecast <task_gid> <task_url>
python main.py sales-pipeline-health --skip-ai # metrics + charts only, no LLM step
```

## Data model

### Raw landing (Python MERGE)

| Table               | Purpose                                                         |
|---------------------|-----------------------------------------------------------------|
| `raw_opportunities` | Current Salesforce opportunity snapshot per run.                  |
| `raw_activities`    | Linked `Task` rows per opportunity.                             |
| `raw_stage_history` | `OpportunityHistory` transitions.                               |
| `pipeline_runs`     | Run audit log: status, records processed, error text, optional LLM token/cost. |

### dbt marts (workflows read these)

| Model                         | Purpose                                                                |
|-------------------------------|------------------------------------------------------------------------|
| `fct_opportunities`           | Opportunity grain with `days_open`, `days_to_close`, `total_activities`. |
| `fct_pipeline_summary`        | Single-row pipeline health headline metrics.                           |
| `fct_pipeline_stage_metrics`  | Open pipeline by stage.                                                |
| `fct_stage_conversion`        | Cohort funnel progression by stage, from stage history.                |
| `fct_stage_duration`          | Average days per stage.                                                |
| `fct_stage_win_probability`   | Governed win probability with historical/default flag.                 |
| `fct_revenue_forecast`        | Weighted forecast by open stage.                                       |
| `fct_rep_performance`         | Closed-opportunity metrics per rep.                                    |

## Tests

```bash
cd python
pip install -r requirements-dev.txt
pytest
```

The suite covers the parts most likely to drift silently: the Slack message
layout, retry semantics, prompt rendering, environment-variable fallback,
and revenue-forecast metric assembly from dbt marts. CI runs `ruff`, `pytest`,
`dbt parse`, and a YAML lint over the Kestra flows on every PR.

## Project layout

```
.
├── .github/workflows/ci.yml
├── dbt/                                # dbt project (staging → marts)
├── docker/docker-compose.yml
├── kestra/flows/
│   ├── analytics-workflow.yml          # parameterized subflow
│   ├── analytics-failure-handler.yml   # Slack + Asana alert on failure
│   ├── asana-poller.yml                # 6h schedule, dispatches via subflow
│   └── manual-trigger-workflow.yml
├── python/
│   ├── clients/                        # salesforce, snowflake, gemini, slack, asana
│   ├── workflows/                      # one module per analysis type, plus shared extract/load
│   ├── config/                         # settings + prompts
│   ├── utils/                          # logger, retry, dbt runner, chart cleanup
│   ├── tests/
│   ├── main.py
│   ├── requirements.txt
│   └── requirements-dev.txt
├── sql/setup_snowflake.sql
└── outputs/charts/                     # generated PNGs (gitignored, pruned after 7 days)
```

## Operational notes

- Each run pulls every open opportunity plus those closed in the last 180 days, so open deals and recent outcomes stay current.
- Snowflake warehouse: `X-Small`, auto-suspend 60s.
- Salesforce SOQL `IN (...)` is batched at 200 IDs per request to stay well
  under the 100 KB query limit.
- Loads MERGE one row at a time through `executemany`, sent in chunks of 500 rows, with a single commit per table load.
- A failed Kestra execution invokes the `analytics-failure-handler` subflow,
  which posts the workflow type, execution ID, and error to Slack, and (when
  triggered by a tagged task) leaves a failure comment on the Asana task.
- All credentials are read from `.env` / `.env.docker`, neither of which is
  committed.

## License

MIT
