import os

import pytest
from fastapi.testclient import TestClient

# Los tests nunca hablan con una nube de verdad, aunque haya clouds.yaml
os.environ["HANGAR_OPENSTACK"] = "0"

from hangar.main import app  # noqa: E402


@pytest.fixture
def client():
    # Host permitido por el middleware de Hangar (TestClient usa "testserver").
    return TestClient(app, base_url="http://127.0.0.1")


@pytest.fixture(autouse=True)
def _fresh_caches():
    """La lista de máquinas se guarda unos segundos: que no pase de un test a otro."""
    from hangar import common
    common.invalidate_list()
    common.pop_notices()
    yield
    common.invalidate_list()
