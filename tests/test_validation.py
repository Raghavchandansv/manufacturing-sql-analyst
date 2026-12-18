import unittest
from dataclasses import replace

from database import seed


class ValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.stops = seed.simulate(17)

    def test_bad_production(self):
        r = self.rows[0]
        for bad, message in [
            (replace(r, plan=replace(r.plan, product_id=999)), "unscheduled"),
            (replace(r, operating_minutes=-1), "operating time"),
            (replace(r, total_quantity=10**9), "capacity"),
            (replace(r, rejected_quantity=-1), "rejection"),
            (replace(r, total_quantity=1.5), "integers"),
            (replace(r, defects={99: 1}), "incompatible"),
            (replace(r, defects={3: 0}), "subtotal"),
            (replace(r, defects={3: r.rejected_quantity + 1}), "do not match"),
        ]:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                seed.validate_transactions([bad, *self.rows[1:]], self.stops, 17)

    def test_coverage(self):
        for rows, message in [(self.rows[:-1], "Missing"), ([self.rows[0], *self.rows], "duplicate")]:
            with self.assertRaisesRegex(ValueError, message):
                seed.validate_transactions(rows, self.stops, 17)

    def test_bad_stops(self):
        key = next(iter(self.stops))
        e = self.stops[key][0]
        meal = next(r.plan.break_start for r in self.rows if r.plan.break_start)
        first = self.rows[0].plan
        first_key = (first.production_date, first.machine_id, first.shift_id)
        for group, events, message in [
            (key, [e, e], "overlapping"),
            (key, [replace(e, reason_id=999)], "reason"),
            (key, [replace(e, end=e.start)], "reversed"),
            (first_key, [seed.Stop(1, meal, meal + seed.MINUTE)], "break"),
            (None, [e], "unknown"),
        ]:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                seed.validate_transactions(self.rows, {group: events}, 17)
