"""Application configuration — single source for paths and DB."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="STORE_INTEL_")

    database_url: str = f"sqlite:///{ROOT / 'data' / 'store_intel.db'}"
    data_dir: Path = DATA_DIR
    pos_csv: Path = DATA_DIR / "pos_transactions.csv"
    layout_json: Path = DATA_DIR / "store_layout.json"
    stale_feed_minutes: int = 10
    conversion_window_minutes: int = 5
    heatmap_min_sessions: int = 20


settings = Settings()
