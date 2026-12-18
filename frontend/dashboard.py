"""Run from the project root with python -m streamlit run frontend/dashboard.py."""

import csv
import io
import sqlite3
import sys
from time import monotonic
from datetime import date
from pathlib import Path

import streamlit as st
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

# Streamlit adds the script directory to the import path, not the project root.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services.llm_service import generate_sql, LLMError
from services.query_executor import DATABASE, connection, execute_query
from database.seed import create_database
from services.sql_validator import SQLValidationError

PAGES = ("Overview", "AI Analyst", "Production", "Quality", "Downtime")
FILTERS = """
    JOIN machines USING (machine_id) JOIN production_lines USING (line_id)
    JOIN shifts USING (shift_id)
    WHERE production_date BETWEEN :start AND :end
      AND (:line='All' OR line_name=:line)
      AND (:machine='All' OR machine_code=:machine)
      AND (:shift='All' OR shift_name=:shift)
"""
BLUE, TEAL = "#2563EB", "#0D9488"


def plot(title, fig):
    with st.container(border=True):
        st.markdown(f"**{title}**")
        if not fig.data:
            st.caption("No events in this selection.")
            return
        fig.update_layout(template="plotly_white", height=330, margin=dict(t=12, b=10, l=12, r=12),
                          font=dict(color="#425976", size=12), bargap=.32,
                          legend=dict(orientation="h", y=-.28, x=.5, xanchor="center"), separators=".,")
        fig.update_xaxes(automargin=True, showgrid=False)
        fig.update_yaxes(automargin=True, gridcolor="#EBF0F6")
        st.plotly_chart(fig, theme=None, width="stretch", config={"displaylogo": False})


def overview(params):
    # Weight OEE by planned time across runs with different cycle times.
    oee = """100.0*SUM((total_quantity-rejected_quantity)*ideal_cycle_time_seconds)
             / NULLIF(60*SUM(planned_production_minutes),0)"""
    runs = " FROM production_records r " + FILTERS
    machines = execute_query(f"SELECT machine_code, {oee}" + runs +
                             " GROUP BY machine_code ORDER BY 2 DESC, 1", params)["rows"]
    if not machines:
        st.info("No records match these filters.")
        return
    units, rejects, efficiency = execute_query(
        f"SELECT SUM(total_quantity), SUM(rejected_quantity), {oee}" + runs, params
    )["rows"][0]
    cards = st.columns(4)
    cards[0].metric("Production · units", f"{units:,}", border=True)
    cards[1].metric("OEE", f"{efficiency:.2f}%", border=True,
                    help="Ideal time for good units divided by planned production time.")
    cards[2].metric("Quality", f"{(units-rejects)/units:.2%}" if units else "—", border=True)
    cards[3].metric("Rejection rate", f"{rejects/units:.2%}" if units else "—", border=True)

    monthly = execute_query("SELECT substr(production_date,1,7), SUM(total_quantity), "
                            "SUM(planned_quantity)" + runs + " GROUP BY 1 ORDER BY 1", params)["rows"]
    months, actual, targets = map(list, zip(*monthly))
    trend = go.Figure()
    for label, values, color, dash in [("Actual", actual, BLUE, "solid"), ("Target", targets, "#8796AC", "dot")]:
        trend.add_scatter(x=months, y=values, name=label, mode="lines+markers",
                          line=dict(color=color, dash=dash), hovertemplate="%{y:,} units")
    trend.update_layout(hovermode="x unified", xaxis_type="category", yaxis_tickformat=",")
    bars = go.Figure(go.Bar(x=[m for m, _ in machines], y=[v for _, v in machines],
                            marker_color=TEAL, hovertemplate="%{x} · %{y:.2f}%<extra></extra>"))
    bars.update_yaxes(range=[0, 100], ticksuffix="%")
    left, right = st.columns(2)
    with left:
        plot("Monthly production · units", trend)
    with right:
        plot("OEE by machine", bars)

    stops = execute_query("""SELECT reason_name, SUM(unixepoch(r.end_time)-unixepoch(r.start_time))/60
        FROM downtime_records r JOIN downtime_reasons USING (reason_id)""" + FILTERS +
        " GROUP BY reason_name ORDER BY 2 DESC, 1", params)["rows"]
    donut = go.Figure()
    if stops:
        donut.add_pie(labels=[s for s, _ in stops], values=[v for _, v in stops], hole=.62,
                      textinfo="none", marker_colors=[BLUE, TEAL, "#E9A23B", "#7756BB", "#DB6473",
                                                     "#5288AA", "#69C8BF", "#94A3B8"],
                      hovertemplate="%{label}<br>%{value:,} min · %{percent}<extra></extra>")
        donut.add_annotation(text=f"{sum(v for _, v in stops):,}<br>min", showarrow=False)
        donut.update_layout(piecolorway=[BLUE, TEAL])
    defects = execute_query("""SELECT defect_name, SUM(defect_quantity) FROM production_records r
        JOIN defect_records USING (production_id) JOIN defect_types USING (defect_type_id)""" +
        FILTERS + " GROUP BY defect_name ORDER BY 2 DESC, 1", params)["rows"]
    pareto = make_subplots(specs=[[{"secondary_y": True}]])
    if defects:
        names, counts = map(list, zip(*defects))
        cumulative = [100*sum(counts[:i])/sum(counts) for i in range(1, len(counts)+1)]
        pareto.add_bar(x=names, y=counts, name="Rejected units", marker_color=BLUE)
        pareto.add_scatter(x=names, y=cumulative, name="Cumulative", secondary_y=True,
                           line_color=TEAL, hovertemplate="%{y:.1f}%")
        pareto.update_yaxes(range=[0, 105], ticksuffix="%", secondary_y=True)
    left, right = st.columns(2)
    with left:
        plot("Downtime by reason", donut)
    with right:
        plot("Defect Pareto", pareto)


