from factories import check, make_pr, search_node

from prwatch.github import GitHubError, parse_pull_request
from prwatch.marker import parse_marker, render_marker, with_marker
from prwatch.models import Action, CheckState, IgnoreMarker, Role

SHA = "a" * 40
FAILING = (check("ci/security", CheckState.ERROR), check("ci/runbot", CheckState.SUCCESS))


def action_of(store, pr_id="PR_1"):
    return store.con.execute("SELECT action FROM prs WHERE id = ?", (pr_id,)).fetchone()["action"]


def test_note_is_visible_and_round_trips():
    block = render_marker(SHA, ["ci/security", "build (3.11)"], "me")
    assert "> **PR Watch:** me ignored the failing `ci/security`, `build (3.11)` on aaaaaaa." in block
    assert parse_marker(f"Intro\n\n{block}") == IgnoreMarker(SHA, ("ci/security", "build (3.11)"), "me")


def test_note_is_added_replaced_and_removed_without_touching_the_rest():
    body = "## Why\r\nBecause."
    added = with_marker(body, SHA, ["ci/security"], "me")
    assert added.startswith(body)
    assert parse_marker(added).checks == ("ci/security",)
    replaced = with_marker(added, SHA, ["ci/runbot", "ci/security"], "me")
    assert replaced.count("prwatch:ignored {") == 1
    assert parse_marker(replaced).checks == ("ci/runbot", "ci/security")
    assert with_marker(replaced, SHA, [], "me") == body
    assert with_marker(body, SHA, [], "me") == body
    assert with_marker(None, SHA, ["ci/security"], "me").startswith("<!-- prwatch:ignored")


def test_broken_note_is_ignored():
    assert parse_marker("<!-- prwatch:ignored {oops} -->x<!-- /prwatch:ignored -->") is None
    assert parse_marker("no note") is None


def test_pull_request_reads_the_note_from_its_description():
    node = search_node(body=render_marker(SHA, ["ci/security"], "bob"))
    assert parse_pull_request(node, Role.REVIEWER, "me").ignore_marker == IgnoreMarker(SHA, ("ci/security",), "bob")


def test_reviewer_sees_the_author_ignore_for_the_current_commit_only(poller, source, store):
    marker = IgnoreMarker(SHA, ("ci/security",), "bob")
    source.to_review = [make_pr(role=Role.REVIEWER, author="bob", checks=FAILING, ignore_marker=marker)]
    poller.poll()
    [pr] = store.open_pull_requests()
    assert {c["name"]: (c["ignored"], c["by_author"]) for c in pr["checks"]} == {
        "ci/runbot": (False, False),
        "ci/security": (False, True),
    }
    assert source.markers == []
    source.to_review = [make_pr(role=Role.REVIEWER, head_sha="c" * 40, checks=FAILING, ignore_marker=marker)]
    poller.poll()
    assert not any(c["by_author"] for c in store.open_pull_requests()[0]["checks"])


def test_author_ignore_counts_like_a_local_one(poller, source, store):
    marker = IgnoreMarker(SHA, ("ci/security",), "me")
    source.authored = [make_pr(checks=FAILING, ignore_marker=marker)]
    poller.poll()
    assert action_of(store) == Action.WAITING


def test_sharing_writes_every_ignored_check_and_undo_removes_one(poller, source, store):
    source.authored = [make_pr(checks=(*FAILING, check("ci/lint", CheckState.FAILURE)))]
    poller.poll()
    store.set_check_ignored("PR_1", "ci/security", True)
    poller.share_ignores("PR_1", "ci/security", True)
    store.set_check_ignored("PR_1", "ci/lint", True)
    poller.share_ignores("PR_1", "ci/lint", True)
    store.set_check_ignored("PR_1", "ci/security", False)
    poller.share_ignores("PR_1", "ci/security", False)
    assert source.markers == [
        ("acme/shop", 1, SHA, ("ci/security",)),
        ("acme/shop", 1, SHA, ("ci/lint", "ci/security")),
        ("acme/shop", 1, SHA, ("ci/lint",)),
    ]


def test_reviewers_never_edit_the_description(poller, source):
    source.to_review = [make_pr(role=Role.REVIEWER, checks=FAILING)]
    poller.poll()
    poller.share_ignores("PR_1", "ci/security", True)
    assert source.markers == []


def test_a_push_removes_the_authors_stale_note(poller, source):
    old = IgnoreMarker("c" * 40, ("ci/security",), "me")
    source.authored = [make_pr(checks=FAILING, ignore_marker=old)]
    poller.poll()
    assert source.markers == [("acme/shop", 1, SHA, ())]


def test_a_failed_cleanup_does_not_stop_the_poll(poller, source, store):
    source.authored = [make_pr(checks=FAILING, ignore_marker=IgnoreMarker("c" * 40, ("ci/security",), "me"))]
    real = source.set_ignore_marker

    def refuse(*args):
        raise GitHubError("forbidden")

    source.set_ignore_marker = refuse
    poller.poll()
    source.set_ignore_marker = real
    assert action_of(store) == Action.FAILING
