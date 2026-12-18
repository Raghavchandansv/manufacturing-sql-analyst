import unittest
import csv
import io
from frontend.dashboard import csv_export
from unittest.mock import patch
from services.llm_service import SQLResponse, LLMError
import json
from datetime import date
from pathlib import Path

from streamlit.testing.v1 import AppTest
from services.query_executor import execute_query


class DashboardTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / "frontend/dashboard.py"
        self.app = AppTest.from_file(str(path), default_timeout=15).run()

    @patch("services.llm_service.generate_sql")
    def test_analyst(self, generate):
        app = self.app
        app.radio[0].set_value("AI Analyst").run()
        app.selectbox(key="line").select("Line B").run()
        generate.assert_not_called()

        def submit():
            app.text_input[0].set_value("How many machines?")
            next(b for b in app.button if b.label == "Ask Gemini").click().run()
            self.assertFalse(app.exception)

        generate.return_value = SQLResponse(sql="SELECT count(*) FROM machines WHERE line_id=2",
                                            explanation="Count machines", requires_clarification=False)
        submit()
        self.assertEqual(app.dataframe[0].value.iloc[0, 0], 4)
        self.assertEqual(len(app.get("download_button")), 1)
        self.assertIn("Line B", generate.call_args.args[0])
        self.assertEqual(generate.call_args.kwargs["provider"], "gemini")
        app.selectbox(key="line").select("Line C").run()
        self.assertFalse(app.dataframe)
        generate.assert_called_once()
        generate.return_value = SQLResponse(sql="DELETE FROM machines", explanation="Invalid",
                                            requires_clarification=False)
        submit()
        self.assertIn("blocked", app.error[0].value)
        generate.side_effect = LLMError("Gemini quota reached")
        submit()
        self.assertIn("quota", app.error[0].value)
        self.assertEqual(len(app.session_state.history), 1)
        app.button(key="snapshot_0").click().run()
        self.assertIn("earlier filters", app.warning[0].value)
        self.assertEqual(app.dataframe[0].value.iloc[0, 0], 4)
        next(b for b in app.button if b.label == "Clear history").click().run()
        self.assertFalse(app.dataframe or app.get("download_button"))
        self.assertNotIn("history", app.session_state)
        self.assertEqual(generate.call_count, 3)

    def test_export(self):
        data = csv_export(["=1", "name", "amount"], [[" +1", 'A, "B"\nC', -12]])
        self.assertEqual(list(csv.reader(io.StringIO(data.decode("utf-8-sig")))),
                         [["'=1", "name", "amount"], ["' +1", 'A, "B"\nC', "-12"]])

    @patch("services.llm_service.generate_sql")
    def test_preview_limit_and_recovery(self, generate):
        app = self.app
        app.radio[0].set_value("AI Analyst").run()
        generate.side_effect = [LLMError("Gemini request timed out."),
                                SQLResponse(sql="SELECT production_id FROM production_records",
                                            explanation="Runs", requires_clarification=False)]
        for attempt in range(2):
            app.text_input[0].set_value("List production IDs")
            next(b for b in app.button if b.label == "Ask Gemini").click().run()
            self.assertFalse(app.exception)
            if not attempt:
                self.assertIn("timed out", app.error[0].value)
                self.assertFalse(app.get("download_button"))
        self.assertEqual(len(app.dataframe[0].value), 500)
        self.assertIn("CSV", app.warning[0].value)
        self.assertEqual(len(app.session_state.history), 1)

    def test_navigation(self):
        app = self.app
        app.selectbox(key="line").select("Line B").run()
        self.assertEqual(app.selectbox(key="machine").options, ["All", "M005", "M006", "M007", "M008"])
        app.selectbox(key="machine").select("M007").run()
        app.selectbox(key="shift").select("Evening").run()
        app.date_input[0].set_value((date(2025, 7, 1), date(2025, 7, 31))).run()
        for page, table, fields in [
            ("Production", "production_records", "sum(planned_quantity),sum(total_quantity)"),
            ("Quality", "production_records", "sum(total_quantity)-sum(rejected_quantity),sum(rejected_quantity)"),
            ("Downtime", "downtime_records", "count(*),sum(unixepoch(end_time)-unixepoch(start_time))/60"),
            ("AI Analyst", "production_records", "1, count(*)"),
        ]:
            app.radio[0].set_value(page).run()
            expected = execute_query(f"""SELECT {fields} FROM {table}
                WHERE machine_id=7 AND shift_id=2 AND production_date LIKE '2025-07-%'""")["rows"][0]
            self.assertEqual([m.value for m in app.metric][:2], [f"{x:,}" for x in expected])
        app.selectbox(key="line").select("Line C").run()
        self.assertEqual(app.selectbox(key="machine").value, "All")
        next(b for b in app.button if b.label == "Reset filters").click().run()
        self.assertEqual([m.value for m in app.metric], ["12", "14,101"])

    def test_overview(self):
        app = self.app
        conditions = ["1"]
        for key, value, condition in [
            (None, None, "1"),
            ("line", "Line B", "machine_id BETWEEN 5 AND 8"),
            ("machine", "M007", "machine_id=7"),
            ("shift", "Evening", "shift_id=2"),
            ("dates", (date(2025,7,1), date(2025,7,31)), "production_date LIKE '2025-07-%'"),
        ]:
            if key == "dates":
                app.date_input[0].set_value(value).run()
            elif key:
                app.selectbox(key=key).select(value).run()
            conditions.append(condition)
            where = " WHERE " + " AND ".join(conditions)
            source = " FROM production_records" + where
            units, good, bad, oee = execute_query(
                """SELECT sum(total_quantity),sum(total_quantity)-sum(rejected_quantity),
                sum(rejected_quantity),sum(ideal_cycle_time_seconds*(total_quantity-rejected_quantity))
                /sum(planned_production_minutes)/60""" + source)["rows"][0]
            self.assertEqual([m.value for m in app.metric],
                             [f"{units:,}", f"{oee:.2%}", f"{good/units:.2%}", f"{bad/units:.2%}"])
            trend, bars, donut, pareto = [json.loads(c.proto.spec)["data"] for c in app.get("plotly_chart")]
            self.assertEqual(sum(trend[0]["y"]), units)
            self.assertEqual(sum(pareto[0]["y"]), bad)
            self.assertEqual(pareto[1]["y"][-1], 100)
            minutes = execute_query("SELECT sum(unixepoch(end_time)-unixepoch(start_time))/60 FROM downtime_records" + where)["rows"][0][0]
            self.assertEqual(sum(donut[0]["values"]), minutes)
            expected = execute_query("SELECT machine_id,sum(ideal_cycle_time_seconds*(total_quantity-rejected_quantity))/sum(planned_production_minutes)/60" + source + " GROUP BY machine_id")["rows"]
            self.assertEqual(dict(zip(bars[0]["x"], map(lambda v: round(v, 5), bars[0]["y"]))),
                             {f"M{i:03}": round(v*100, 5) for i, v in expected})
        day = date(2025, 7, 15)
        app.date_input[0].set_value((day, day)).run()
        self.assertEqual([m.value for m in app.metric], ["0", "0.00%", "—", "—"])
        self.assertFalse(app.exception)

    def test_analytics(self):
        app = self.app
        conditions = ["1"]
        for key, value, condition in [
            (None, None, "1"),
            ("line", "Line B", "machine_id BETWEEN 5 AND 8"),
            ("machine", "M007", "machine_id=7"),
            ("shift", "Evening", "shift_id=2"),
            ("dates", (date(2025,7,1), date(2025,7,31)), "production_date LIKE '2025-07-%'"),
        ]:
            if key == "dates":
                app.date_input[0].set_value(value).run()
            elif key:
                app.selectbox(key=key).select(value).run()
            conditions.append(condition)
            where = " WHERE " + " AND ".join(conditions)
            target, total, bad = execute_query("SELECT sum(planned_quantity),sum(total_quantity),"
                "sum(rejected_quantity) FROM production_records" + where)["rows"][0]
            stops, minutes = execute_query("SELECT count(*), sum(unixepoch(end_time)-unixepoch(start_time))/60"
                " FROM downtime_records" + where)["rows"][0]
            for page, a, b, ratio in [
                ("Production", target, total, f"{total/target:.2%}"),
                ("Quality", total-bad, bad, f"{bad/total:.2%}"),
                ("Downtime", stops, minutes, f"{minutes/stops:.2f}"),
            ]:
                app.radio[0].set_value(page).run()
                self.assertFalse(app.exception or app.error)
                self.assertEqual([m.value for m in app.metric], [f"{a:,}", f"{b:,}", ratio])
                trend, machines, details = [json.loads(c.proto.spec)["data"] for c in app.get("plotly_chart")]
                self.assertEqual(sum(details[0]["x"]), b)
                if page == "Production":
                    self.assertEqual([sum(t["y"]) for t in trend], [total, target])
                elif page == "Downtime":
                    self.assertEqual(sum(sum(t["y"]) for t in trend), minutes)
                    self.assertEqual(sum(machines[0]["x"]), minutes)
                else:
                    period = "production_date" if key == "dates" else "substr(production_date,1,7)"
                    expected = execute_query(f"SELECT {period},100.0*sum(rejected_quantity)/sum(total_quantity)"
                        " FROM production_records" + where + " GROUP BY 1 ORDER BY 1")["rows"]
                    self.assertEqual(trend[0]["y"], [v for _, v in expected])
        app.radio[0].set_value("Quality").run()
        day = date(2025, 7, 15)
        app.date_input[0].set_value((day, day)).run()
        self.assertEqual([m.value for m in app.metric], ["0", "0", "—"])
        sunday = date(2025, 7, 13)
        app.date_input[0].set_value((sunday, sunday)).run()
        for page in ("Quality", "Production", "Downtime"):
            app.radio[0].set_value(page).run()
            self.assertIn("No records", app.info[0].value)

    def test_dates(self):
        sunday = date(2025, 1, 5)
        self.app.date_input[0].set_value((sunday,)).run()
        self.assertIn("end date", self.app.info[0].value)
        self.app.date_input[0].set_value((sunday, sunday)).run()
        self.assertIn("No records", self.app.info[0].value)
