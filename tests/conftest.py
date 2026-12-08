import importlib.util
import shutil
from pathlib import Path

import pytest

from datagate.backends import open_backend
from datagate.catalog import load_catalog
from datagate.gate import Gate

EXAMPLES = Path(__file__).parent.parent / "examples"


@pytest.fixture(scope="session")
def catalog_path(tmp_path_factory) -> Path:
    """Copy the example catalog into a temp dir and build demo data next to it."""
    out = tmp_path_factory.mktemp("demo")
    shutil.copy(EXAMPLES / "catalog.yaml", out / "catalog.yaml")
    shutil.copytree(EXAMPLES / "foundations", out / "foundations")
    shutil.copytree(EXAMPLES / "reference", out / "reference")
    spec = importlib.util.spec_from_file_location("make_demo_data", EXAMPLES / "make_demo_data.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.main(out)
    return out / "catalog.yaml"


@pytest.fixture
def catalog(catalog_path):
    return load_catalog(catalog_path)


@pytest.fixture
def gate_for(catalog):
    opened = []

    def make(client_name: str) -> Gate:
        backend = open_backend(catalog.backend)
        opened.append(backend)
        return Gate(catalog, catalog.clients[client_name], backend)

    yield make
    for b in opened:
        b.close()
