-- Beginner | How many machines are active?
SELECT COUNT(*) AS active_machines FROM machines WHERE is_active = 1;

-- Beginner | List the shift names and hours in shift ID order.
SELECT shift_name, start_time, end_time FROM shifts ORDER BY shift_id;

-- Beginner | How many units were produced, rejected and good?
SELECT SUM(total_quantity) AS units, SUM(rejected_quantity) AS rejects,
       SUM(total_quantity - rejected_quantity) AS good_units
FROM production_records;

-- Beginner | Which shifts produced zero units on a scheduled machine? Order by date, machine and shift ID.
SELECT production_date, machine_id, shift_id FROM production_records
GROUP BY production_date, machine_id, shift_id HAVING SUM(total_quantity) = 0
ORDER BY 1, 2, 3;

-- Intermediate | What was the rejection percentage by shift, highest first?
SELECT shift_name, ROUND(100.0 * SUM(rejected_quantity) / NULLIF(SUM(total_quantity),0),2) AS reject_pct
FROM production_records JOIN shifts USING (shift_id)
GROUP BY shift_id ORDER BY reject_pct DESC, shift_id;

-- Intermediate | Which three machines lost the most minutes to unplanned stops?
SELECT machine_code, SUM(unixepoch(end_time)-unixepoch(start_time))/60 AS minutes
FROM downtime_records JOIN machines USING (machine_id) JOIN downtime_reasons USING (reason_id)
WHERE category = 'Unplanned' GROUP BY machine_id ORDER BY minutes DESC, machine_code LIMIT 3;

-- Intermediate | On each power failure date, how many distinct machines were affected?
SELECT production_date, COUNT(DISTINCT machine_id) AS affected
FROM downtime_records JOIN downtime_reasons USING (reason_id)
WHERE reason_name = 'Power Failure' GROUP BY production_date ORDER BY production_date;

-- Intermediate | What was total output by production line, highest first?
SELECT line_name, SUM(total_quantity) AS units FROM production_records
JOIN machines USING (machine_id) JOIN production_lines USING (line_id)
GROUP BY line_id ORDER BY units DESC, line_name;

-- Advanced | Which three products had the highest dimensional defect percentage of all units produced?
WITH dimensional AS (
  SELECT production_id, SUM(defect_quantity) AS qty FROM defect_records
  JOIN defect_types USING (defect_type_id) WHERE category = 'Dimensional' GROUP BY production_id
)
SELECT product_code, ROUND(100.0 * SUM(COALESCE(qty,0))/NULLIF(SUM(total_quantity),0),2) AS defect_pct
FROM production_records JOIN products USING (product_id) LEFT JOIN dimensional USING (production_id)
GROUP BY product_id ORDER BY defect_pct DESC, product_code LIMIT 3;

-- Advanced | Show monthly output and month-over-month percentage change chronologically.
WITH monthly AS (
  SELECT substr(production_date,1,7) AS month, SUM(total_quantity) AS units
  FROM production_records GROUP BY month
), comparison AS (SELECT *, LAG(units) OVER (ORDER BY month) AS prior FROM monthly)
SELECT month, units, ROUND(100.0*(units-prior)/NULLIF(prior,0),2) AS change_pct FROM comparison ORDER BY month;

-- Advanced | Rank machines by OEE percentage using good units times ideal cycle seconds divided by planned seconds.
SELECT machine_code, ROUND(100.0*SUM((total_quantity-rejected_quantity)*ideal_cycle_time_seconds)
  / NULLIF(60*SUM(planned_production_minutes),0),2) AS oee_pct
FROM production_records JOIN machines USING (machine_id)
GROUP BY machine_id ORDER BY oee_pct DESC, machine_code;

-- Advanced | Show M003 quarterly downtime and performance percentages in quarter order. Use all overlapping stops and divide ideal output seconds by operating seconds for performance.
WITH runs AS (
  SELECT (CAST(substr(production_date,6,2) AS INTEGER)-1)/3+1 AS quarter,
    planned_production_minutes*60 AS planned, total_quantity*ideal_cycle_time_seconds AS ideal,
    COALESCE((SELECT SUM(unixepoch(MIN(d.end_time,p.run_end))-unixepoch(MAX(d.start_time,p.run_start)))
      FROM downtime_records d WHERE d.machine_id=p.machine_id AND d.production_date=p.production_date
      AND d.start_time<p.run_end AND d.end_time>p.run_start),0) AS lost
  FROM production_records p JOIN machines USING (machine_id) WHERE machine_code='M003'
)
SELECT quarter, ROUND(100.0*SUM(lost)/SUM(planned),2) AS downtime_pct,
  ROUND(100.0*SUM(ideal)/NULLIF(SUM(planned-lost),0),2) AS performance_pct
FROM runs GROUP BY quarter ORDER BY quarter;
