"""Settings loaded from environment variables (and an optional .env file).

Keeping configuration in one place means the rest of the code never reads
os.environ directly, which makes it easy to test and easy to reason about.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    # Which Claude model drives the agent, and which one grades it during evals.
    model: str = "claude-opus-5-5"
    judge_model: str = "claude-haiku-5-5"
    # How hard the model thinks: low | medium | high | xhigh | max.
    # More effort = better answers on hard questions, but slower and pricier.
    effort: str = "medium"

    # Guardrails for the agent loop.
    max_steps: int = 15  # max model calls per question
    max_cost_usd: float = 1.00  # stop a single run once it has spent this much

    # Guardrails for the SQL tool.
    max_rows: int = 50  # rows returned to the model per query
    query_timeout_s: float = 5.0

    # Paths.
    db_path: Path = Path("data/shop.db")
    output_dir: Path = Path("outputs")  # charts land here
    trace_dir: Path = Path("traces")  # one JSON trace per agent run

    @classmethod
    def from_env(cls) -> Settings:
        load_dotenv()
        env = os.environ.get
        defaults = cls()
        return cls(
            model=env("QUERYPILOT_MODEL", defaults.model),
            judge_model=env("QUERYPILOT_JUDGE_MODEL", defaults.judge_model),
            effort=env("QUERYPILOT_EFFORT", defaults.effort),
            max_steps=int(env("QUERYPILOT_MAX_STEPS", defaults.max_steps)),
            max_cost_usd=float(env("QUERYPILOT_MAX_COST_USD", defaults.max_cost_usd)),
            max_rows=int(env("QUERYPILOT_MAX_ROWS", defaults.max_rows)),
            query_timeout_s=float(env("QUERYPILOT_QUERY_TIMEOUT_S", defaults.query_timeout_s)),
            db_path=Path(env("QUERYPILOT_DB_PATH", defaults.db_path)),
            output_dir=Path(env("QUERYPILOT_OUTPUT_DIR", defaults.output_dir)),
            trace_dir=Path(env("QUERYPILOT_TRACE_DIR", defaults.trace_dir)),
        )
