-- Manufacturing SQL Analyst | SQLite 3.37+ | Initial schema for an empty database
-- Run the script outside an existing transaction. On failure, roll back or
-- discard the connection. This script creates structure only, with no rows.
--
-- PRAGMA enables relationship checks for THIS connection. Future Python
-- connections must also enable foreign keys before starting a transaction.
PRAGMA foreign_keys = ON;

-- Group the definitions so they can be committed together.
BEGIN TRANSACTION;

-- Reading the definitions:
-- CREATE TABLE defines a set of rows. STRICT enforces the declared storage types.
-- INTEGER is a whole number, REAL a floating-point number, TEXT a string.
-- INTEGER PRIMARY KEY uniquely identifies a row. SQLite assigns an ID if omitted.
-- NOT NULL requires a value. An optional column may contain NULL (unknown).
-- UNIQUE prevents duplicate values. DEFAULT supplies an omitted value.
-- CHECK rejects a false condition. Use NOT NULL separately to rule out NULL.
-- REFERENCES requires a matching parent ID. ON DELETE RESTRICT prevents
-- removing a parent still used by a child. Retire equipment with is_active.

-- 1. One row per line. The name is unique within our single factory.
-- SQLite flags use 1 for active and 0 for retired. New lines start active.
CREATE TABLE production_lines (
    line_id INTEGER PRIMARY KEY,
    line_name TEXT NOT NULL UNIQUE,
    description TEXT,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))
) STRICT;

-- 2. Many machines may belong to one line. Assume fixed line assignments.
-- The business code can change independently of the internal machine ID.
-- Date checks compare normalized calendar values with the original text.
-- IS rejects malformed non-null dates even if date() returns NULL.
CREATE TABLE machines (
    machine_id INTEGER PRIMARY KEY,
    machine_code TEXT NOT NULL UNIQUE,
    machine_name TEXT NOT NULL,
    machine_type TEXT NOT NULL,
    line_id INTEGER NOT NULL REFERENCES production_lines(line_id) ON DELETE RESTRICT,
    installation_date TEXT CHECK (date(installation_date, '+0 days') IS installation_date),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))
) STRICT;

-- 3. One catalog entry per product code. Use pieces unless specified.
CREATE TABLE products (
    product_id INTEGER PRIMARY KEY,
    product_code TEXT NOT NULL UNIQUE,
    product_name TEXT NOT NULL,
    category TEXT NOT NULL,
    unit_of_measure TEXT NOT NULL DEFAULT 'pcs',
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))
) STRICT;

-- 4. A recurring shift uses local HH:MM:SS times on a 00-23 hour clock.
-- A smaller end time means the following day. Equal times are ambiguous.
CREATE TABLE shifts (
    shift_id INTEGER PRIMARY KEY,
    shift_name TEXT NOT NULL UNIQUE,
    start_time TEXT NOT NULL CHECK (time(start_time, '+0 seconds') IS start_time AND start_time < '24'),
    end_time TEXT NOT NULL CHECK (time(end_time, '+0 seconds') IS end_time AND end_time < '24'),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    CHECK (start_time <> end_time)
) STRICT;

-- 5. Each reason has one of two reporting categories.
CREATE TABLE downtime_reasons (
    reason_id INTEGER PRIMARY KEY,
    reason_name TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL CHECK (category IN ('Planned', 'Unplanned')),
    description TEXT
) STRICT;

-- 6. Unique defect names prevent duplicate labels. Several may share a category.
CREATE TABLE defect_types (
    defect_type_id INTEGER PRIMARY KEY,
    defect_name TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL,
    description TEXT
) STRICT;

