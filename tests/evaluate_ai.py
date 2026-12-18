"""Explicit live evaluation: python -m tests.evaluate_ai. Never run by discovery."""
import json
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

from services.llm_service import generate_sql, LLMError
from services.query_executor import execute_query
from services.sql_validator import SQLValidationError

DOCS = Path(__file__).resolve().parents[1] / "docs"
MODEL = "gemini-3.5-flash-lite"


def main():
    os.environ.update(LLM_PROVIDER="gemini", GEMINI_MODEL=MODEL)
    cases = json.loads((DOCS / "ground_truth.json").read_text(encoding="utf8"))["cases"]
    report = dict(model=MODEL, started=datetime.now(timezone.utc).isoformat(),
                  scoring="Ordered rows, ignoring aliases. Failures count as misses.", cases=[])
    path = DOCS / "phase9.json"
    for case in cases:
        start = time.monotonic()
        item = {k: case[k] for k in ("id", "question", "level")}
        item["expected"] = {k: case[k] for k in ("columns", "rows")}
        item["match"] = False
        try:
            answer = generate_sql(case["question"])
            item["sql"] = answer.sql
            if answer.requires_clarification:
                item["status"] = "clarification"
            else:
                # The executor validates before executing in read-only mode.
                actual = execute_query(answer.sql)
                item.update(actual=actual, status="executed", match=actual["rows"] == case["rows"])
        except LLMError as error:
            item.update(status="generation failed", error=str(error))
        except SQLValidationError:
            item["status"] = "rejected"
        except sqlite3.Error:
            item["status"] = "execution failed"
        item["seconds"] = round(time.monotonic() - start, 2)
        report["cases"].append(item)
        report["matches"] = sum(c["match"] for c in report["cases"])
        report["total"] = len(cases)
        path.write_text(json.dumps(report, indent=2), encoding="utf8")
        print(item["id"], item["status"], item["match"], item.get("error", ""), flush=True)
        if len(report["cases"]) < len(cases):
            time.sleep(5)


if __name__ == "__main__":
    main()
