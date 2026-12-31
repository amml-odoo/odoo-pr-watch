import json
import shutil
import subprocess
from collections.abc import Sequence
from typing import Any, Protocol

from prwatch.marker import parse_marker, with_marker
from prwatch.models import (
    BackToYou,
    Check,
    CheckState,
    MyReview,
    MyThreads,
    PullRequest,
    Reply,
    Reviewer,
    ReviewerState,
    Role,
)
from prwatch.rules import extract_tasks

SEARCH_QUERY = """
query($q: String!, $cursor: String) {
  viewer { login }
  search(query: $q, type: ISSUE, first: 50, after: $cursor) {
    pageInfo { hasNextPage endCursor }
    nodes {
      ... on PullRequest {
        id number title url body isDraft isCrossRepository mergeable mergeStateStatus reviewDecision
        createdAt updatedAt baseRefName headRefName additions deletions changedFiles
        author { login }
        repository { nameWithOwner }
        latestOpinionatedReviews(first: 20) { nodes { state author { login } } }
        reviewRequests(first: 20) { nodes { requestedReviewer { ... on Actor { login } ... on Team { slug } } } }
        timelineItems(itemTypes: [REVIEW_REQUESTED_EVENT], last: 50) {
          nodes {
            ... on ReviewRequestedEvent { createdAt requestedReviewer { ... on Actor { login } ... on Team { slug } } }
          }
        }
        THREADS
        comments(last: 20) { nodes { author { __typename login } createdAt url } }
        reviews(last: 50) { nodes { author { __typename login } state submittedAt bodyText url commit { oid } } }
        HISTORY
        CONTEXTS
      }
    }
  }
}
"""
FOLLOW_UPS = {
    "THREADS": (
        """reviewThreads(first: 100, after: $cursor) { pageInfo { hasNextPage endCursor } nodes {
          isResolved
          comments(first: 1) { nodes { url author { login } } }
          latest: comments(last: 1) { nodes { author { __typename login } createdAt url } }
        } }""",
        ("reviewThreads",),
    ),
    "HISTORY": (
        """history: commits(first: 100, after: $cursor) {
          pageInfo { hasNextPage endCursor } nodes { commit { message } }
        }""",
        ("history",),
    ),
    "CONTEXTS": (
        """commits(last: 1) { nodes { commit { oid committedDate statusCheckRollup {
          contexts(first: 100, after: $cursor) { pageInfo { hasNextPage endCursor } nodes {
            __typename
            ... on CheckRun { name status conclusion detailsUrl }
            ... on StatusContext { context state targetUrl }
          } }
        } } } }""",
        ("commits", "nodes", 0, "commit", "statusCheckRollup", "contexts"),
    ),
}
FOLLOW_UP_QUERY = "query($id: ID!, $cursor: String) { node(id: $id) { ... on PullRequest { SELECTION } } }"
for _token, (_selection, _path) in FOLLOW_UPS.items():
    SEARCH_QUERY = SEARCH_QUERY.replace(_token, _selection.replace(", after: $cursor", ""))
RATE_LIMIT_MARKERS = ("rate limit", "rate_limited", "abuse detection")

CHECK_RUN_CONCLUSIONS = {
    "SUCCESS": CheckState.SUCCESS,
    "FAILURE": CheckState.FAILURE,
    "TIMED_OUT": CheckState.FAILURE,
    "STARTUP_FAILURE": CheckState.FAILURE,
    "ACTION_REQUIRED": CheckState.FAILURE,
    "CANCELLED": CheckState.CANCELLED,
    "NEUTRAL": CheckState.NEUTRAL,
    "SKIPPED": CheckState.SKIPPED,
    "STALE": CheckState.NEUTRAL,
}
STATUS_STATES = {
    "SUCCESS": CheckState.SUCCESS,
    "FAILURE": CheckState.FAILURE,
    "ERROR": CheckState.ERROR,
    "PENDING": CheckState.PENDING,
    "EXPECTED": CheckState.PENDING,
}
REVIEW_STATES = {"APPROVED": ReviewerState.APPROVED, "CHANGES_REQUESTED": ReviewerState.CHANGES}
REPLY_REVIEW_STATES = {"COMMENTED", "CHANGES_REQUESTED"}
ADD_COMMENT = """
mutation($subject: ID!, $body: String!) {
  addComment(input: { subjectId: $subject, body: $body }) { commentEdge { node { url } } }
}
"""
COMPARE_BATCH = 25


