"""Create the local SQLite database with master data only. Run python -m database.seed."""

import os
import sqlite3
from collections import Counter
from itertools import groupby
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

SCHEMA = Path(__file__).resolve().with_name("schema.sql")
DATABASE = SCHEMA.parent.parent / "data" / "manufacturing.db"

# Stable IDs let future simulations refer to the same equipment on every build.
LINES = [
    (1, "Line A", "CNC Machining"),
    (2, "Line B", "Precision Turning"),
    (3, "Line C", "Component Assembly"),
]

# Only installation years were specified. January 1 is a synthetic placeholder.
MACHINES = [
    (1, "M001", "CNC-001", "CNC Milling", 1, "2021-01-01"),
    (2, "M002", "CNC-002", "CNC Milling", 1, "2020-01-01"),
    (3, "M003", "CNC-003", "CNC Milling", 1, "2016-01-01"),
    (4, "M004", "CNC-004", "CNC Milling", 1, "2023-01-01"),
    (5, "M005", "LATHE-001", "CNC Turning", 2, "2022-01-01"),
    (6, "M006", "LATHE-002", "CNC Turning", 2, "2019-01-01"),
    (7, "M007", "LATHE-003", "CNC Turning", 2, "2015-01-01"),
    (8, "M008", "LATHE-004", "CNC Turning", 2, "2024-01-01"),
    (9, "M009", "ASM-001", "Assembly", 3, "2021-01-01"),
    (10, "M010", "ASM-002", "Assembly", 3, "2020-01-01"),
    (11, "M011", "ASM-003", "Assembly", 3, "2018-01-01"),
    (12, "M012", "ASM-004", "Assembly", 3, "2023-01-01"),
]

PRODUCTS = [
    (1, "P001", "Motor Shaft", "Turned Parts"),
    (2, "P002", "Bearing Housing", "Machined Parts"),
    (3, "P003", "Mounting Bracket", "Machined Parts"),
    (4, "P004", "Gear Blank", "Turned Parts"),
    (5, "P005", "Precision Bush", "Turned Parts"),
    (6, "P006", "Hydraulic Block", "Machined Parts"),
    (7, "P007", "Flange Plate", "Machined Parts"),
    (8, "P008", "Gear Assembly", "Assembly"),
    (9, "P009", "Bearing Assembly", "Assembly"),
    (10, "P010", "Coupling Assembly", "Assembly"),
]

SHIFTS = [
    (1, "Morning", "06:00:00", "14:00:00"),
    (2, "Evening", "14:00:00", "22:00:00"),
    (3, "Night", "22:00:00", "06:00:00"),
]

DOWNTIME_REASONS = [
    (1, "Mechanical Breakdown", "Unplanned"),
    (2, "Electrical Failure", "Unplanned"),
    (3, "Material Shortage", "Unplanned"),
    (4, "Preventive Maintenance", "Planned"),
    (5, "Tool Change", "Planned"),
    (6, "Machine Setup", "Planned"),
    (7, "Power Failure", "Unplanned"),
    (8, "Operator Unavailable", "Unplanned"),
]

DEFECT_TYPES = [
    (1, "Oversize", "Dimensional"),
    (2, "Undersize", "Dimensional"),
    (3, "Surface Scratch", "Surface"),
    (4, "Crack", "Structural"),
    (5, "Burr", "Finishing"),
    (6, "Missing Component", "Assembly"),
    (7, "Incorrect Assembly", "Assembly"),
]


# Simulation inputs are kept outside SQLite. Tuple order follows master IDs.
DEMAND = (.90, .95, 1, 1, 1.05, 1.05, .95, .90, 1.10, 1.15, 1.10, .85)
HOLIDAYS = {date(2025, 1, 1), date(2025, 12, 25)}
PRODUCTS_BY_LINE = {1: (2, 3, 6, 7), 2: (1, 4, 5), 3: (8, 9, 10)}
CYCLE_SECONDS = (40, 65, 50, 35, 25, 90, 55, 75, 60, 45)
CYCLE_FACTORS = (1, 1.01, 1.03, .98, 1, 1.02, 1.04, .98, 1, 1.01, 1.03, .99)
RUNNING_SPEED = (.94, .91, .84, .97, .95, .92, .82, .97, .93, .91, .87, .96)
SHIFT_SPEED = (1, .98, .94)


