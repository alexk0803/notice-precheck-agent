"""자동 검증. 개발용 묶음과 재현 묶음을 저장된 응답으로 돌려 구현 계획서 3.2로 채점하고,
틀린 곳을 고칠 역할에게 GitHub로 알린다(#63).

    python -m tools.verify [--out 파일] [--github]

--github는 CI에서만 쓴다. PR이면 PR 댓글 하나를, main push면 역할마다 이슈 하나를 고쳐 쓴다.
가린 묶음(goldset/holdout/)은 읽지 않는다.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from agent import InvalidBundle, LlmClient, check_bundle, load_bundle
from agent.llm import DEFAULT_PROVIDER, PROVIDERS, RecordingNotFound
from eval.score import (
    CAUSE_LABEL,
    BundleScore,
    Cause,
    Folder,
    not_scored,
    report_markdown,
    score_bundle,
)

REPO = Path(__file__).resolve().parent.parent
GOLDSET = REPO / "goldset"
KNOWN_GAPS_PATH = REPO / "tests" / "known-gaps.json"
CONTRIBUTING_PATH = REPO / "CONTRIBUTING.md"
# 읽는 폴더는 이 둘뿐이다. 가린 묶음을 읽으면 검사기가 정답에 맞춰진다(CONTRIBUTING.md "가린 묶음")
FOLDERS: tuple[Folder, ...] = ("dev", "repro")

Role = Literal["A", "B", "C"]
ROLES: tuple[Role, ...] = ("A", "B", "C")
FOLDER_OWNER: dict[Folder, Role] = {"dev": "B", "repro": "A"}
# 틀린 곳마다 고칠 역할. "folder"는 그 묶음 폴더의 담당이다.
# 알려진 틈(tests/known-gaps.json)에 든 묶음은 이 표와 상관없이 B에게 간다
ROUTES: dict[Cause | Literal["extra"], Role | Literal["folder"]] = {
    "no_check": "B",
    "extract_failed": "B",
    "rule_failed": "B",
    "call_failed": "B",
    "recording_missing": "folder",
    "invalid_bundle": "folder",
    "extra": "folder",
}
LABELS = {**CAUSE_LABEL, "extra": "추가 지적"}
# 기준 답안을 읽지 못한 묶음의 종류를 정할 때만 쓴다
NO_EXPECTED = {"mismatches": [], "missing": []}

SUMMARY = (
    "`goldset/dev`와 `goldset/repro`를 저장된 응답으로 돌려 구현 계획서 3.2로 채점했다. "
    "검사 없음과 알려진 틈은 알리기만 하고 검사를 실패시키지 않는다."
)
PR_MARKER = "<!-- auto-verify -->"
KEYS_MARKER = re.compile(r"<!-- auto-verify-keys: (\[.*?\]) -->", re.DOTALL)
ROLE_ROW = re.compile(r"^\| ([ABC])\. .*\| `([^`]+)` \|$", re.MULTILINE)


@dataclass(frozen=True)
class Notice:
    """역할에게 알릴 틀린 곳 하나."""

    role: Role
    bundle_id: str
    label: Cause | Literal["extra"]
    refs: tuple[str, ...]
    # 알려진 틈이면 그 이슈 번호
    gap_issue: int | None = None

    @property
    def key(self) -> str:
        """이슈에 숨겨 두고 다음 실행과 비교하는 문자열. 글로도 읽힌다."""
        where = f" · {' ↔ '.join(self.refs)}" if self.refs else ""
        return f"{self.bundle_id} · {LABELS[self.label]}{where}"


class Replay(LlmClient):
    """저장된 응답을 재생하고, 없어서 못 찾은 호출을 남긴다."""

    def __init__(self, responses_dir: Path, provider: str = DEFAULT_PROVIDER):
        super().__init__(
            "recorded", responses_dir, False, provider, PROVIDERS[provider]
        )
        self.not_found: list[str] = []

    def extract(self, instruction, text):
        try:
            return super().extract(instruction, text)
        except RecordingNotFound as error:
            self.not_found.append(str(error))
            raise


def bundle_paths(goldset: Path = GOLDSET) -> list[tuple[Folder, Path]]:
    """읽을 묶음 파일. FOLDERS 밖, 특히 holdout/은 열지 않는다."""
    found = []
    for folder in FOLDERS:
        if folder == "holdout":
            raise RuntimeError("자동 검증은 가린 묶음을 읽지 않는다")
        for path in sorted((goldset / folder).glob("*.json")):
            if not path.name.endswith(".expected.json"):
                found.append((folder, path))
    return found


def score_path(
    folder: Folder, path: Path, provider: str = DEFAULT_PROVIDER
) -> BundleScore:
    """묶음 하나를 저장된 응답으로 돌려 채점한다. 응답은 provider 모델의 것을 쓴다(기본은 평가 모델)."""
    bundle_id = path.stem
    try:
        expected = json.loads(
            path.with_name(f"{bundle_id}.expected.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError) as error:
        detail = f"기준 답안을 읽을 수 없음: {error}"
        return not_scored(folder, bundle_id, NO_EXPECTED, "invalid_bundle", detail)
    try:
        bundle = load_bundle(path)
    except InvalidBundle as error:
        return not_scored(folder, bundle_id, expected, "invalid_bundle", str(error))
    llm = Replay(path.parent / "responses", provider)
    report = check_bundle(bundle, llm)
    if llm.not_found:
        detail = f"저장된 응답 없음 {len(llm.not_found)}건"
        return not_scored(folder, bundle_id, expected, "recording_missing", detail)
    return score_bundle(folder, expected, report)


def load_known_gaps(path: Path = KNOWN_GAPS_PATH) -> dict[str, dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def route(scores: list[BundleScore], known_gaps: dict[str, dict]) -> list[Notice]:
    """틀린 곳과 추가 지적을 고칠 역할에게 나눈다."""
    notices = []
    for score in scores:
        gap = known_gaps.get(score.bundle_id)
        found = [(f.cause, f.refs) for f in score.faults]
        found += [("extra", refs) for refs in score.extras]
        for label, refs in found:
            owner = ROUTES[label]
            role = FOLDER_OWNER[score.folder] if owner == "folder" else owner
            if gap:
                role = "B"
            issue = gap["issue"] if gap else None
            notices.append(Notice(role, score.bundle_id, label, refs, issue))
    return notices


def role_logins(contributing: str) -> dict[Role, str]:
    """CONTRIBUTING.md 역할 표의 GitHub 칸에서 역할별 아이디를 읽는다."""
    return dict(ROLE_ROW.findall(contributing))


def notice_line(notice: Notice) -> str:
    gap = f" (알려진 틈 #{notice.gap_issue})" if notice.gap_issue else ""
    return f"- `{notice.key}`{gap}"


def mention(role: Role, logins: dict[Role, str]) -> str:
    """PR 댓글과 요약에서는 부르지 않고 아이디만 보인다. 부르는 것은 main의 역할별 이슈가 바뀔 때다."""
    return f"`{logins[role]}`" if role in logins else f"{role} 역할(GitHub 아이디 없음)"


def render(
    scores: list[BundleScore], notices: list[Notice], logins: dict[Role, str]
) -> str:
    md = [
        "## 자동 검증",
        "",
        SUMMARY,
        "",
        "### 역할별 틀린 곳",
        "",
    ]
    for role in ROLES:
        mine = [n for n in notices if n.role == role]
        if mine:
            md += [
                f"**{role}** {mention(role, logins)}",
                "",
                *map(notice_line, mine),
                "",
            ]
    if not notices:
        md += ["없음", ""]
    md += ["### 보고 표", "", report_markdown(scores)]
    return "\n".join(md)


class GitHub(Protocol):
    """GitHub API. path는 repos/<저장소>/ 아래다. 시험은 같은 모양의 가짜를 넘긴다."""

    def list(self, path: str) -> list[dict]: ...

    def send(self, method: str, path: str, body: dict | None = None) -> dict: ...


class GhError(RuntimeError):
    """gh api 호출이 실패했다."""


@dataclass
class GhCli:
    """gh CLI로 부른다. 인증은 환경 변수 GH_TOKEN이다."""

    repo: str

    def _run(self, args: list[str], body: dict | None):
        if body is not None:
            args = [*args, "--input", "-"]
        done = subprocess.run(
            ["gh", "api", *args],
            input=json.dumps(body).encode() if body is not None else None,
            capture_output=True,
            check=False,
        )
        if done.returncode != 0:
            raise GhError(done.stderr.decode(errors="replace").strip())
        out = done.stdout.decode()
        return json.loads(out) if out.strip() else {}

    def list(self, path: str) -> list[dict]:
        pages = self._run(["--paginate", "--slurp", f"repos/{self.repo}/{path}"], None)
        return [item for page in pages for item in page]

    def send(self, method: str, path: str, body: dict | None = None) -> dict:
        return self._run(["--method", method, f"repos/{self.repo}/{path}"], body)


def upsert_pr_comment(gh: GitHub, number: int, markdown: str):
    """PR에 자동 검증 댓글을 하나만 둔다. 있으면 고쳐 쓴다."""
    body = f"{PR_MARKER}\n{markdown}"
    comments = gh.list(f"issues/{number}/comments?per_page=100")
    mine = next((c for c in comments if c["body"].startswith(PR_MARKER)), None)
    if mine is None:
        gh.send("POST", f"issues/{number}/comments", {"body": body})
    elif mine["body"] != body:
        gh.send("PATCH", f"issues/comments/{mine['id']}", {"body": body})


def issue_title(role: Role) -> str:
    return f"[자동 검증] {role} 담당 틀린 곳"


def issue_body(login: str, notices: list[Notice], keys: list[str]) -> str:
    tracked = [n for n in notices if n.gap_issue is None]
    gaps = [n for n in notices if n.gap_issue is not None]
    md = [
        f"@{login} 이 역할이 고칠 곳이다. "
        + "`main`의 자동 검증이 push마다 고쳐 쓰고, 다 고치면 닫는다.",
        "",
        *map(notice_line, tracked),
    ]
    if gaps:
        md += ["", "알려진 틈. 그 이슈에서 다룬다.", "", *map(notice_line, gaps)]
    md += ["", f"<!-- auto-verify-keys: {json.dumps(keys, ensure_ascii=False)} -->"]
    return "\n".join(md)


def keys_in(body: str) -> list[str]:
    found = KEYS_MARKER.search(body or "")
    return json.loads(found.group(1)) if found else []


def bullet_list(keys) -> list[str]:
    return [f"- `{k}`" for k in sorted(keys)]


def sync_issue(gh: GitHub, role: Role, login: str, notices: list[Notice]):
    """역할의 열린 이슈 하나를 지금 틀린 곳에 맞춘다. 몇 번 돌려도 같은 상태가 된다.

    알려진 틈은 따로 이슈가 있어서 새로 생김에 넣지 않고, 그것만으로 이슈를 열지 않는다.
    """
    keys = sorted({n.key for n in notices if n.gap_issue is None})
    title = issue_title(role)
    issues = gh.list(f"issues?state=open&labels={role}&per_page=100")
    # 이슈 목록은 만든 직후 잠깐 늦게 보여서 같은 이슈가 둘 생길 수 있다. 가장 오래된 것만 남긴다
    found = sorted(
        (i for i in issues if i["title"] == title and "pull_request" not in i),
        key=lambda i: i["number"],
    )
    issue = found[0] if found else None
    for duplicate in found[1:]:
        number = duplicate["number"]
        gh.send(
            "POST",
            f"issues/{number}/comments",
            {"body": f"#{issue['number']}와 겹쳐서 닫는다."},
        )
        gh.send(
            "PATCH",
            f"issues/{number}",
            {"state": "closed", "state_reason": "not_planned"},
        )
    if issue is None:
        if keys:
            assignees = [login] if assignable(gh, login) else []
            gh.send(
                "POST",
                "issues",
                {
                    "title": title,
                    "body": issue_body(login, notices, keys),
                    "labels": [role],
                    "assignees": assignees,
                },
            )
        return
    path = f"issues/{issue['number']}"
    before = keys_in(issue["body"])
    if not keys:
        gh.send(
            "POST",
            f"{path}/comments",
            {"body": "\n".join([f"@{login} 모두 고쳐짐.", "", *bullet_list(before)])},
        )
        gh.send("PATCH", path, {"state": "closed", "state_reason": "completed"})
        return
    body = issue_body(login, notices, keys)
    if body != issue["body"]:
        gh.send("PATCH", path, {"body": body})
    added, fixed = set(keys) - set(before), set(before) - set(keys)
    if added or fixed:
        md = [f"@{login} 틀린 곳이 바뀌었다."]
        if added:
            md += ["", "새로 생김", "", *bullet_list(added)]
        if fixed:
            md += ["", "고쳐짐", "", *bullet_list(fixed)]
        gh.send("POST", f"{path}/comments", {"body": "\n".join(md)})


def assignable(gh: GitHub, login: str) -> bool:
    """초대를 수락하지 않은 사람은 담당자로 지정할 수 없다. 그때는 본문의 멘션만 간다."""
    try:
        gh.send("GET", f"assignees/{login}")
    except GhError:
        return False
    return True


def publish(
    gh: GitHub,
    event_name: str,
    event: dict,
    markdown: str,
    notices: list[Notice],
    logins: dict[Role, str],
):
    """PR이면 PR 댓글을, main push면 역할별 이슈를 고쳐 쓴다. 그 밖의 이벤트는 하지 않는다."""
    if event_name == "pull_request":
        upsert_pr_comment(gh, event["pull_request"]["number"], markdown)
    elif event_name == "push" and event.get("ref") == "refs/heads/main":
        for role in ROLES:
            if role in logins:
                mine = [n for n in notices if n.role == role]
                sync_issue(gh, role, logins[role], mine)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, help="보고서를 쓸 파일")
    parser.add_argument(
        "--github",
        action="store_true",
        help="PR 댓글이나 역할별 이슈로 알린다(CI 전용)",
    )
    args = parser.parse_args(argv)

    scores = [score_path(folder, path) for folder, path in bundle_paths()]
    notices = route(scores, load_known_gaps())
    logins = role_logins(CONTRIBUTING_PATH.read_text(encoding="utf-8"))
    markdown = render(scores, notices, logins)

    if args.out:
        args.out.write_text(markdown, encoding="utf-8", newline="\n")
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8", newline="\n") as file:
            file.write(markdown)
    if not args.out and not summary:
        sys.stdout.buffer.write(markdown.encode("utf-8"))
    if args.github:
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text("utf-8"))
        gh = GhCli(os.environ["GITHUB_REPOSITORY"])
        publish(gh, os.environ["GITHUB_EVENT_NAME"], event, markdown, notices, logins)


if __name__ == "__main__":
    main()