def analytics(page, params):
    """Use daily buckets for short selections and calendar months otherwise."""
    days = (date.fromisoformat(params["end"]) - date.fromisoformat(params["start"])).days
    period = "production_date" if days < 62 else "substr(production_date,1,7)"
    frequency = "Daily" if days < 62 else "Monthly"
    runs = " FROM production_records r " + FILTERS
    minutes = "(unixepoch(r.end_time)-unixepoch(r.start_time))/60.0"
    stops = " FROM downtime_records r JOIN downtime_reasons USING (reason_id) " + FILTERS

    def grouped(key, fields, source=runs, order="1"):
        # All expressions are application constants. Filter values stay bound.
        return execute_query(f"SELECT {key}, {fields}{source} GROUP BY 1 ORDER BY {order}",
                             params)["rows"]

    def breakdown(rows, color=BLUE):
        fig = go.Figure()
        if rows:
            fig.add_bar(y=[r[0] for r in rows], x=[r[1] for r in rows], orientation="h",
                        marker_color=color, hovertemplate="%{y} · %{x:,.2f}<extra></extra>")
            fig.update_yaxes(autorange="reversed", automargin=True)
        return fig

    trend = go.Figure()
    if page == "Production":
        series = grouped(period, "SUM(total_quantity), SUM(planned_quantity)")
        for index, label, color in [(1, "Actual", BLUE), (2, "Target", TEAL)]:
            trend.add_bar(x=[r[0] for r in series], y=[r[index] for r in series],
                          name=label, marker_color=color)
        trend_title = "output vs target · units"
        first_title, second_title = "Achievement by machine · %", "Output by product · units"
        first = grouped("machine_code", "100.0*SUM(total_quantity)/NULLIF(SUM(planned_quantity),0)",
                        order="2 DESC, 1")
        second = grouped("product_name", "SUM(total_quantity)",
                         " FROM production_records r JOIN products USING (product_id) " + FILTERS,
                         "2 DESC, 1")
    elif page == "Quality":
        rate = "100.0*SUM(rejected_quantity)/NULLIF(SUM(total_quantity),0)"
        series = grouped(period, rate)
        if any(value is not None for _, value in series):
            trend.add_scatter(x=[r[0] for r in series], y=[r[1] for r in series],
                              mode="lines+markers", line_color=BLUE, hovertemplate="%{y:.2f}%<extra></extra>")
            trend.update_yaxes(ticksuffix="%", rangemode="tozero")
        trend_title = "rejection rate"
        first_title, second_title = "Rejection by machine · %", "Rejected units by defect"
        first = [r for r in grouped("machine_code", rate, order="2 DESC, 1") if r[1] is not None]
        second = grouped("defect_name", "SUM(defect_quantity)",
                         " FROM production_records r JOIN defect_records USING (production_id)"
                         " JOIN defect_types USING (defect_type_id) " + FILTERS, "2 DESC, 1")
    else:
        split = ", ".join(f"SUM(CASE WHEN category='{kind}' THEN {minutes} ELSE 0 END)"
                          for kind in ("Planned", "Unplanned"))
        series = grouped(period, split, stops)
        for index, label, color in [(1, "Planned", TEAL), (2, "Unplanned", "#D97706")]:
            trend.add_bar(x=[r[0] for r in series], y=[r[index] for r in series],
                          name=label, marker_color=color)
        trend.update_layout(barmode="stack")
        trend_title = "downtime · minutes"
        first_title, second_title = "Downtime by machine · min", "Downtime by reason · min"
        first = grouped("machine_code", f"SUM({minutes})", stops, "2 DESC, 1")
        second = grouped("reason_name", f"SUM({minutes})", stops, "2 DESC, 1")

    trend.update_layout(xaxis_type="category", hovermode="x unified")
    plot(f"{frequency} {trend_title}", trend)
    left, right = st.columns(2)
    with left:
        plot(first_title, breakdown(first))
    with right:
        plot(second_title, breakdown(second, TEAL))