@dataclass(frozen=True)
class PlannedRun:
    production_date: date
    machine_id: int
    product_id: int
    shift_id: int
    run_start: datetime
    run_end: datetime
    break_start: datetime | None
    planned_production_minutes: int
    ideal_cycle_time_seconds: float
    planned_quantity: int
    expected_speed: float


def working_days():
    """Shifts may finish on a closed day but cannot start on one."""
    day = date(2025, 1, 1)
    while day.year == 2025:
        if day.weekday() != 6 and day not in HOLIDAYS:
            yield day
        day += timedelta(days=1)


def generate_schedule(seed: int = 42) -> list[PlannedRun]:
    """Plan runs in memory only. Demand changes shift utilization, not machine speed."""
    rng = Random(seed)
    runs = []
    for day in working_days():
        utilization = min(1.0, .90 * DEMAND[day.month - 1])
        for shift, _, start, end in SHIFTS:
            opening = datetime.combine(day, time.fromisoformat(start))
            closing_time = datetime.combine(day, time.fromisoformat(end))
            if closing_time <= opening:
                closing_time += timedelta(days=1)
            meal = opening + timedelta(hours=4)
            for machine, _, _, _, line, _ in MACHINES:
                if rng.random() >= utilization:
                    continue
                count = rng.choices((1, 2, 3), weights=(65, 30, 5))[0]
                products = rng.sample(PRODUCTS_BY_LINE[line], count)
                duration = (closing_time - opening) / count
                for i, product in enumerate(products):
                    begin = opening + i * duration
                    finish = begin + duration
                    # Equal 480/240/160 minute slots keep the entire break in one run.
                    pause = meal if begin <= meal < finish else None
                    minutes = int(duration.total_seconds() / 60) - (30 if pause else 0)
                    cycle = round(CYCLE_SECONDS[product - 1] * CYCLE_FACTORS[machine - 1], 2)
                    # Integer hundredths avoid floating-point floor errors at exact targets.
                    target = minutes * 60 * 90 // round(cycle * 100)
                    speed = RUNNING_SPEED[machine - 1] * SHIFT_SPEED[shift - 1]
                    runs.append(PlannedRun(day, machine, product, shift, begin, finish,
                                           pause, minutes, cycle, target, speed))
    return runs


FAILURE_RISK = (.18, .23, .40, .10, .15, .22, .45, .09, .18, .20, .30, .12)
REJECT_RISK = (.015, .020, .035, .008, .012, .018, .040, .007, .020, .025, .032, .010)
DEFECT_WEIGHTS = {
    1: (25, 20, 25, 10, 20, 0, 0),
    2: (30, 30, 15, 5, 20, 0, 0),
    3: (0, 0, 20, 5, 0, 40, 35),
}
# Minimum, most likely and maximum minutes by reason ID.
STOP_LENGTHS = {
    1: (20, 35, 120), 2: (15, 25, 90), 3: (10, 20, 60), 4: (30, 60, 120),
    5: (5, 10, 20), 6: (10, 15, 40), 7: (10, 25, 60), 8: (5, 10, 30),
}
MINUTE = timedelta(minutes=1)


@dataclass(frozen=True)
class Stop:
    reason_id: int
    start: datetime
    end: datetime


@dataclass(frozen=True)
class Production:
    plan: PlannedRun
    operating_minutes: int
    total_quantity: int
    rejected_quantity: int
    defects: dict[int, int]


