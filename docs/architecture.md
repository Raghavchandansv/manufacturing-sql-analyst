# Database and execution architecture

[Back to the dashboard guide](../README.md)

## Factory data model

```mermaid
erDiagram
    production_lines ||--o{ machines : contains
    machines ||--o{ production_records : runs
    products ||--o{ production_records : identifies
    shifts ||--o{ production_records : schedules
    machines ||--o{ downtime_records : experiences
    shifts ||--o{ downtime_records : covers
    downtime_reasons ||--o{ downtime_records : explains
    production_records ||--o{ defect_records : contains
    defect_types ||--o{ defect_records : classifies
```

[Schema](../database/schema.sql) · [Simulation and loading](../database/seed.py)

One production record represents one product run on a machine within a shift. The production date follows the shift start, including overnight work. Each rejected unit has one primary defect. Aggregate defects by run before joining to production to avoid multiplying output.

Downtime events belong to a machine and shift. For run-level losses, intersect each stop with the run interval and sum only the overlapping seconds. Scheduled breaks are already excluded from planned production minutes.

## Metric definitions

| Metric | Calculation across selected runs |
| --- | --- |
| Achievement | Total units / planned units |
| Quality | Good units / total units |
| Rejection | Rejected units / total units |
| Availability | Operating seconds / planned production seconds |
| Performance | Sum of units × applicable ideal cycle seconds / operating seconds |
| Overall equipment effectiveness | Sum of good units × applicable ideal cycle seconds / planned production seconds |

Convert ratios to percentages. A zero denominator leaves the rate undefined. Weight each run by its own cycle time before summing to account for product mix.

## Query controls

1. [LLM service](../services/llm_service.py) separates the user question from schema instructions and parses a structured response. Clarifications bypass execution.
2. [Validator](../services/sql_validator.py) compiles a single candidate using SQLite EXPLAIN against an empty schema. The authorizer restricts tables, functions and operations.
3. [Executor](../services/query_executor.py) opens SQLite in read-only mode with query-only enforcement and the same authorizer. The AI preview uses a five-second progress guard and limits displayed rows.
4. [Dashboard](../frontend/dashboard.py) presents SQL, results, optional charts and CSV export. Reviewing a session snapshot does not call the model again.

The dashboard is intended for local use with synthetic data. Sidebar filters do not enforce access permissions.