def csv_export(columns, rows):
    """Quote CSV fields and neutralize spreadsheet formulas, including in headers."""
    def safe(value):
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + value
        return value

    output = io.StringIO(newline="")
    writer = csv.writer(output, quoting=csv.QUOTE_ALL)
    for row in [columns, *rows]:
        writer.writerow(map(safe, row))
    return output.getvalue().encode("utf-8-sig")


def clear_history():
    st.session_state.pop("history", None)
    st.session_state.pop("answer", None)


def analyst(params):
    ask_question(params)
    history = st.session_state.get("history", [])
    if history:
        with st.expander(f"Session history ({len(history)})"):
            st.caption("Last 10 successful queries. Viewing a snapshot makes no new requests.")
            st.button("Clear history", on_click=clear_history)
            for index, (filters, snapshot) in enumerate(history):
                question, _, _, elapsed = snapshot
                st.text(question)
                st.caption(f"{filters['start']} to {filters['end']} · Line: {filters['line']} · "
                           f"Machine: {filters['machine']} · Shift: {filters['shift']} · {elapsed:.2f} s")
                if st.button("View snapshot", key=f"snapshot_{index}"):
                    st.session_state.answer = (filters, snapshot)
    if "answer" in st.session_state:
        filters, snapshot = st.session_state.answer
        if filters != params:
            st.warning("Saved result uses earlier filters. Current sidebar selections do not apply.")
            st.text(" · ".join(f"{k}: {v}" for k, v in filters.items()))
        show_result(*snapshot)


