import pytest
from backend.app.core.governance_dag.loi.sequencer import reset_loi

@pytest.fixture
def seed():
    return 42

def pytest_runtest_setup():
    reset_loi()