class GitHubError(RuntimeError):
    pass


class RateLimitError(GitHubError):
    pass


def is_rate_limit(message: str | None) -> bool:
    text = (message or "").lower()
    return any(marker in text for marker in RATE_LIMIT_MARKERS)


def _error(message: str) -> GitHubError:
    return RateLimitError(message) if is_rate_limit(message) else GitHubError(message)


def _connection(node: Any, path: Sequence[str | int]) -> dict[str, Any] | None:
    for key in path:
        if isinstance(key, int):
            node = node[key] if isinstance(node, list) and len(node) > key else None
        else:
            node = node.get(key) if isinstance(node, dict) else None
        if node is None:
            return None
    return node


class PullRequestSource(Protocol):
    def pull_requests(self, query: str, role: Role) -> list[PullRequest]: ...

    def final_states(self, ids: Sequence[str]) -> dict[str, str]: ...

    def behind_by(self, prs: Sequence[PullRequest]) -> dict[str, int]: ...

    def add_comment(self, pr_id: str, body: str) -> str: ...

    def set_ignore_marker(self, repo: str, number: int, sha: str, checks: Sequence[str]) -> None: ...


class GitHubClient:
    def __init__(self, executable: str = "gh", timeout: int = 120):
        self.executable = executable
        self.timeout = timeout
        self._login: str | None = None

    def _api(self, *args: str) -> subprocess.CompletedProcess[str]:
        if not shutil.which(self.executable):
            raise GitHubError(f"GitHub CLI '{self.executable}' not found in PATH")
        try:
            return subprocess.run(
                [self.executable, "api", *args], capture_output=True, text=True, timeout=self.timeout, check=False
            )
        except subprocess.TimeoutExpired as exc:
            raise GitHubError(f"gh timed out after {self.timeout}s") from exc

    def tags(self, repo: str) -> list[str]:
        result = self._api(f"repos/{repo}/tags?per_page=100", "--jq", ".[].name")
        if result.returncode:
            raise _error(result.stderr.strip() or f"gh exited with {result.returncode}")
        return result.stdout.split()

    def graphql(self, query: str, variables: dict[str, str] | None = None, *, allow_partial: bool = False) -> dict:
        args = ["graphql", "-f", f"query={query}"]
        for key, value in (variables or {}).items():
            args += ["-f", f"{key}={value}"]
        result = self._api(*args)
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError:
            raise _error(result.stderr.strip() or f"gh exited with {result.returncode}") from None
        data, errors = payload.get("data"), payload.get("errors") or []
        if any(error.get("type") == "RATE_LIMITED" for error in errors):
            raise RateLimitError("; ".join(error.get("message", "rate limited") for error in errors))
        if errors and not (allow_partial and data):
            raise _error("; ".join(error.get("message", "unknown error") for error in errors))
        if data is None:
            raise _error(result.stderr.strip() or "GitHub returned no data")
        return data

    def pull_requests(self, query: str, role: Role) -> list[PullRequest]:
        prs: list[PullRequest] = []
        cursor = None
        while True:
            variables = {"q": query} | ({"cursor": cursor} if cursor else {})
            data = self.graphql(SEARCH_QUERY, variables)
            viewer = data["viewer"]["login"]
            page = data["search"]
            nodes = [node for node in page["nodes"] if node and node.get("id")]
            prs += [parse_pull_request(self.complete(node), role, viewer) for node in nodes]
            if not page["pageInfo"]["hasNextPage"]:
                return prs
            cursor = page["pageInfo"]["endCursor"]

    def complete(self, node: dict[str, Any]) -> dict[str, Any]:
        for selection, path in FOLLOW_UPS.values():
            connection = _connection(node, path)
            while connection and connection["pageInfo"]["hasNextPage"]:
                variables = {"id": node["id"], "cursor": connection["pageInfo"]["endCursor"]}
                data = self.graphql(FOLLOW_UP_QUERY.replace("SELECTION", selection), variables)
                more = _connection(data.get("node"), path)
                if more is None:
                    break
                connection["nodes"] += more["nodes"]
                connection["pageInfo"] = more["pageInfo"]
        return node

    def final_states(self, ids: Sequence[str]) -> dict[str, str]:
        if not ids:
            return {}
        ids_literal = json.dumps(list(ids))
        query = f"query {{ nodes(ids: {ids_literal}) {{ ... on PullRequest {{ id state }} }} }}"
        data = self.graphql(query, allow_partial=True)
        return {node["id"]: node["state"] for node in data["nodes"] if node}

    def behind_by(self, prs: Sequence[PullRequest]) -> dict[str, int]:
        targets = [pr for pr in prs if not pr.is_cross_repo and pr.head_ref and pr.base_ref]
        behind: dict[str, int] = {}
        for start in range(0, len(targets), COMPARE_BATCH):
            batch = targets[start : start + COMPARE_BATCH]
            fields = " ".join(_compare_field(index, pr) for index, pr in enumerate(batch))
            data = self.graphql(f"query {{ {fields} }}", allow_partial=True)
            for index, pr in enumerate(batch):
                compare = ((data.get(f"pr{index}") or {}).get("ref") or {}).get("compare")
                if compare:
                    behind[pr.id] = compare["behindBy"]
        return behind

    def add_comment(self, pr_id: str, body: str) -> str:
        data = self.graphql(ADD_COMMENT, {"subject": pr_id, "body": body})
        return data["addComment"]["commentEdge"]["node"]["url"]

    def _checked(self, *args: str) -> str:
        result = self._api(*args)
        if result.returncode:
            raise _error(result.stderr.strip() or f"gh exited with {result.returncode}")
        return result.stdout

    def set_ignore_marker(self, repo: str, number: int, sha: str, checks: Sequence[str]) -> None:
        path = f"repos/{repo}/pulls/{number}"
        if self._login is None:
            self._login = self._checked("user", "--jq", ".login").strip()
        body = self._checked(path, "--jq", '.body // ""').removesuffix("\n")
        updated = with_marker(body, sha, checks, self._login)
        if updated != body:
            self._checked("-X", "PATCH", path, "-f", f"body={updated}", "--silent")