def ask_question(params):
    st.caption("Gemini receives your question, schema and filter selections. "
               "Filters guide generation. Check the SQL to confirm the scope.")
    scope = tuple(params.items())
    if st.session_state.get("answer_scope") != scope:
        st.session_state.pop("answer", None)
        st.session_state.answer_scope = scope
    with st.form("ask"):
        question = st.text_input("Ask about manufacturing", max_chars=1000,
                                 placeholder="Which three machines had the most unplanned downtime?")
        submitted = st.form_submit_button("Ask Gemini", type="primary")
    if submitted:
        question = question.strip()
        st.session_state.pop("answer", None)
        if not question:
            st.warning("Enter a question first.")
            return
        prompt = (f"Question: {question}\nApply these dashboard filters to relevant records "
                  f"(inclusive production dates, All means unrestricted): {params}. "
                  "Return standalone SQL without parameter placeholders.")
        start = monotonic()
        try:
            with st.spinner("Generating and checking SQL…"):
                answer = generate_sql(prompt, provider="gemini")
                if answer.requires_clarification:
                    st.text(answer.explanation)
                    return
                with connection() as session:
                    result = session.preview(answer.sql)
        except LLMError as exc:
            st.error(str(exc))
            if "quota" in str(exc).lower():
                st.info("Wait for the Gemini quota to reset or review a saved result below.")
            elif "timed out" in str(exc).lower():
                st.info("Check your connection and retry with a shorter question.")
            return
        except SQLValidationError:
            st.error("SQL validation blocked this query. Try rephrasing your question.")
            return
        except sqlite3.OperationalError as exc:
            if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT:
                st.error("Query exceeded five seconds. Narrow the date range or request a summary.")
            else:
                st.error("SQLite could not complete this query. Try a simpler question.")
            return
        except (sqlite3.Error, UnicodeError, OverflowError):
            st.error("Query could not finish. Try a smaller date range or an aggregated result.")
            return
        entry = (params.copy(), (question, answer, result, monotonic() - start))
        st.session_state.answer = entry
        st.session_state.history = [entry, *st.session_state.get("history", [])][:10]


def show_result(question, answer, result, elapsed):
    st.text(question)
    st.success(f"SQL validated · Read-only · {elapsed:.2f} s")
    st.text(answer.explanation)
    with st.expander("Generated SQL"):
        st.code(answer.sql, language="sql")
    if not result["rows"]:
        st.info("No matching rows.")
        return
    if result["truncated"]:
        st.warning("Preview and CSV include only the first 500 rows. Narrow the filters for fewer rows.")
    columns = result["columns"]
    if len(set(columns)) != len(columns):
        columns = [f"{i}. {name}" for i, name in enumerate(columns, 1)]
    try:
        st.download_button("Download CSV", csv_export(columns, result["rows"]),
                           file_name="manufacturing-results.csv", mime="text/csv", on_click="ignore")
    except (UnicodeError, csv.Error):
        st.warning("CSV export failed. Try selecting only text and numeric fields.")
    frame = pd.DataFrame(result["rows"], columns=columns)
    st.dataframe(frame, hide_index=True, width="stretch")
    if (len(columns) == 2 and 2 <= len(frame) <= 30
            and frame.iloc[:, 0].is_unique and pd.api.types.is_numeric_dtype(frame.iloc[:, 1])):
        plot(f"{columns[1]} by {columns[0]}", go.Figure(go.Bar(
            x=frame.iloc[:, 0].tolist(), y=frame.iloc[:, 1].tolist(), marker_color=TEAL)))


def reset_filters():
    for key in ("dates", "line", "machine", "shift"):
        st.session_state.pop(key, None)


