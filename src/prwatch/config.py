import json
import os
import tomllib
from dataclasses import Field, dataclass, field, fields
from pathlib import Path
from typing import Any


def _xdg_dir(variable: str, fallback: str) -> Path:
    return Path(os.environ.get(variable) or Path.home() / fallback)


CONFIG_PATH = Path(os.environ.get("PRWATCH_CONFIG") or _xdg_dir("XDG_CONFIG_HOME", ".config") / "prwatch/config.toml")
DATA_DIR = _xdg_dir("XDG_DATA_HOME", ".local/share") / "prwatch"
INSTALL_HINT = "Edit the config file, then run prwatch install."
THEMES = {"auto": "Match system", "light": "Light", "dark": "Dark"}
SWITCH = {"on": "Show", "off": "Hide"}
REVIEW_ORDERS = {"oldest": "Oldest request first", "quick": "Quick reviews first"}
LAYOUTS = {"author": "Your pull requests first", "reviewer": "Review requests first"}


class ConfigError(ValueError):
    def __init__(self, errors: dict[str, str]):
        super().__init__("; ".join(f"{key}: {message}" for key, message in errors.items()))
        self.errors = errors


def setting(
    default: Any,
    label: str,
    hint: str,
    *,
    section: str,
    editable: bool = True,
    required: bool = False,
    minimum: int | None = None,
    maximum: int | None = None,
    choices: dict[str, str] | None = None,
) -> Any:
    metadata = {
        "label": label,
        "hint": hint,
        "section": section,
        "editable": editable,
        "required": required,
        "min": minimum,
        "max": maximum,
        "choices": [{"value": value, "label": label} for value, label in (choices or {}).items()],
    }
    return field(default=default, metadata=metadata)


@dataclass(frozen=True)
class Config:
    author_query: str = setting(
        "is:pr is:open author:@me archived:false",
        "Your pull requests",
        "GitHub search for the pull requests you opened.",
        section="Watch",
        required=True,
    )
    assignee_query: str = setting(
        "is:pr is:open assignee:@me archived:false",
        "Assigned to you",
        "Listed like your own pull requests. Leave empty to turn off.",
        section="Watch",
    )
    review_query: str = setting(
        "is:pr is:open review-requested:@me archived:false",
        "Review requests",
        "Pull requests waiting on your review or your team's. Leave empty to hide the review panel.",
        section="Watch",
    )
    reviewed_query: str = setting(
        "is:pr is:open reviewed-by:@me -author:@me archived:false",
        "Reviewed by you",
        "Pull requests you reviewed, to show new commits or replies since. Leave empty to turn off.",
        section="Watch",
    )
    active_minutes: int = setting(
        5,
        "Poll every (minutes) while checks run",
        "Also how often the timer wakes up.",
        section="Schedule",
        minimum=1,
        maximum=60,
    )
    idle_minutes: int = setting(
        30,
        "Poll every (minutes) otherwise",
        "When no check is running. At least the interval above.",
        section="Schedule",
        minimum=1,
        maximum=1440,
    )
    theme: str = setting(
        "auto",
        "Theme",
        "Click to switch between light and dark. Until you pick one, it follows your system.",
        section="Display",
        choices=THEMES,
    )
    layout: str = setting(
        "author",
        "Layout",
        "Review requests first gives reviews the main area, with your own pull requests in a compact side column.",
        section="Display",
        choices=LAYOUTS,
    )
    review_order: str = setting(
        "oldest",
        "Review order",
        "Quick reviews first lists small requests (under 50 changed lines and at most 3 files) before the rest.",
        section="Display",
        choices=REVIEW_ORDERS,
    )
    daily_pun: str = setting(
        "on",
        "Coding pun of the day",
        "A small box at the bottom of the side column with a programming joke, new each day.",
        section="Display",
        choices=SWITCH,
    )
    stale_review_days: int = setting(
        3,
        "Flag reviews pending after (days)",
        "Pending reviewers and review requests turn amber after this many days.",
        section="Display",
        minimum=1,
        maximum=365,
    )
    stale_pr_days: int = setting(
        14,
        "Flag your pull requests idle after (days)",
        "Your pull requests with no activity for this many days get an idle badge.",
        section="Display",
        minimum=1,
        maximum=365,
    )
    task_url: str = setting(
        "https://www.odoo.com/odoo/project.task/{task_id}",
        "Task link",
        "{task_id} is replaced by the id found in the commits. Leave empty to hide task links.",
        section="Display",
    )
    port: int = setting(
        8765, "Dashboard port", INSTALL_HINT, section="Installation", editable=False, minimum=1024, maximum=65535
    )
    db_path: Path = setting(DATA_DIR / "prwatch.db", "Database", INSTALL_HINT, section="Installation", editable=False)

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> "Config":
        if not path.exists():
            return cls()
        return cls.from_mapping(tomllib.loads(path.read_text()))

    @classmethod
    def from_mapping(cls, data: dict[str, Any]) -> "Config":
        specs = {spec.name: spec for spec in fields(cls)}
        errors = {key: "unknown setting" for key in data if key not in specs}
        values: dict[str, Any] = {}
        for key, value in data.items():
            if key not in specs:
                continue
            if error := _check(specs[key], value):
                errors[key] = error
            else:
                values[key] = Path(value).expanduser() if key == "db_path" else value
        if errors:
            raise ConfigError(errors)
        config = cls(**values)
        if errors := config._cross_check():
            raise ConfigError(errors)
        return config

    def _cross_check(self) -> dict[str, str]:
        errors = {}
        if self.idle_minutes < self.active_minutes:
            errors["idle_minutes"] = "must be at least the interval while checks run"
        if self.task_url:
            try:
                self.task_url.format(task_id="1")
            except (KeyError, IndexError, ValueError):
                errors["task_url"] = "only {task_id} may appear between braces"
            else:
                if "{task_id}" not in self.task_url:
                    errors["task_url"] = "must contain {task_id}"
        return errors

    def describe(self) -> list[dict[str, Any]]:
        return [
            {
                "key": spec.name,
                "type": _type(spec),
                "value": _plain(getattr(self, spec.name)),
                "default": _plain(spec.default),
                **spec.metadata,
            }
            for spec in fields(self)
        ]

    def to_toml(self, *, changed_only: bool = False) -> str:
        lines = [
            f"{spec.name} = {_toml_value(getattr(self, spec.name))}"
            for spec in fields(self)
            if not changed_only or getattr(self, spec.name) != spec.default
        ]
        return "".join(f"{line}\n" for line in lines)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        staging = path.with_name(f".{path.name}.tmp")
        staging.write_text(self.to_toml(changed_only=True))
        staging.replace(path)


def _check(spec: Field, value: Any) -> str | None:
    if isinstance(spec.default, int):
        if not isinstance(value, int) or isinstance(value, bool):
            return "must be a whole number"
        low, high = spec.metadata["min"], spec.metadata["max"]
        return f"must be between {low} and {high}" if not low <= value <= high else None
    if not isinstance(value, str):
        return "must be text"
    if spec.metadata["required"] and not value.strip():
        return "cannot be empty"
    allowed = [choice["value"] for choice in spec.metadata["choices"]]
    if allowed and value not in allowed:
        return f"must be one of {', '.join(allowed)}"
    return None


def _type(spec: Field) -> str:
    if isinstance(spec.default, int):
        return "number"
    return "choice" if spec.metadata["choices"] else "text"


def _plain(value: Any) -> Any:
    return str(value) if isinstance(value, Path) else value


def _toml_value(value: Any) -> str:
    return str(value) if isinstance(value, int) else json.dumps(str(value))