def _compare_field(index: int, pr: PullRequest) -> str:
    owner, name = pr.repo.split("/", 1)
    ref = json.dumps(f"refs/heads/{pr.base_ref}")
    return (
        f"pr{index}: repository(owner: {json.dumps(owner)}, name: {json.dumps(name)}) "
        f"{{ ref(qualifiedName: {ref}) {{ compare(headRef: {json.dumps(pr.head_ref)}) {{ behindBy }} }} }}"
    )


def _reviewer_name(reviewer: dict | None) -> str | None:
    reviewer = reviewer or {}
    return reviewer.get("login") or reviewer.get("slug")


def parse_check(node: dict[str, Any]) -> Check | None:
    kind = node.get("__typename")
    if kind == "CheckRun":
        if node["status"] != "COMPLETED":
            return Check(node["name"], CheckState.PENDING, node.get("detailsUrl"))
        return Check(
            node["name"],
            CHECK_RUN_CONCLUSIONS.get(node.get("conclusion") or "", CheckState.NEUTRAL),
            node.get("detailsUrl"),
        )
    if kind == "StatusContext":
        return Check(node["context"], STATUS_STATES.get(node["state"], CheckState.PENDING), node.get("targetUrl"))
    return None


def parse_checks(node: dict[str, Any]) -> tuple[Check, ...]:
    commits = node["commits"]["nodes"]
    rollup = (commits[0]["commit"].get("statusCheckRollup") or {}) if commits else {}
    checks: dict[str, Check] = {}
    for context in (rollup.get("contexts") or {}).get("nodes", []):
        if context and (check := parse_check(context)):
            checks[check.name] = check
    return tuple(sorted(checks.values(), key=lambda check: check.name))


