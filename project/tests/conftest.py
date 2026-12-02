import pytest

from clo_controls.config import load_config
from clo_controls.engine import run_pipeline
from clo_controls.ingestion import load_inputs
from clo_controls.synthetic import generate


def run_frames(pos, prc, cf, cfg=None):
    cfg = cfg or load_config()
    return run_pipeline(load_inputs(pos, prc, cf, cfg), cfg)


@pytest.fixture(scope="session")
def cfg():
    return load_config()


@pytest.fixture(scope="session")
def synthetic():
    return generate()


@pytest.fixture(scope="session")
def result(synthetic, cfg):
    return run_frames(synthetic.positions, synthetic.previous_prices, synthetic.cashflows, cfg)
