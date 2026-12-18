# Manufacturing SQL Analyst

**[Open the live Streamlit demo](https://manufacturing-sql-analyst.streamlit.app/)**

Ask a factory operations question in plain English, inspect the SQL Gemini proposes, and explore the results in a read-only Streamlit dashboard. Four analytics pages work offline against a reproducible SQLite dataset.

**Python 3.12 · SQLite · Streamlit · Plotly · Pandas · Gemini · Pydantic**

![Factory overview showing monthly production, equipment effectiveness, downtime and defects](docs/overview.jpg)

## Try an investigation

> Which three machines had the most unplanned downtime? Return machine code and minutes.

In the synthetic 2025 dataset, **M007 lost 15,950 minutes**, followed by M003 (15,397) and M011 (10,239). Open **Downtime** to compare planned and unplanned stops. In **AI Analyst**, expand the SQL to check that the query counts only unplanned events before exporting the results.

| AI Analyst | Production |
| --- | --- |
| [![AI answer with machine ranking](docs/analyst.jpg)](docs/analyst.jpg) | [![Actual output versus target](docs/production.jpg)](docs/production.jpg) |
| Quality | Downtime |
| [![Rejection rates and defect types](docs/quality.jpg)](docs/quality.jpg) | [![Downtime by machine and cause](docs/downtime.jpg)](docs/downtime.jpg) |

## Run locally

Use Python 3.12 with SQLite 3.37 or newer. Run these PowerShell commands from the repository root. Skip virtual environment creation if you already have an active project environment.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

**First run only.** The first command creates the schema and 43 master rows. The second adds simulated activity. Skip both for an already populated database. The loaders refuse to overwrite existing data.

```powershell
python -m database.seed
python -c "from database.seed import save_transactions; print(save_transactions(seed=42))"
```

Expect 14,101 production runs, 7,195 downtime events and 42,721 defect summaries. Start the dashboard from the same directory.

```powershell
python -m streamlit run frontend/dashboard.py
```

### Optional AI setup

Copy [.env.example](.env.example) to `.env` only if the local file does not exist. Set `GEMINI_API_KEY` privately using [Google AI Studio](https://aistudio.google.com/apikey). The dashboard explicitly selects Gemini. The service also supports OpenAI for programmatic use. Check your provider's quota and billing before live calls.

Gemini receives the question, filter selections, schema and KPI instructions. SQLite rows stay local. Filters guide generated SQL, so inspect the query before relying on its scope. The preview and CSV contain up to 500 rows. Session history keeps the last 10 successful queries.

## Architecture

```mermaid
flowchart LR
    UI[Streamlit] -->|Analytics| Q[Predefined SQL]
    UI -->|Question and filters| L[Gemini]
    L --> P[Structured response]
    P -->|Clarification| UI
    P -->|Candidate SQL| V[SQLite validation]
    Q --> V
    V -->|Approved| R[Read-only executor]
    R --> DB[(SQLite)]
    DB --> UI
```

[Database relationships, security controls and KPI definitions](docs/architecture.md)

## Evaluation

The [saved Gemini 3.5 Flash-Lite run](docs/phase9.json) used 12 questions across three difficulty levels. Only the question and prompt context went to the model.

| Measurement | Result |
| --- | ---: |
| Validated and executed | 12/12 |
| Exact ordered rows, ignoring column aliases | 7/12 (58.33%) |
| Correct after manual review of equivalent labels and extra columns | 11/12 (91.67%) |

The remaining answer reported downtime **seconds** when the question requested a **percentage**. Passing SQL validation cannot guarantee correct business logic. This small benchmark describes one run on synthetic data.

### Verify locally

```powershell
python -m unittest discover
python -m tests.verify_ground_truth
```

The second command compares [12 reference queries](docs/practice.sql) with an independent Python calculation over seed 42 and the [saved answers](docs/ground_truth.json). Both commands run offline. The optional `python -m tests.evaluate_ai` sends live requests and **overwrites** the saved evaluation, including its manual review. Preserve the original before rerunning.