def review_request_times(node: dict[str, Any]) -> dict[str, str]:
    times: dict[str, str] = {}
    for event in node["timelineItems"]["nodes"]:
        if event and (name := _reviewer_name(event.get("requestedReviewer"))):
            times[name] = event["createdAt"]
    return times


def parse_reviewers(node: dict[str, Any], requested_at: dict[str, str]) -> tuple[Reviewer, ...]:
    reviewers: dict[str, Reviewer] = {}
    for review in node["latestOpinionatedReviews"]["nodes"]:
        login = (review.get("author") or {}).get("login")
        state = REVIEW_STATES.get(review["state"])
        if login and state:
            reviewers[login] = Reviewer(login, state)
    for request in node["reviewRequests"]["nodes"]:
        requested = request.get("requestedReviewer") or {}
        if name := _reviewer_name(requested):
            reviewers[name] = Reviewer(name, ReviewerState.REQUESTED, requested_at.get(name), "slug" in requested)
    return tuple(reviewers.values())


def teams_requesting_me(reviewers: tuple[Reviewer, ...], viewer: str) -> tuple[Reviewer, ...]:
    pending = [reviewer for reviewer in reviewers if reviewer.state is ReviewerState.REQUESTED]
    if any(reviewer.login == viewer for reviewer in pending):
        return ()
    return tuple(reviewer for reviewer in pending if reviewer.is_team)


def _person(author: dict[str, Any] | None) -> str | None:
    author = author or {}
    return author.get("login") if author.get("__typename") != "Bot" else None


def awaiting_reply(node: dict[str, Any], viewer: str) -> Reply | None:
    activity: list[tuple[str, str | None, str]] = []
    for comment in node["comments"]["nodes"]:
        activity.append((comment["createdAt"], _person(comment.get("author")), comment["url"]))
    for review in node["reviews"]["nodes"]:
        login = _person(review.get("author"))
        asks = review["state"] in REPLY_REVIEW_STATES and review["bodyText"].strip()
        if review.get("submittedAt") and (login == viewer or asks):
            activity.append((review["submittedAt"], login, review["url"]))
    for thread in node["reviewThreads"]["nodes"]:
        for comment in thread["latest"]["nodes"]:
            login = _person(comment.get("author"))
            if login == viewer or not thread["isResolved"]:
                activity.append((comment["createdAt"], login, comment["url"]))
    commits = node["commits"]["nodes"]
    mine = [at for at, login, _ in activity if login == viewer]
    if commits and commits[0]["commit"].get("committedDate"):
        mine.append(commits[0]["commit"]["committedDate"])
    last_mine = max(mine, default="")
    theirs = [(at, login, url) for at, login, url in activity if login and login != viewer and at > last_mine]
    if not theirs:
        return None
    at, login, url = max(theirs)
    return Reply(login, at, url)


def my_last_review(node: dict[str, Any], viewer: str) -> MyReview | None:
    mine = [
        review
        for review in node["reviews"]["nodes"]
        if _person(review.get("author")) == viewer and review.get("submittedAt") and review.get("commit")
    ]
    if not mine:
        return None
    latest = max(mine, key=lambda review: review["submittedAt"])
    return MyReview(latest["commit"]["oid"], latest["submittedAt"])


