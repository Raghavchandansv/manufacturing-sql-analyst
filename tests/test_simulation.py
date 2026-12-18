import unittest
from datetime import timedelta
from database import seed


class SimulationTests(unittest.TestCase):
    def test_year(self):
        rows, stops = seed.simulate()
        self.assertEqual((rows, stops), seed.simulate(42))
        self.assertTrue(any(r.total_quantity == 0 for r in rows))
        self.assertEqual({s.reason_id for events in stops.values() for s in events}, set(range(1, 9)))
        for events in stops.values():
            self.assertTrue(all(a.end <= b.start for a, b in zip(events, events[1:])))
            self.assertTrue(all(e.start < e.end for e in events))
        for row in rows:
            r = row.plan
            events = stops.get((r.production_date, r.machine_id, r.shift_id), [])
            lost = 0
            for e in events:
                if r.break_start:
                    self.assertTrue(e.end <= r.break_start or e.start >= r.break_start + timedelta(minutes=30))
                overlap = min(e.end, r.run_end) - max(e.start, r.run_start)
                lost += max(0, overlap // seed.MINUTE)
            self.assertEqual(row.operating_minutes, r.planned_production_minutes - lost)
            self.assertLessEqual(row.total_quantity * r.ideal_cycle_time_seconds, row.operating_minutes * 60 + 1e-8)
            self.assertTrue(0 <= row.rejected_quantity <= row.total_quantity)
            self.assertEqual(sum(row.defects.values()), row.rejected_quantity)
            weights = seed.DEFECT_WEIGHTS[seed.MACHINES[r.machine_id - 1][4]]
            self.assertTrue(all(q > 0 and weights[k-1] for k, q in row.defects.items()))