def simulate_shift(runs, rng, maintenance, breakdown):
    """Reserve each minute once. -1 marks a break, 0 running, positive IDs stops."""
    first = runs[0]
    machine, day, shift = first.machine_id, first.production_date, first.shift_id
    line = MACHINES[machine - 1][4]
    start = first.run_start
    slots = [0] * 480
    slots[240:270] = [-1] * 30
    # M003 deteriorates until its first scheduled October service.
    wear = ((0, .5, 1, -.6)[(day.month - 1) // 3] if machine == 3 else 0)

    def reserve(reason, offset=None, length=None):
        low, mode, high = STOP_LENGTHS[reason]
        duration = length or round(rng.triangular(low, high, mode))
        if offset is None:
            offset = rng.randint(0, 480 - duration)
        for i in range(offset, min(480, offset + duration)):
            if slots[i] == 0:
                slots[i] = reason

    if breakdown:
        reserve(1, 0, 480)
    else:
        # Shared events have the same clock window on every affected machine.
        if day == date(2025, 9, 16) and shift == 1:
            reserve(7, 90, 40)
        if day == date(2025, 5, 14) and shift == 2 and line == 2:
            reserve(3, 60, 45)
        if maintenance:
            reserve(4, 0)
        for run in runs[1:]:
            offset = (run.run_start - start) // MINUTE
            reserve(6, 270 if offset == 240 else offset)
        if line != 3 and rng.random() < .12:
            reserve(5)
        if rng.random() < FAILURE_RISK[machine - 1] + .20 * wear:
            reason = rng.choices((1, 2, 3, 8), (65 if machine in (3, 7) else 35, 20, 25, 10))[0]
            reserve(reason)

    stops = []
    cursor = 0
    for reason, block in groupby(slots):
        end = cursor + sum(1 for _ in block)
        if reason > 0:
            stops.append(Stop(reason, start + cursor * MINUTE, start + end * MINUTE))
        cursor = end

    output = []
    for run in runs:
        a, b = (run.run_start - start) // MINUTE, (run.run_end - start) // MINUTE
        operating = slots[a:b].count(0)
        speed = min(1, max(0, rng.gauss(run.expected_speed - .07 * wear, .025)))
        total = int(operating * 60 * speed / run.ideal_cycle_time_seconds)
        risk = REJECT_RISK[machine - 1] * (1, 1.10, 1.25)[shift - 1] * (1 + .5 * wear)
        weights = DEFECT_WEIGHTS[line]
        if run.product_id == 6:
            risk *= 1.7
            weights = (40, 35, 10, 5, 10, 0, 0)
        if machine == 11 and day.month == 8 and day.day <= 7:
            risk *= 3
        rejects = rng.binomialvariate(total, risk)
        defects = Counter(rng.choices(range(1, 8), weights, k=rejects))
        output.append(Production(run, operating, total, rejects, dict(defects)))
    return output, stops


def simulate(seed: int = 42):
    """Return production and shift-keyed stops in memory, without opening SQLite."""
    rng = Random(seed + 1)
    production, downtime = [], {}
    serviced = set()
    failed = False
    for key, group in groupby(generate_schedule(seed),
                              lambda r: (r.production_date, r.machine_id, r.shift_id)):
        day, machine, shift = key
        # Stagger quarterly service across the first twelve days of each quarter.
        service_key = (machine, (day.month - 1) // 3)
        due = service_key not in serviced and (day.day >= machine or machine == 3
                                               or (day.month - 1) % 3 != 0)
        breakdown = machine == 7 and day.month == 7 and day.day >= 15 and not failed
        rows, stops = simulate_shift(list(group), rng, due, breakdown)
        if due and not breakdown:
            serviced.add(service_key)
        failed |= breakdown
        production.extend(rows)
        if stops:
            downtime[key] = stops
    validate_transactions(production, downtime, seed)
    return production, downtime


def validate_transactions(production, downtime, seed=42):
    """Validate a complete simulated year against its deterministic schedule, without SQL."""
    expected = {}
    windows = {}
    for run in generate_schedule(seed):
        key = (run.production_date, run.machine_id, run.shift_id)
        expected[key, run.run_start] = run
        windows.setdefault(key, run.run_start)

    for key, events in downtime.items():
        if key not in windows or not events:
            raise ValueError(f"{key}: unknown or empty downtime group")
        start = windows[key]
        meal = start + 240 * MINUTE
        previous = start
        for event in sorted(events, key=lambda e: e.start):
            if type(event.reason_id) is not int or event.reason_id not in STOP_LENGTHS:
                raise ValueError(f"{key}: invalid downtime reason")
            if event.reason_id == 5 and MACHINES[key[1] - 1][4] == 3:
                raise ValueError(f"{key}: tool change on assembly line")
            if not previous <= event.start < event.end <= start + 480 * MINUTE:
                raise ValueError(f"{key}: overlapping, reversed or out-of-shift stop")
            if (event.start - start) % MINUTE or (event.end - start) % MINUTE:
                raise ValueError(f"{key}: stop must use whole minutes")
            if event.start < meal + 30 * MINUTE and event.end > meal:
                raise ValueError(f"{key}: stop overlaps scheduled break")
            previous = event.end

    for row in production:
        run = row.plan
        key = (run.production_date, run.machine_id, run.shift_id)
        # Matching the full plan checks assignments, boundaries, breaks, cycle and target.
        if expected.pop((key, run.run_start), None) != run:
            raise ValueError(f"{key}: duplicate or unscheduled run at {run.run_start}")
        lost = sum(max(0, (min(run.run_end, e.end) - max(run.run_start, e.start)) // MINUTE)
                   for e in downtime.get(key, ()))
        operating = row.operating_minutes
        total, rejects = row.total_quantity, row.rejected_quantity
        if any(type(n) is not int for n in (operating, total, rejects)):
            raise ValueError(f"{key}: minutes and quantities must be integers")
        if operating != run.planned_production_minutes - lost or operating < 0:
            raise ValueError(f"{key}: operating time does not reconcile with stops")
        if not 0 <= rejects <= total:
            raise ValueError(f"{key}: invalid output or rejection count")
        # These bounds enforce availability, performance, quality and OEE without
        # dividing by zero on a fully stopped run or a run with no output.
        if total * round(run.ideal_cycle_time_seconds * 100) > operating * 6000:
            raise ValueError(f"{key}: output exceeds ideal capacity")
        weights = DEFECT_WEIGHTS[MACHINES[run.machine_id - 1][4]]
        for defect, count in row.defects.items():
            if (type(defect) is not int or not 1 <= defect <= len(weights)
                    or not weights[defect - 1] or type(count) is not int or count <= 0):
                raise ValueError(f"{key}: incompatible defect or invalid subtotal")
        if sum(row.defects.values()) != rejects:
            raise ValueError(f"{key}: defect subtotals do not match rejects")
    if expected:
        raise ValueError(f"Missing {len(expected)} scheduled runs")


def seed_master_data(db: sqlite3.Connection) -> None:
    """Insert parents before children. The schema supplies active flags and units."""
    db.executemany(
        "INSERT INTO production_lines (line_id, line_name, description) VALUES (?, ?, ?)",
        LINES,
    )
    db.executemany(
        """INSERT INTO machines
           (machine_id, machine_code, machine_name, machine_type, line_id, installation_date)
           VALUES (?, ?, ?, ?, ?, ?)""",
        MACHINES,
    )
    db.executemany(
        """INSERT INTO products (product_id, product_code, product_name, category)
           VALUES (?, ?, ?, ?)""",
        PRODUCTS,
    )
    db.executemany(
        "INSERT INTO shifts (shift_id, shift_name, start_time, end_time) VALUES (?, ?, ?, ?)",
        SHIFTS,
    )
    db.executemany(
        "INSERT INTO downtime_reasons (reason_id, reason_name, category) VALUES (?, ?, ?)",
        DOWNTIME_REASONS,
    )
    db.executemany(
        "INSERT INTO defect_types (defect_type_id, defect_name, category) VALUES (?, ?, ?)",
        DEFECT_TYPES,
    )


def validate(db: sqlite3.Connection, counts=(0, 0, 0)) -> None:
    """Check the approved counts and relationships before committing."""
    expected = {
        "production_lines": 3, "machines": 12, "products": 10, "shifts": 3,
        "downtime_reasons": 8, "defect_types": 7,
        "production_records": counts[0], "downtime_records": counts[1], "defect_records": counts[2],
    }
    for table, count in expected.items():
        # Table names come only from the fixed list above.
        actual = db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        if actual != count:
            raise ValueError(f"{table}: expected {count} rows, found {actual}")
    if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ValueError("Invalid foreign key relationship")
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite integrity check failed")


def save_transactions(seed=42, destination=DATABASE):
    """Load a master-only database once. Treat synthetic factory times as UTC."""
    rows, stops = simulate(seed)
    runs, defects, events = [], [], []
    for pid, row in enumerate(rows, 1):
        r = row.plan
        runs.append((pid, str(r.production_date), r.machine_id, r.product_id, r.shift_id,
                     str(r.run_start), str(r.run_end), r.planned_quantity, row.total_quantity,
                     row.rejected_quantity, r.ideal_cycle_time_seconds,
                     r.planned_production_minutes, str(r.run_end)))
        defects.extend((pid, kind, qty) for kind, qty in sorted(row.defects.items()))
    for (day, machine, shift), group in stops.items():
        for event in group:
            events.append((str(day), machine, shift, event.reason_id, str(event.start),
                           str(event.end), str(event.end)))
    counts = len(runs), len(events), len(defects)
    with closing(sqlite3.connect(destination.resolve().as_uri() + "?mode=rw", uri=True)) as db:
        db.execute("PRAGMA foreign_keys = ON")
        with db:
            db.execute("BEGIN IMMEDIATE")
            validate(db)
            db.executemany("""INSERT INTO production_records
                (production_id, production_date, machine_id, product_id, shift_id, run_start,
                 run_end, planned_quantity, total_quantity, rejected_quantity,
                 ideal_cycle_time_seconds, planned_production_minutes, created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""", runs)
            db.executemany("""INSERT INTO downtime_records
                (production_date, machine_id, shift_id, reason_id, start_time, end_time, created_at)
                VALUES (?,?,?,?,?,?,?)""", events)
            db.executemany("""INSERT INTO defect_records
                (production_id, defect_type_id, defect_quantity) VALUES (?,?,?)""", defects)
            validate(db, counts)
            if db.execute("""SELECT production_id FROM production_records LEFT JOIN defect_records
                    USING (production_id) GROUP BY production_id
                    HAVING rejected_quantity != coalesce(sum(defect_quantity), 0) LIMIT 1""").fetchone():
                raise ValueError("Defect totals disagree with rejects")
    return counts


def create_database(destination: Path = DATABASE, *, populate=False) -> None:
    """Build privately, then expose the validated file without replacing an existing one."""
    if destination.exists():
        raise FileExistsError(f"Existing database left unchanged: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as folder:
        draft = Path(folder) / "draft.db"
        with closing(sqlite3.connect(draft)) as db:
            db.execute("PRAGMA foreign_keys = ON")
            # schema.sql manages its own transaction. Seed in a separate one.
            db.executescript(SCHEMA.read_text(encoding="utf-8"))
            with db:
                db.execute("BEGIN")
                seed_master_data(db)
                validate(db)
        if populate:
            save_transactions(seed=42, destination=draft)
        # Windows rename refuses an existing destination. On POSIX, use a
        # hard link instead because rename there can overwrite a file.
        if os.name == "nt":
            draft.rename(destination)
        else:
            destination.hardlink_to(draft)


if __name__ == "__main__":
    try:
        create_database()
    except (OSError, sqlite3.Error, ValueError) as error:
        raise SystemExit(str(error)) from error
    print(f"Created {DATABASE} with 43 master rows and zero transactional rows.")
