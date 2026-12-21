"""Local runs use .env (development) unless APP_ENV=production is set explicitly."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROBE = "from app.core import config; print(config.APP_ENV, config.ENV_FILE.name)"


def run(app_env=None):
    env = {k: v for k, v in os.environ.items() if k != "APP_ENV"}
    if app_env is not None:
        env["APP_ENV"] = app_env
    return subprocess.run([sys.executable, "-c", PROBE], cwd=ROOT, env=env,
                          capture_output=True, text=True)


def test_defaults_to_development():
    out = run()
    assert out.returncode == 0, out.stderr
    assert out.stdout.split()[-2:] == ["development", ".env"]


def test_production_only_when_asked():
    out = run("production")
    assert out.returncode == 0, out.stderr
    assert out.stdout.split()[-2:] == ["production", ".env.production"]


def test_rejects_unknown_env():
    out = run("staging")
    assert out.returncode != 0 and "APP_ENV must be" in out.stderr
