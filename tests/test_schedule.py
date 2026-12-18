import unittest
from collections import defaultdict
from datetime import datetime, time, timedelta

from database import seed


class ScheduleTests(unittest.TestCase):
    def test_calendar_and_repeatability(self):
        days = list(seed.working_days())
        self.assertEqual(len(set(days)), 311)
        self.assertTrue(all(d.year == 2025 and d.weekday() < 6 and d not in seed.HOLIDAYS for d in days))
        runs = seed.generate_schedule()
        self.assertEqual(runs, seed.generate_schedule(42))
        self.assertNotEqual(runs, seed.generate_schedule(43))
        self.assertEqual({r.production_date for r in runs}, set(days))

    def test_run_constraints(self):
        groups = defaultdict(list)
        for r in seed.generate_schedule():
            groups[r.production_date, r.machine_id, r.shift_id].append(r)
            line = seed.MACHINES[r.machine_id - 1][4]
            self.assertIn(r.product_id, seed.PRODUCTS_BY_LINE[line])
            self.assertTrue(0 < r.expected_speed <= 1)
            self.assertGreater(r.planned_quantity, 0)
            seconds = r.planned_production_minutes * 54
            self.assertLessEqual(r.planned_quantity * r.ideal_cycle_time_seconds, seconds + 1e-8)
            self.assertGreater((r.planned_quantity + 1) * r.ideal_cycle_time_seconds, seconds)
        for (day, machine, shift), runs in groups.items():
            start = datetime.combine(day, time((6, 14, 22)[shift - 1]))
            cursor = start
            self.assertTrue(1 <= len(runs) <= 3)
            self.assertEqual(len({r.product_id for r in runs}), len(runs))
            self.assertEqual(sum(r.planned_production_minutes for r in runs), 450)
            self.assertEqual(sum(r.break_start is not None for r in runs), 1)
            for r in runs:
                self.assertEqual(r.run_start, cursor)
                self.assertGreater(r.run_end, cursor)
                if r.break_start:
                    self.assertGreaterEqual(r.break_start, cursor)
                    self.assertLessEqual(r.break_start + timedelta(minutes=30), r.run_end)
                cursor = r.run_end
            self.assertEqual(cursor, start + timedelta(hours=8))
