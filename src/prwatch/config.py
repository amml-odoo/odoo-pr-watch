import os
import tomllib
from dataclasses import dataclass, fields
from pathlib import Path


def _xdg_dir(variable: str, fallback: str) -> Path:
    return Path(os.environ.get(variable) or Path.home() / fallback)


CONFIG_PATH = Path(os.environ.get("PRWATCH_CONFIG") or _xdg_dir("XDG_CONFIG_HOME", ".config") / "prwatch/config.toml")
DATA_DIR = _xdg_dir("XDG_DATA_HOME", ".local/share") / "prwatch"


@dataclass(frozen=True)
class Config:
    author_query: str = "is:pr is:open author:@me archived:false"
    assignee_query: str = "is:pr is:open assignee:@me archived:false"
    review_query: str = "is:pr is:open review-requested:@me archived:false"
    active_minutes: int = 5
    idle_minutes: int = 30
    stale_review_days: int = 3
    task_url: str = "https://www.odoo.com/odoo/project.task/{task_id}"
    port: int = 8765
    db_path: Path = DATA_DIR / "prwatch.db"

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> "Config":
        if not path.exists():
            return cls()
        data = tomllib.loads(path.read_text())
        unknown = set(data) - {field.name for field in fields(cls)}
        if unknown:
            raise ValueError(f"Unknown keys in {path}: {', '.join(sorted(unknown))}")
        if "db_path" in data:
            data["db_path"] = Path(data["db_path"]).expanduser()
        return cls(**data)

    def to_toml(self) -> str:
        lines = []
        for field in fields(self):
            value = getattr(self, field.name)
            rendered = str(value) if isinstance(value, int) else '"' + str(value).replace('"', '\\"') + '"'
            lines.append(f"{field.name} = {rendered}")
        return "\n".join(lines) + "\n"