-- 7. One run of one product on one machine within one shift. Each parent
-- can appear in many runs. Production date is the shift's starting date.
-- Use factory local YYYY-MM-DD HH:MM:SS for events and UTC for audit times.
-- Fixed-width timestamps sort chronologically. Hour 24 is excluded.
CREATE TABLE production_records (
    production_id INTEGER PRIMARY KEY,
    production_date TEXT NOT NULL CHECK (date(production_date, '+0 days') IS production_date),
    machine_id INTEGER NOT NULL REFERENCES machines(machine_id) ON DELETE RESTRICT,
    product_id INTEGER NOT NULL REFERENCES products(product_id) ON DELETE RESTRICT,
    shift_id INTEGER NOT NULL REFERENCES shifts(shift_id) ON DELETE RESTRICT,
    run_start TEXT NOT NULL CHECK (datetime(run_start, '+0 days') IS run_start AND substr(run_start, 12, 2) < '24'),
    run_end TEXT NOT NULL CHECK (datetime(run_end, '+0 days') IS run_end AND substr(run_end, 12, 2) < '24'),
    -- Allow zero output and overproduction. Rejects are a subset of output.
    planned_quantity INTEGER NOT NULL CHECK (planned_quantity >= 0),
    total_quantity INTEGER NOT NULL CHECK (total_quantity >= 0),
    rejected_quantity INTEGER NOT NULL CHECK (rejected_quantity BETWEEN 0 AND total_quantity),
    -- Keep the historical ideal speed and planned time for OEE calculations.
    ideal_cycle_time_seconds REAL NOT NULL CHECK (ideal_cycle_time_seconds > 0),
    planned_production_minutes REAL NOT NULL CHECK (planned_production_minutes > 0),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (run_end > run_start),
    -- unixepoch converts timestamps to seconds. Divide by 60.0 for fractional minutes.
    CHECK (planned_production_minutes <= (unixepoch(run_end) - unixepoch(run_start)) / 60.0)
) STRICT;

-- 8. Each stop has a machine, shift and reason. A stop may occur without
-- a production run. Derive its duration from the two ordered timestamps.
CREATE TABLE downtime_records (
    downtime_id INTEGER PRIMARY KEY,
    production_date TEXT NOT NULL CHECK (date(production_date, '+0 days') IS production_date),
    machine_id INTEGER NOT NULL REFERENCES machines(machine_id) ON DELETE RESTRICT,
    shift_id INTEGER NOT NULL REFERENCES shifts(shift_id) ON DELETE RESTRICT,
    reason_id INTEGER NOT NULL REFERENCES downtime_reasons(reason_id) ON DELETE RESTRICT,
    start_time TEXT NOT NULL CHECK (datetime(start_time, '+0 days') IS start_time AND substr(start_time, 12, 2) < '24'),
    end_time TEXT NOT NULL CHECK (datetime(end_time, '+0 days') IS end_time AND substr(end_time, 12, 2) < '24'),
    remarks TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (end_time > start_time)
) STRICT;

-- 9. One positive subtotal per run and primary defect type. The pair must
-- be unique, but either ID may recur in other pairs. At import time verify
-- that all subtotals for a run sum to its rejected_quantity.
CREATE TABLE defect_records (
    defect_id INTEGER PRIMARY KEY,
    production_id INTEGER NOT NULL REFERENCES production_records(production_id) ON DELETE RESTRICT,
    defect_type_id INTEGER NOT NULL REFERENCES defect_types(defect_type_id) ON DELETE RESTRICT,
    defect_quantity INTEGER NOT NULL CHECK (defect_quantity > 0),
    remarks TEXT,
    UNIQUE (production_id, defect_type_id)
) STRICT;

-- CREATE INDEX builds a lookup structure. A two-column index helps searches
-- on the first column alone or both together. UNIQUE already indexes its keys.
-- Find machines by line.
CREATE INDEX idx_machines_line ON machines(line_id);
-- Find all runs by date, or narrow date ranges by machine, product or shift.
CREATE INDEX idx_runs_date ON production_records(production_date);
CREATE INDEX idx_runs_machine_date ON production_records(machine_id, production_date);
CREATE INDEX idx_runs_product_date ON production_records(product_id, production_date);
CREATE INDEX idx_runs_shift_date ON production_records(shift_id, production_date);
-- Find stops by machine and time, or by cause.
CREATE INDEX idx_stops_machine_start ON downtime_records(machine_id, start_time);
CREATE INDEX idx_stops_reason ON downtime_records(reason_id);
-- Find all runs affected by a particular defect type.
CREATE INDEX idx_defects_type ON defect_records(defect_type_id);

-- CHECK sees one row. Triggers can also inspect the shift and other events.
-- BEFORE INSERT checks new rows. BEFORE UPDATE checks edits, excluding the
-- original row (OLD). NEW holds proposed values. RAISE aborts the statement.
-- datetime combines the shift date and clock time, adding a day at midnight
-- for overnight shifts. NOT EXISTS means no matching shift contains the event.
-- EXISTS checks for a conflicting interval of the same kind on this machine.
-- Strict inequalities allow back-to-back events. A stop may overlap a run.

