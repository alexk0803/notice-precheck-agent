"""자동 검증(tools/verify.py). 가린 묶음을 읽지 않는지, 누구에게 알리는지, GitHub에 무엇을 남기는지 본다.

GitHub는 부르지 않고, 같은 모양의 가짜가 받은 요청과 남은 상태를 본다.
"""

import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from eval.score import Fault, not_scored
from tools import verify
from tools.verify import (
    CONTRIBUTING_PATH,
    GhError,
    Notice,
    bundle_paths,
    keys_in,
    publish,
    role_logins,
    route,
)

DEV = Path(__file__).resolve().parent.parent / "goldset" / "dev"
LOGINS = {"A": "a-login", "B": "b-login", "C": "c-login"}


def test_contributing_names_a_login_for_every_role():
    logins = role_logins(CONTRIBUTING_PATH.read_text(encoding="utf-8"))
    assert set(logins) == {"A", "B", "C"}
    assert all(logins.values())


def copy_bundle(folder: Path, stem="dev-sale-popeye"):
    folder.mkdir(parents=True)
    for name in (f"{stem}.json", f"{stem}.expected.json"):
        shutil.copy(DEV / name, folder / name)


def test_collects_dev_and_repro_but_never_holdout(tmp_path):
    for folder in ("dev", "repro", "holdout"):
        copy_bundle(tmp_path / folder)
    found = bundle_paths(tmp_path)
    assert [(folder, p.parent.name) for folder, p in found] == [
        ("dev", "dev"),
        ("repro", "repro"),
    ]


def test_refuses_to_read_holdout_even_if_listed(tmp_path, monkeypatch):
    monkeypatch.setattr(verify, "FOLDERS", ("dev", "holdout"))
    with pytest.raises(RuntimeError):
        bundle_paths(tmp_path)


def test_missing_recording_and_broken_bundle_are_not_scored(tmp_path):
    copy_bundle(tmp_path / "repro")
    score = verify.score_path("repro", tmp_path / "repro" / "dev-sale-popeye.json")
    assert not score.as_expected
    assert [f.cause for f in score.faults] == ["recording_missing"]

    broken = tmp_path / "repro" / "dev-sale-popeye.json"
    broken.write_text("{", encoding="utf-8")
    score = verify.score_path("repro", broken)
    assert [f.cause for f in score.faults] == ["invalid_bundle"]


def expected(mismatches=(), missing=()):
    return {"mismatches": list(mismatches), "missing": list(missing)}


def released(folder, bundle_id, faults):
    """기준대로가 아닌 채점 결과. 원인과 ref만 쓴다."""
    score = not_scored(folder, bundle_id, expected(), "invalid_bundle", "")
    return replace(score, faults=faults)


def test_routes_agent_causes_to_b_and_data_causes_to_folder_owner():
    refs = ("notice[x].discount_pct", "event_settings[x].discount_pct")
    scores = [
        released(
            "repro", "r1", (Fault("extract_failed", refs), Fault("no_check", refs))
        ),
        released("repro", "r2", (Fault("recording_missing", ()),)),
        released("dev", "d1", (Fault("invalid_bundle", ()),)),
    ]
    notices = route(scores, {})
    assert [(n.bundle_id, n.label, n.role) for n in notices] == [
        ("r1", "extract_failed", "B"),
        ("r1", "no_check", "B"),
        ("r2", "recording_missing", "A"),
        ("d1", "invalid_bundle", "B"),
    ]


def test_routes_extra_finding_to_folder_owner():
    score = replace(released("repro", "r1", ()), extras=(("notice[y].tag",),))
    [notice] = route([score], {})
    assert (notice.label, notice.role) == ("extra", "A")


def test_known_gap_goes_to_b_with_its_issue():
    score = released("repro", "r1", (Fault("recording_missing", ()),))
    [notice] = route([score], {"r1": {"reason": "틈", "issue": 61}})
    assert (notice.role, notice.gap_issue) == ("B", 61)


class FakeGitHub:
    """GitHub의 이슈와 댓글을 메모리에 두고, 받은 쓰기 요청을 남긴다."""

    def __init__(self, assignable=("a-login", "b-login")):
        self.issues: dict[int, dict] = {}
        self.comments: dict[int, list[dict]] = {}
        self.writes: list[tuple[str, str]] = []
        self.assignable = assignable
        self.next_id = 100

    def list(self, path):
        base, _, query = path.partition("?")
        if base == "issues":
            label = dict(p.split("=") for p in query.split("&"))["labels"]
            return [
                i
                for i in self.issues.values()
                if i["state"] == "open" and label in i["labels"]
            ]
        number = int(base.split("/")[1])
        return list(self.comments.get(number, []))

    def send(self, method, path, body=None):
        if method == "GET":
            if path.removeprefix("assignees/") not in self.assignable:
                raise GhError("404")
            return {}
        self.writes.append((method, path))
        self.next_id += 1
        parts = path.split("/")
        if path == "issues":
            issue = {**body, "number": self.next_id, "state": "open"}
            self.issues[self.next_id] = issue
            return issue
        if parts[:2] == ["issues", "comments"]:
            for comments in self.comments.values():
                for comment in comments:
                    if comment["id"] == int(parts[2]):
                        comment.update(body)
            return {}
        number = int(parts[1])
        if parts[2:] == ["comments"]:
            comment = {"id": self.next_id, **body}
            self.comments.setdefault(number, []).append(comment)
            return comment
        self.issues[number].update(body)
        return self.issues[number]


