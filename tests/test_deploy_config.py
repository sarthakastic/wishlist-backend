"""Guards the Vercel deployment files against drifting from the local setup."""
import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_pyproject_dependencies_match_requirements():
    requirements = [
        line.strip()
        for line in (ROOT / "requirements.txt").read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert pyproject["project"]["dependencies"] == requirements


def test_vercel_entrypoint_is_the_fastapi_app():
    from fastapi import FastAPI

    import app.main

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    module, _, name = pyproject["tool"]["vercel"]["entrypoint"].partition(":")
    assert module == "app.main"
    assert isinstance(getattr(app.main, name), FastAPI)
    assert "app/main.py" in json.loads((ROOT / "vercel.json").read_text())["functions"]