def back_to_you(node: dict[str, Any], review: MyReview | None, head_sha: str) -> BackToYou | None:
    if review is None:
        return None
    author = (node.get("author") or {}).get("login")
    replies = [
        (comment["createdAt"], comment["url"])
        for comment in node["comments"]["nodes"]
        if _person(comment.get("author")) == author and comment["createdAt"] > review.at
    ]
    replies += [
        (item["submittedAt"], item["url"])
        for item in node["reviews"]["nodes"]
        if _person(item.get("author")) == author
        and item.get("submittedAt", "") > review.at
        and item["bodyText"].strip()
    ]
    for thread in node["reviewThreads"]["nodes"]:
        replies += [
            (comment["createdAt"], comment["url"])
            for comment in thread["latest"]["nodes"]
            if _person(comment.get("author")) == author and comment["createdAt"] > review.at
        ]
    reply = Reply(author, *max(replies)) if author and replies else None
    commits = bool(head_sha) and head_sha != review.sha
    return BackToYou(commits, reply) if commits or reply else None


def my_threads(node: dict[str, Any], viewer: str) -> MyThreads | None:
    mine = [
        thread
        for thread in node["reviewThreads"]["nodes"]
        if thread["comments"]["nodes"] and (thread["comments"]["nodes"][0].get("author") or {}).get("login") == viewer
    ]
    if not mine:
        return None
    unresolved = [thread for thread in mine if not thread["isResolved"]]
    answered = [
        thread
        for thread in unresolved
        if thread["latest"]["nodes"] and _person(thread["latest"]["nodes"][0].get("author")) not in (None, viewer)
    ]
    first_open = next((thread["comments"]["nodes"][0]["url"] for thread in answered or unresolved), None)
    return MyThreads(len(mine), len(mine) - len(unresolved), len(answered), first_open)


def parse_pull_request(node: dict[str, Any], role: Role, viewer: str) -> PullRequest:
    commits = node["commits"]["nodes"]
    head_sha = commits[0]["commit"]["oid"] if commits else ""
    review = my_last_review(node, viewer) if role is not Role.AUTHOR else None
    requested_at = review_request_times(node)
    reviewers = parse_reviewers(node, requested_at)
    teams = teams_requesting_me(reviewers, viewer) if role is Role.REVIEWER else ()
    team_requested_at = min((team.requested_at for team in teams if team.requested_at), default=None)
    unresolved = [thread for thread in node["reviewThreads"]["nodes"] if not thread["isResolved"]]
    first_comment = next(
        (thread["comments"]["nodes"][0]["url"] for thread in unresolved if thread["comments"]["nodes"]), None
    )
    return PullRequest(
        id=node["id"],
        role=role,
        repo=node["repository"]["nameWithOwner"],
        number=node["number"],
        title=node["title"],
        url=node["url"],
        author=(node.get("author") or {}).get("login", "ghost"),
        is_draft=node["isDraft"],
        mergeable=node["mergeable"],
        merge_state=node["mergeStateStatus"],
        review_decision=node["reviewDecision"],
        base_ref=node["baseRefName"],
        head_ref=node["headRefName"],
        head_sha=head_sha,
        head_at=(commits[0]["commit"].get("committedDate") or "") if commits else "",
        is_cross_repo=node["isCrossRepository"],
        created_at=node["createdAt"],
        updated_at=node["updatedAt"],
        checks=parse_checks(node),
        reviewers=reviewers,
        unresolved_threads=len(unresolved),
        unresolved_url=first_comment,
        requested_me_at=(requested_at.get(viewer) or team_requested_at) if role is Role.REVIEWER else None,
        requested_teams=tuple(team.login for team in teams),
        tasks=extract_tasks(item["commit"]["message"] for item in node["history"]["nodes"]),
        awaiting_reply=awaiting_reply(node, viewer) if role is Role.AUTHOR else None,
        additions=node["additions"],
        deletions=node["deletions"],
        changed_files=node["changedFiles"],
        my_review=review,
        back_to_you=back_to_you(node, review, head_sha) if role is Role.REVIEWED else None,
        ignore_marker=parse_marker(node.get("body")),
        my_threads=my_threads(node, viewer) if role is not Role.AUTHOR else None,
        requested_changes=role is Role.REVIEWED
        and any(reviewer.login == viewer and reviewer.state is ReviewerState.CHANGES for reviewer in reviewers),
    )
