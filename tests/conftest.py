from pathlib import Path
import pytest
from app import db
from app.config import settings

@pytest.fixture()
def database(tmp_path: Path, monkeypatch):
    path=tmp_path/"test.db"
    previous=settings.database_path
    object.__setattr__(settings,"database_path",path)
    db.init_db(path)
    yield path
    object.__setattr__(settings,"database_path",previous)
