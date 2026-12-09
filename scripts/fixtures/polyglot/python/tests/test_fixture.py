import os

import pytest

from conftest import mark_ran
from fixture_polyglot import add


def test_fast():
    assert os.environ["TEST_TIER"] in ("fast", "full")
    assert add(2, 3) == 5
    mark_ran("fast-ran")


@pytest.mark.slow
def test_slow():
    assert os.environ["TEST_TIER"] != "fast", "a slow test ran in the fast tier"
    mark_ran("slow-ran")
