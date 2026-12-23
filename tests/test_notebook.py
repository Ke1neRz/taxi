"""Проверки структуры аналитического Jupyter Notebook для проекта такси."""

from __future__ import annotations

import json
from pathlib import Path

NOTEBOOK_PATH = Path(__file__).resolve().parents[1] / "notebooks" / "taxi_analysis.ipynb"


def test_taxi_notebook_has_required_queries_plots_and_conclusions() -> None:
    """Notebook должен содержать 3+ SQL-запроса, 2+ графика, MV, аномалии и выводы."""

    notebook = json.loads(NOTEBOOK_PATH.read_text(encoding="utf-8"))
    code_cells = [
        "".join(cell.get("source", []))
        for cell in notebook["cells"]
        if cell["cell_type"] == "code"
    ]
    markdown_cells = [
        "".join(cell.get("source", []))
        for cell in notebook["cells"]
        if cell["cell_type"] == "markdown"
    ]
    combined_code = "\n".join(code_cells)
    combined_md = "\n".join(markdown_cells)

    assert combined_code.count("client.query_df") >= 4
    assert combined_code.count("plt.show()") >= 3
    for mv_table in ("trips_by_hour", "trips_by_weekday", "trips_by_tarif", "trips_by_weather"):
        assert mv_table in combined_code
    assert "taxists" in combined_code
    assert "is_anomaly" in combined_code
    assert "CLICKHOUSE_DATABASE" in combined_code
    assert "FROM taxi." not in combined_code
    assert "Выводы" in combined_md
    assert "аномал" in combined_md.lower()


def test_taxi_notebook_keeps_python_out_of_markdown_cells() -> None:
    """Python-код не должен случайно попадать в Markdown-ячейки."""

    notebook = json.loads(NOTEBOOK_PATH.read_text(encoding="utf-8"))
    markdown = [
        "".join(cell.get("source", []))
        for cell in notebook["cells"]
        if cell["cell_type"] == "markdown"
    ]

    assert all("import clickhouse_connect" not in source for source in markdown)
