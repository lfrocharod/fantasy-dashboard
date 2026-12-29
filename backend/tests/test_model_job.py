"""The daily FPL model job on Vercel, with its model kept in the database."""

from __future__ import annotations

import base64
import tomllib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from fantasy import scheduled, season
from fantasy.leagues.draft import sync

ROOT = Path(__file__).parents[2]


class Docs:
    def __init__(self) -> None:
        self.docs: dict[str, Any] = {}

    def get_document(self, key: str) -> Any:
        return self.docs.get(key)

    def put_document(self, key: str, payload: Any) -> None:
        self.docs[key] = payload

    def close(self) -> None: ...


@pytest.fixture
def trained(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """The seasons of every training there was."""
    pytest.importorskip("sklearn")
    from fantasy.ml import cli
    from fantasy.ml import model as M
    from fantasy.ml.features import FEATURES

    ran: list[tuple[str, ...]] = []

    def fitted(seasons: tuple[str, ...]) -> M.Artifact:
        ran.append(seasons)
        return M.Artifact(estimator=M.make_estimator(), features=list(FEATURES), seasons=list(seasons), trained_rows=9)

    monkeypatch.setattr(cli, "fitted", fitted)
    monkeypatch.setenv("WEB_CRYPTO_KEY", base64.b64encode(b"k" * 32).decode())
    return ran


def test_it_trains_once_a_season_and_again_for_new_packages(
    trained: list[tuple[str, ...]], monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fantasy.ml import stored

    db = Docs()
    quiet: Any = lambda _m: None  # noqa: E731
    first = stored.load_or_train(db, "2026-27", quiet)
    again = stored.load_or_train(db, "2026-27", quiet)
    assert len(trained) == 1 and trained[0][0] == "2019-20" and trained[0][-1] == "2025-26"
    assert again.trained_at == first.trained_at
    stored.load_or_train(db, "2027-28", quiet)
    assert len(trained) == 2 and trained[1][-1] == "2026-27"
    monkeypatch.setattr(stored, "version", lambda _p: "99.0")
    stored.load_or_train(db, "2027-28", quiet)
    assert len(trained) == 3


def test_a_model_this_app_did_not_write_is_never_loaded(
    trained: list[tuple[str, ...]], monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fantasy.ml import stored

    db = Docs()
    stored.load_or_train(db, "2026-27", lambda _m: None)
    real = stored.joblib.load
    loaded: list[object] = []
    monkeypatch.setattr(stored.joblib, "load", lambda f: loaded.append(f) or real(f))
    good = db.docs[stored.KEY]["model"]
    for bad in (base64.b64encode(b"a pickle").decode(), good[:-8] + "AAAAAAA="):
        db.docs[stored.KEY]["model"] = bad
        said: list[str] = []
        stored.load_or_train(db, "2026-27", said.append)
        assert "not readable" in said[0] and loaded == []
    assert len(trained) == 3


@pytest.fixture
def on(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Docs:
    from fantasy.core import db as core_db

    docs = Docs()
    for name, value in (("VERCEL_SYNC", "1"), ("VERCEL_ENV", "production"), ("DATABASE_URL", "postgresql://nowhere/x"),
                        ("FANTASY_CACHE_DIR", str(tmp_path))):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(core_db, "DB", lambda _url: docs)
    monkeypatch.setattr(season, "current", lambda: dict.fromkeys(season.LEAGUES, "active"))
    return docs


def test_the_job_predicts_and_counts_its_time(on: Docs, monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[bool] = []
    monkeypatch.setattr(sync, "predict_fpl", lambda _db, stored: ran.append(stored))
    client = TestClient(scheduled.model_app)
    assert client.post("/").json() == {"result": "predicted"} and ran == [True]
    ((_day, spent),) = on.docs["sync.times"].items()
    assert spent["model"][0] == 1
    assert client.get("/").status_code == 405

    monkeypatch.setattr(season, "current", lambda: {"fpl": "paused"})
    assert client.post("/").json() == {"result": "season over"} and ran == [True]
    monkeypatch.setenv("VERCEL_SYNC", "0")
    assert client.post("/").json() == {"result": "off"}


def test_a_failure_shows_without_its_address(on: Docs, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(_db: object, stored: bool) -> None:
        raise ConnectionError("https://hush.example/424242")

    monkeypatch.setattr(sync, "predict_fpl", broken)
    with pytest.raises(scheduled.SyncFailed) as e:
        scheduled.model_run()
    assert str(e.value) == "FPL model (ConnectionError)" and e.value.__cause__ is None


def test_it_installs_the_same_versions_as_everything_else() -> None:
    def locked(folder: str) -> dict[str, str]:
        lock = tomllib.loads((ROOT / folder / "uv.lock").read_text())
        return {p["name"]: p["version"] for p in lock["package"] if p["name"] != "fantasy-model-job"}

    ours, all_of_it = locked("model"), locked("backend")
    assert ours == {name: all_of_it[name] for name in ours}
    assert "scikit-learn" in ours and "pyarrow" not in ours
    limits = [SimpleNamespace(**tomllib.loads((ROOT / f / "pyproject.toml").read_text())["tool"]["uv"]) for f in ("backend", "model")]
    assert getattr(limits[0], "exclude-newer") == getattr(limits[1], "exclude-newer")
