import pytest


@pytest.fixture(autouse=True)
def _fictional_profile():
    ""
    from tests.persona import persona
    persona()
    yield
