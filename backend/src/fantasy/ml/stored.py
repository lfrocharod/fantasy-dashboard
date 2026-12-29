"""The trained FPL model in the database, for a host that keeps no files (Vercel).

It is trained on finished seasons only, so once a season is enough. It's trained
again when the packages that read it have changed: scikit-learn promises nothing
about a model from another version of itself.

Loading a pickled model can run code. It's therefore encrypted with the app's own
key (`WEB_CRYPTO_KEY`), which also proves that this app wrote it: whoever can only
write to the database can't slip in another one.
"""

from __future__ import annotations

import base64
import io
import sys
from collections.abc import Callable
from importlib.metadata import version
from typing import Any

import joblib

from fantasy.core.secretbox import decrypt, encrypt
from fantasy.ml import history as H
from fantasy.ml import model as M
from fantasy.ml.features import FEATURES

KEY = "fpl.model"  # in `documents`


def made_with(season: str) -> dict[str, Any]:
    """What a stored model has to match to be used."""
    packages = {p: version(p) for p in ("scikit-learn", "numpy", "joblib")}
    return {"season": season, "python": sys.version.split()[0].rsplit(".", 1)[0],
            "features": list(FEATURES), "params": M.PARAMS, **packages}


def load_or_train(db: Any, season: str, say: Callable[[str], None] = print) -> M.Artifact:
    doc, needs = db.get_document(KEY) or {}, made_with(season)
    if doc.get("made_with") == needs:
        try:
            blob = base64.b64decode(decrypt(doc["model"]))
            return M.checked(joblib.load(io.BytesIO(blob)), "the stored model")
        except Exception as e:  # noqa: BLE001 - another key, or a damaged row: a new model replaces it
            say(f"stored FPL model not readable ({type(e).__name__})")
    from fantasy.ml.cli import fitted

    artifact = fitted(H.seasons_before(season))
    out = io.BytesIO()
    joblib.dump(artifact, out, compress=3)
    db.put_document(KEY, {"made_with": needs, "trained_at": artifact.trained_at,
                          "model": encrypt(base64.b64encode(out.getvalue()).decode())})
    say(f"FPL model trained on {artifact.trained_rows:,} rows")
    return artifact
