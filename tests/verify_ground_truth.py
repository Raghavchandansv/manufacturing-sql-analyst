"""Run from project root: python -m tests.verify_ground_truth [--save]."""
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

from database import seed


def references():
    rows, stops = seed.simulate(42)
    counts = [Counter() for _ in range(13)]
    (units, rejects, zero, shifts, bad, lost, lines, products, dims,
     months, good_seconds, planned, affected) = counts
    quarters = {q: [0, 0, 0] for q in range(1, 5)}
    for row in rows:
        r = row.plan
        m, d, s = r.machine_id, r.production_date, r.shift_id
        n = row.total_quantity
        units[m] += n
        rejects[m] += row.rejected_quantity
        zero[str(d), m, s] += n
        shifts[s] += n
        bad[s] += row.rejected_quantity
        lines[seed.MACHINES[m-1][4]] += n
        products[r.product_id] += n
        dims[r.product_id] += sum(row.defects.get(i, 0) for i in (1, 2))
        months[str(d)[:7]] += n
        good_seconds[m] += (n-row.rejected_quantity)*r.ideal_cycle_time_seconds
        planned[m] += r.planned_production_minutes*60
        if m == 3:
            q = quarters[(d.month-1)//3+1]
            q[0] += r.planned_production_minutes*60
            q[1] += row.operating_minutes*60
            q[2] += n*r.ideal_cycle_time_seconds
    for (day, m, _), events in stops.items():
        for e in events:
            if e.reason_id in (1, 2, 3, 7, 8):
                lost[m] += (e.end-e.start)//seed.MINUTE
            if e.reason_id == 7:
                affected.setdefault(str(day), set()).add(m)

    def rank(pairs):
        return sorted(pairs, key=lambda x: (-x[1], x[0]))

    yield [[len(seed.MACHINES)]]
    yield [list(s[1:]) for s in seed.SHIFTS]
    yield [[units.total(), rejects.total(), units.total()-rejects.total()]]
    yield sorted(list(k) for k, n in zero.items() if not n)
    yield rank([seed.SHIFTS[s-1][1], round(100*bad[s]/n, 2)] for s, n in shifts.items())
    yield rank([f"M{m:03}", n] for m, n in lost.items())[:3]
    yield sorted([d, len(ms)] for d, ms in affected.items())
    yield rank([seed.LINES[i-1][1], n] for i, n in lines.items())
    yield rank([f"P{i:03}", round(100*dims[i]/n, 2)] for i, n in products.items())[:3]
    monthly = []
    prior = None
    for month, n in sorted(months.items()):
        monthly.append([month, n, None if not prior else round(100*(n-prior)/prior, 2)])
        prior = n
    yield monthly
    yield rank([f"M{m:03}", round(100*good_seconds[m]/planned[m], 2)] for m in units)
    yield [[q, round(100*(p-o)/p, 2), round(100*i/o, 2)] for q, (p,o,i) in quarters.items()]


def main():
    docs = Path(__file__).resolve().parents[1] / "docs"
    queries = (docs / "practice.sql").read_text(encoding="utf8").strip().split(";\n\n")
    result = {"seed": 42, "year": 2025, "rules": "Use production dates. Round percentages to two decimals. Compare ordered rows.", "cases": []}
    db = sqlite3.connect(seed.DATABASE.as_uri()+"?mode=ro", uri=True)
    try:
        db.execute("PRAGMA query_only=ON")
        for i, (block, expected) in enumerate(zip(queries, references(), strict=True), 1):
            header, sql = block.split("\n", 1)
            level, question = header[3:].split(" | ")
            cursor = db.execute(sql)
            rows = [list(row) for row in cursor]
            if rows != expected:
                raise ValueError(f"Q{i}: {rows} != {expected}")
            result["cases"].append(dict(id=i, level=level, question=question, sql=sql,
                                        columns=[c[0] for c in cursor.description], rows=rows))
    finally:
        db.close()
    path = docs / "ground_truth.json"
    if "--save" in sys.argv:
        path.write_text(json.dumps(result, indent=2)+"\n", encoding="utf8")
    elif json.loads(path.read_text(encoding="utf8")) != result:
        raise ValueError("Saved answers differ")
    print(len(result["cases"]), "verified queries")


if __name__ == "__main__":
    main()
