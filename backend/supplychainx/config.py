from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SCX_", env_file=("../.env", ".env"), extra="ignore",
                                      env_ignore_empty=True)

    database_url: str = "postgresql+psycopg://scx:scx_local_only@127.0.0.1:5442/scx"
    model: str = "claude-opus-5-6"
    llm_mode: Literal["live", "fake"] = "fake"  # live costs money, so it is always asked for
    jwt_secret: str = ""
    sim_runs: int = 500
    solver_time_limit_s: float = 30.0
    seed: int = 42
    seed_viewer_password: str = ""
    seed_planner_password: str = ""
    seed_approver_password: str = ""


@lru_cache
def settings() -> Settings:
    return Settings()