PR_EVENT = ("pull_request", {"pull_request": {"number": 7}})
PUSH_EVENT = ("push", {"ref": "refs/heads/main"})


def notice(bundle_id, role="B", gap_issue=None):
    return Notice(role, bundle_id, "no_check", ("notice[x].tag",), gap_issue)


def push(gh, notices):
    publish(gh, *PUSH_EVENT, "보고서", notices, LOGINS)


def test_pr_comment_is_created_once_then_edited():
    gh = FakeGitHub()
    publish(gh, *PR_EVENT, "첫 보고서", [], LOGINS)
    publish(gh, *PR_EVENT, "둘째 보고서", [], LOGINS)
    publish(gh, *PR_EVENT, "둘째 보고서", [], LOGINS)
    assert [m for m, _ in gh.writes] == ["POST", "PATCH"]
    [comment] = gh.comments[7]
    assert comment["body"].endswith("둘째 보고서")


def test_push_opens_one_issue_per_role_with_failures():
    gh = FakeGitHub()
    push(gh, [notice("d1"), notice("r1", role="A")])
    issues = sorted(gh.issues.values(), key=lambda i: i["labels"])
    assert [(i["title"], i["labels"], i["assignees"]) for i in issues] == [
        ("[자동 검증] A 담당 틀린 곳", ["A"], ["a-login"]),
        ("[자동 검증] B 담당 틀린 곳", ["B"], ["b-login"]),
    ]
    assert "@b-login" in issues[1]["body"]
    assert keys_in(issues[1]["body"]) == [notice("d1").key]


def test_issue_for_unassignable_login_still_mentions_it():
    gh = FakeGitHub()
    push(gh, [notice("d1", role="C")])
    [issue] = gh.issues.values()
    assert issue["assignees"] == []
    assert "@c-login" in issue["body"]


def test_duplicate_issues_converge_to_the_oldest():
    gh = FakeGitHub()
    push(gh, [notice("d1")])
    [oldest] = gh.issues
    duplicate = {**gh.issues[oldest], "number": oldest + 50}
    gh.issues[oldest + 50] = duplicate
    push(gh, [notice("d1")])
    assert gh.issues[oldest]["state"] == "open"
    assert duplicate["state"] == "closed"
    gh.writes.clear()
    push(gh, [notice("d1")])
    assert gh.writes == []


def test_same_failures_add_no_comment():
    gh = FakeGitHub()
    push(gh, [notice("d1")])
    gh.writes.clear()
    push(gh, [notice("d1")])
    assert gh.writes == []


def test_changed_failures_mention_new_and_fixed():
    gh = FakeGitHub()
    push(gh, [notice("d1")])
    push(gh, [notice("d2")])
    [issue] = gh.issues.values()
    [comment] = gh.comments[issue["number"]]
    assert "@b-login" in comment["body"]
    new, fixed = comment["body"].split("고쳐짐")
    assert notice("d2").key in new and notice("d1").key in fixed
    assert keys_in(issue["body"]) == [notice("d2").key]


def test_known_gap_alone_opens_no_issue_and_is_never_new():
    gh = FakeGitHub()
    push(gh, [notice("gap", gap_issue=61)])
    assert gh.issues == {}

    push(gh, [notice("d1")])
    push(gh, [notice("d1"), notice("gap", gap_issue=61)])
    [issue] = gh.issues.values()
    assert gh.comments.get(issue["number"]) is None
    assert "#61" in issue["body"]


def test_issue_closes_when_role_has_no_failures():
    gh = FakeGitHub()
    push(gh, [notice("d1")])
    push(gh, [])
    [issue] = gh.issues.values()
    assert issue["state"] == "closed"
    [comment] = gh.comments[issue["number"]]
    assert "고쳐짐" in comment["body"] and notice("d1").key in comment["body"]

    gh.writes.clear()
    push(gh, [])
    assert gh.writes == []


def test_other_events_write_nothing():
    gh = FakeGitHub()
    publish(gh, "push", {"ref": "refs/heads/b/x"}, "보고서", [notice("d1")], LOGINS)
    assert gh.writes == []
