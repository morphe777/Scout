"""Settings of the process, from environment variables only. Everything else is in the admin."""

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent


def _bool(name: str, default: bool) -> bool:
    value = os.environ.get(name, "").strip().lower()
    return default if not value else value in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    secret_key: str = field(default="", repr=False)
    secure_cookies: bool = True
    web_dir: Path = ROOT / "web" / "dist"
    changelog: Path = ROOT / "CHANGELOG.md"
    commit: str = "dev"

    @property
    def database(self) -> Path:
        return self.data_dir / "scout.db"

    @property
    def ca_file(self) -> Path:
        """Optional PEM of a private certificate authority (SearXNG, Browserless, LLM gateway)."""
        return self.data_dir / "ca.crt"

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ.get
        return cls(
            data_dir=Path(env("SCOUT_DATA_DIR") or ROOT / "data" / "dev"),
            secret_key=(env("SCOUT_SECRET_KEY") or "").strip(),
            secure_cookies=_bool("SCOUT_SECURE_COOKIES", True),
            web_dir=Path(env("SCOUT_WEB_DIR") or ROOT / "web" / "dist"),
            changelog=Path(env("SCOUT_CHANGELOG") or ROOT / "CHANGELOG.md"),
            commit=env("SCOUT_COMMIT") or "dev",
        )