def render_dashboard():
    page = st.sidebar.radio("Navigation", PAGES, key="page")
    st.title(page)
    first, last = execute_query(
        "SELECT MIN(production_date), MAX(production_date) FROM production_records"
    )["rows"][0]
    if first is None:
        st.info("No production records available.")
        return
    bounds = date.fromisoformat(first), date.fromisoformat(last)
    equipment = execute_query(
        """SELECT line_name, machine_code FROM machines
           JOIN production_lines USING (line_id) ORDER BY line_name, machine_code"""
    )["rows"]
    shifts = execute_query("SELECT shift_name FROM shifts ORDER BY shift_id")["rows"]
    with st.sidebar:
        st.divider()
        st.subheader("Global filters")
        dates = st.date_input("Production dates", bounds, min_value=bounds[0],
                              max_value=bounds[1], key="dates")
        lines = sorted({name for name, _ in equipment})
        line = st.selectbox("Production line", ["All", *lines], key="line")
        codes = [code for name, code in equipment if line in ("All", name)]
        if st.session_state.get("machine", "All") not in ["All", *codes]:
            st.session_state.machine = "All"
        machine = st.selectbox("Machine", ["All", *codes], key="machine")
        shift = st.selectbox("Shift", ["All", *(s[0] for s in shifts)], key="shift")
        st.button("Reset filters", on_click=reset_filters)

    if len(dates) != 2:
        st.info("Select a start and end date.")
        return
    start, end = map(str, dates)
    scope = " · ".join([dates[0].strftime("%d %b %Y") + " – " + dates[1].strftime("%d %b %Y"),
                        "All lines" if line == "All" else line,
                        "All machines" if machine == "All" else machine,
                        "All shifts" if shift == "All" else shift + " shift"])
    st.caption(scope)
    params = dict(start=start, end=end, line=line, machine=machine, shift=shift)
    if page == "Overview":
        overview(params)
        return

    source = "downtime_records" if page == "Downtime" else "production_records"
    metrics = {
        "AI Analyst": ("COUNT(DISTINCT machine_id), COUNT(*)", "Machines", "Available runs"),
        "Production": ("SUM(planned_quantity), SUM(total_quantity)", "Planned units", "Produced units"),
        "Quality": ("SUM(total_quantity-rejected_quantity), SUM(rejected_quantity)", "Good units", "Rejected units"),
        "Downtime": ("COUNT(*), SUM(unixepoch(r.end_time)-unixepoch(r.start_time))/60", "Stops", "Downtime (min)"),
    }
    expression, left, right = metrics[page]
    # SQL identifiers come from fixed page definitions. Bind every filter value.
    count, a, b = execute_query(
        f"SELECT COUNT(*), {expression} FROM {source} AS r " + FILTERS, params,
    )["rows"][0]
    if not count and page != "AI Analyst":
        st.info("No records match these filters.")
        return
    if page == "AI Analyst":
        col1, col2 = st.columns(2)
        col1.metric(left, f"{a:,}")
        col2.metric(right, f"{b:,}")
        analyst(params)
        return
    cards = st.columns(3)
    cards[0].metric(left, f"{a:,}", border=True)
    cards[1].metric(right, f"{b:,}", border=True)
    if page == "Production":
        cards[2].metric("Achievement", f"{b/a:.2%}" if a else "—", border=True)
    elif page == "Quality":
        cards[2].metric("Rejection rate", f"{b/(a+b):.2%}" if a+b else "—", border=True)
    else:
        cards[2].metric("Mean stop · min", f"{b/a:.2f}", border=True)
    analytics(page, params)


@st.cache_resource(show_spinner="Preparing the 2025 factory dataset…")
def initialize_database(path):
    if not path.exists():
        try:
            create_database(path, populate=True)
        except FileExistsError:
            if not path.is_file():
                raise
    return path


def main():
    st.set_page_config(page_title="Manufacturing SQL Analyst", page_icon="🏭", layout="wide")
    st.html("""<style>
        .stMainBlockContainer {padding-top: 3.5rem; max-width: 1580px}
        [data-testid="stSidebar"] .stSidebarContent > div {padding-top: 1.4rem}
        [data-testid="stSidebarUserContent"] {padding-top: 1rem}
        [data-testid="stMetric"] {background:white; border-top:3px solid #2563EB}
        [data-testid="stMetricValue"] {font-weight:650; font-variant-numeric:tabular-nums}
        [data-testid="stVerticalBlockBorderWrapper"] {background:white}
        .stMain h1 {font-size:2rem; letter-spacing:-.03em; padding:0}
        .stMain .stCaptionContainer p {color:#526B86}
        .stMain [data-testid="stForm"] {background:white}
        </style>""")
    st.caption("APEX PRECISION COMPONENTS   /   SYNTHETIC DATA")
    with st.sidebar:
        st.header("Manufacturing SQL Analyst")
    if not DATABASE.is_file():
        try:
            initialize_database(DATABASE)
        except (OSError, sqlite3.Error, ValueError):
            st.error("Database setup failed. Check the app logs and Python version.")
            return
    try:
        render_dashboard()
    except sqlite3.Error:
        st.sidebar.error("Connection unavailable")
        st.error("Could not read production records. Check data/manufacturing.db and its schema.")
        return
    st.sidebar.caption("🟢  SQLite connected · Read-only")


if __name__ == "__main__":
    main()
