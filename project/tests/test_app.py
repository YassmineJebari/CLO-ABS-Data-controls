"""Headless smoke test of the Streamlit UI (Streamlit's official AppTest)."""
from pathlib import Path

from streamlit.testing.v1 import AppTest


def test_app_runs_end_to_end_on_demo_data():
    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=60).run()
    assert not at.exception
    next(b for b in at.button if "Run controls" in b.label).click()
    at.run()
    assert not at.exception
    assert any("Overall status" in e.value for e in at.error)       # demo data has Critical anomalies => Red
