#!/bin/sh
# Fresh fake-mode API on its own database, so the browser test never touches your data.
set -eu
cd "$(dirname "$0")/../../backend"
export SCX_DATABASE_URL="${SCX_E2E_DATABASE_URL:-postgresql+psycopg://scx:scx_local_only@127.0.0.1:5442/scx_e2e}"
export SCX_LLM_MODE=fake
uv run python - <<'PY'
import os

import psycopg
from sqlalchemy import make_url

url = make_url(os.environ["SCX_DATABASE_URL"])
admin = url.set(drivername="postgresql", database="postgres").render_as_string(hide_password=False)
with psycopg.connect(admin, autocommit=True) as connection:
    if not connection.execute("select 1 from pg_database where datname = %s", [url.database]).fetchone():
        connection.execute(f'create database "{url.database}"')
PY
uv run alembic upgrade head
uv run scx seed
[ -f var/forecast_model.json ] || uv run scx train
exec uv run uvicorn --factory supplychainx.api.main:create_app --host 127.0.0.1 --port 8031
