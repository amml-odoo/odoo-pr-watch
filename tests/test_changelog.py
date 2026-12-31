from prwatch import changelog
from prwatch.server import App

TEXT = """# Changelog

Intro text.

## Unreleased

### Added
- Not released yet.

## 0.7.0 - 2026-12-31

### Added
- A **reviewer view**, with `layout = "reviewer"`.
- Sections that wrap
  over two lines.

### Fixed

- A blank line before the item.

## 0.6.0 - 2026-12-28

### Added
- macOS support.

## 0.5.0 - 2026-12-20

### Added
- Start and stop.
"""


def test_releases_are_parsed_without_unreleased():
    releases = changelog.parse(TEXT)
    assert [release["version"] for release in releases] == ["0.7.0", "0.6.0", "0.5.0"]
    assert releases[0]["date"] == "2026-12-31"
    assert releases[0]["groups"] == [
        {
            "title": "Added",
            "items": ['A **reviewer view**, with `layout = "reviewer"`.', "Sections that wrap over two lines."],
        },
        {"title": "Fixed", "items": ["A blank line before the item."]},
    ]


def test_only_releases_after_the_seen_version_up_to_the_current_one():
    releases = changelog.parse(TEXT)
    assert [r["version"] for r in changelog.between(releases, "0.5.0", "0.7.0")] == ["0.7.0", "0.6.0"]
    assert [r["version"] for r in changelog.between(releases, "0.6.0", "0.6.0")] == []
    assert changelog.previous(releases, "0.7.0") == "0.6.0"
    assert changelog.previous(releases, "0.5.0") == "0"


def test_the_shipped_changelog_parses():
    assert changelog.load()


def make_app(config, monkeypatch, current):
    monkeypatch.setattr(changelog, "load", lambda: changelog.parse(TEXT))
    monkeypatch.setattr("prwatch.server.__version__", current)
    return App(config, lambda current, store: None)


def test_fresh_install_shows_nothing(config, store, monkeypatch):
    assert make_app(config, monkeypatch, "0.7.0").unseen_changes(store) == []


def test_existing_user_sees_the_new_release_until_dismissed(config, store, monkeypatch):
    store.record_poll("2026-12-30T10:00:00Z", ok=True, pr_count=3)
    app = make_app(config, monkeypatch, "0.7.0")
    assert [r["version"] for r in app.unseen_changes(store)] == ["0.7.0"]
    app.dismiss_changelog(store, {}, {})
    assert app.unseen_changes(store) == []


def test_skipped_versions_are_all_shown(config, store, monkeypatch):
    store.set_meta("changelog_seen", "0.5.0")
    app = make_app(config, monkeypatch, "0.7.0")
    assert [r["version"] for r in app.unseen_changes(store)] == ["0.7.0", "0.6.0"]