CREATE TRIGGER validate_run_insert
BEFORE INSERT ON production_records
BEGIN
    SELECT RAISE(ABORT, 'run must fit within its dated shift')
    WHERE NOT EXISTS (
        SELECT 1 FROM shifts AS s
        WHERE s.shift_id = NEW.shift_id
          AND NEW.run_start >= datetime(NEW.production_date || ' ' || s.start_time)
          AND NEW.run_end <= datetime(NEW.production_date || ' ' || s.end_time,
              CASE WHEN s.end_time < s.start_time THEN '+1 day' ELSE '+0 days' END)
    );

    SELECT RAISE(ABORT, 'overlapping run on this machine')
    WHERE EXISTS (
        SELECT 1 FROM production_records AS other
        WHERE other.machine_id = NEW.machine_id
          AND other.run_start < NEW.run_end
          AND other.run_end > NEW.run_start
    );
END;

CREATE TRIGGER validate_run_update
BEFORE UPDATE ON production_records
BEGIN
    SELECT RAISE(ABORT, 'run must fit within its dated shift')
    WHERE NOT EXISTS (
        SELECT 1 FROM shifts AS s
        WHERE s.shift_id = NEW.shift_id
          AND NEW.run_start >= datetime(NEW.production_date || ' ' || s.start_time)
          AND NEW.run_end <= datetime(NEW.production_date || ' ' || s.end_time,
              CASE WHEN s.end_time < s.start_time THEN '+1 day' ELSE '+0 days' END)
    );

    SELECT RAISE(ABORT, 'overlapping run on this machine')
    WHERE EXISTS (
        SELECT 1 FROM production_records AS other
        WHERE other.machine_id = NEW.machine_id
          AND other.production_id <> OLD.production_id
          AND other.run_start < NEW.run_end
          AND other.run_end > NEW.run_start
    );
END;

CREATE TRIGGER validate_stop_insert
BEFORE INSERT ON downtime_records
BEGIN
    SELECT RAISE(ABORT, 'stop must fit within its dated shift')
    WHERE NOT EXISTS (
        SELECT 1 FROM shifts AS s
        WHERE s.shift_id = NEW.shift_id
          AND NEW.start_time >= datetime(NEW.production_date || ' ' || s.start_time)
          AND NEW.end_time <= datetime(NEW.production_date || ' ' || s.end_time,
              CASE WHEN s.end_time < s.start_time THEN '+1 day' ELSE '+0 days' END)
    );

    SELECT RAISE(ABORT, 'overlapping stop on this machine')
    WHERE EXISTS (
        SELECT 1 FROM downtime_records AS other
        WHERE other.machine_id = NEW.machine_id
          AND other.start_time < NEW.end_time
          AND other.end_time > NEW.start_time
    );
END;

CREATE TRIGGER validate_stop_update
BEFORE UPDATE ON downtime_records
BEGIN
    SELECT RAISE(ABORT, 'stop must fit within its dated shift')
    WHERE NOT EXISTS (
        SELECT 1 FROM shifts AS s
        WHERE s.shift_id = NEW.shift_id
          AND NEW.start_time >= datetime(NEW.production_date || ' ' || s.start_time)
          AND NEW.end_time <= datetime(NEW.production_date || ' ' || s.end_time,
              CASE WHEN s.end_time < s.start_time THEN '+1 day' ELSE '+0 days' END)
    );

    SELECT RAISE(ABORT, 'overlapping stop on this machine')
    WHERE EXISTS (
        SELECT 1 FROM downtime_records AS other
        WHERE other.machine_id = NEW.machine_id
          AND other.downtime_id <> OLD.downtime_id
          AND other.start_time < NEW.end_time
          AND other.end_time > NEW.start_time
    );
END;

-- Protect historical reporting when a schedule changes. Create a new shift
-- definition for changed hours once the old schedule has recorded activity.
CREATE TRIGGER preserve_used_shift_hours
BEFORE UPDATE OF start_time, end_time ON shifts
WHEN (NEW.start_time <> OLD.start_time OR NEW.end_time <> OLD.end_time)
 AND (EXISTS (SELECT 1 FROM production_records WHERE shift_id = OLD.shift_id)
   OR EXISTS (SELECT 1 FROM downtime_records WHERE shift_id = OLD.shift_id))
BEGIN
    SELECT RAISE(ABORT, 'cannot change hours of a shift with recorded activity');
END;

-- Finish the transaction and save the schema as a unit.
COMMIT;
