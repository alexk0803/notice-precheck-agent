"""출고 전 검수 화면을 검증용으로 띄우고, 점검하고, 장면을 돌리고, 끈다. 묶음 하나를 CLI로도 검수한다.

    python .claude/skills/verify-precheck/scripts/app.py launch --port 8610 [--mode fake] [--fake timeout] [--env 이름=값 ...]
    python .claude/skills/verify-precheck/scripts/app.py doctor --port 8610
    python .claude/skills/verify-precheck/scripts/app.py drive --port 8610 [장면 ...]
    python .claude/skills/verify-precheck/scripts/app.py cli goldset/dev/dev-ko-winter-sale.json [--mode fake]
    python .claude/skills/verify-precheck/scripts/app.py stop --port 8610

requirements.txt를 깐 Python으로 저장소 맨 위에서 돌린다. 띄운 앱의 상태는 .verify/run/<포트>.json에,
증거는 .verify/evidence/<실행 id>/에 둔다. 앱의 검수 기록(app/review_log.py)도 그 안의 review-log/에 쓰게 한다.
stop은 앱을 끄고 상태만 지우며 증거는 남긴다.
"""

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
VERIFY = REPO / ".verify"
RUN_DIR = VERIFY / "run"
EVIDENCE_DIR = VERIFY / "evidence"
# 띄운 뒤 이 파일들이 바뀌면 앱이 옛 코드를 들고 있으므로 다시 띄운다
WATCHED = ("agent/**/*.py", "app/**/*.py", "goldset/dev/**/*.json")
MODE_LABEL = {"recorded": "저장된 응답", "fake": "가짜 실패"}
READY_TIMEOUT = 60
SCENE_DIR = REPO / "tools" / "scenes"
# 장면의 결과를 바꾸는 환경 변수. 띄우는 셸에 남은 값이 새지 않게 지우고, --env로 준 것만 넣는다
SCENE_ENV = (
    "COMPARISON_FILE",
    "LLM_PROVIDER",
    "LLM_BUNDLE_CALLS",
    "LLM_BUNDLE_TOKENS_CLAUDE",
    "LLM_BUNDLE_TOKENS_GROQ",
    "LLM_BUNDLE_SECONDS",
)


def state_path(port: int) -> Path:
    return RUN_DIR / f"{port}.json"


def read_state(port: int) -> dict | None:
    path = state_path(port)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def port_in_use(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def healthy(url: str) -> bool:
    """실행 id가 든 주소로 물어서 ok면 이 실행이 띄운 앱이 그 포트에 있다."""
    try:
        with urllib.request.urlopen(f"{url}/_stcore/health", timeout=2) as reply:
            return reply.read().decode().strip() == "ok"
    except OSError:
        return False


def alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes

        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(
            0x1000, False, pid
        )  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        kernel.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def kill_tree(pid: int):
    """이 실행이 띄운 프로세스와 그 자식만 끈다."""
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False
        )
    else:
        try:
            os.killpg(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass


def changed_since(started: float) -> list[str]:
    paths = (p for pattern in WATCHED for p in REPO.glob(pattern))
    return sorted(
        str(p.relative_to(REPO)) for p in paths if p.stat().st_mtime > started
    )


def git_head() -> str:
    reply = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        check=False,
        cwd=REPO,
        capture_output=True,
        text=True,
    )
    return reply.stdout.strip()


def problems(state: dict) -> list[str]:
    """이 앱을 몰아도 되는지. 빈 목록이면 된다."""
    found = []
    if not alive(state["pid"]):
        found.append(f"프로세스 {state['pid']}가 없다")
    if not healthy(state["url"]):
        found.append(
            f"{state['url']}이 응답하지 않는다(다른 앱이 포트를 차지했거나 꺼짐)"
        )
    if changed := changed_since(state["started_at"]):
        found.append(
            "띄운 뒤 코드나 묶음이 바뀌었다. stop 후 다시 launch: "
            + ", ".join(changed[:5])
        )
    return found


def env_pairs(pairs: list[str]) -> dict[str, str]:
    """--env의 "이름=값"들. 이름이 없거나 =가 없으면 거부한다."""
    found = {}
    for pair in pairs:
        name, sep, value = pair.partition("=")
        if not sep or not name.strip():
            raise SystemExit(f"--env는 이름=값이다: {pair}")
        found[name.strip()] = value
    return found


def scene_needs(name: str) -> tuple[str, dict]:
    """장면이 바라는 앱의 호출 방식과 환경 변수(장면 파일의 mode와 env)."""
    path = Path(name)
    path = path if path.suffix == ".json" else SCENE_DIR / f"{name}.json"
    scene = json.loads(path.read_text(encoding="utf-8"))
    return scene["mode"], scene.get("env", {})


def mismatched(state: dict, scenes: list[str]) -> list[str]:
    """띄운 앱과 호출 방식이나 환경 변수가 다른 장면. 그런 앱에서 돌리면 헛돈다."""
    found = []
    for name in scenes:
        mode, env = scene_needs(name)
        if mode != state["mode"]:
            found.append(f"{name}: mode {mode}인 앱에서 돈다(이 앱은 {state['mode']})")
        elif env != state.get("env", {}):
            given = " ".join(f"--env {k}={v}" for k, v in env.items())
            found.append(
                f"{name}: launch {given}로 띄운 앱에서 돈다"
                if env
                else f"{name}: launch에 --env를 주지 않은 앱에서 돈다"
            )
    return found


def scenes_for(state: dict) -> list[str]:
    """장면 이름 없이 drive할 때 돌릴 장면. 띄운 앱과 호출 방식과 환경 변수가 같은 것만 고른다."""
    wanted = (state["mode"], state.get("env", {}))
    names = sorted(p.stem for p in SCENE_DIR.glob("*.json"))
    return [n for n in names if scene_needs(n) == wanted]


def shoot(state: dict, scenes: list[str], out: Path) -> int:
    command = [
        sys.executable,
        str(REPO / "tools" / "shoot_flow.py"),
        state["url"],
        str(out),
        "--debug-port",
        str(state["port"] + 1000),
    ]
    for scene in scenes:
        command += ["--scene", scene]
    return subprocess.run(command, cwd=REPO, check=False).returncode


def launch(args) -> int:
    if (state := read_state(args.port)) and alive(state["pid"]):
        print(
            f"이미 이 포트에 검증용 앱이 있다({state['url']}). doctor로 보거나 stop으로 끈다"
        )
        return 1
    if port_in_use(args.port):
        print(f"다른 프로그램이 {args.port} 포트를 쓴다. 다른 --port를 고른다")
        return 1
    extra = env_pairs(args.env)
    run_id = time.strftime("%Y%m%d-%H%M%S") + f"-{args.port}"
    evidence = EVIDENCE_DIR / run_id
    evidence.mkdir(parents=True)
    url = f"http://127.0.0.1:{args.port}/verify-{run_id}"
    review_log = evidence / "review-log"
    env = {k: v for k, v in os.environ.items() if k not in SCENE_ENV}
    env |= extra | {
        "LLM_MODE": args.mode,
        "LLM_FAKE": args.fake,
        # 처리와 해제가 남기는 검수 기록을 저장소 맨 위 review-log/가 아니라 이 실행의 증거에 둔다
        "REVIEW_LOG_DIR": str(review_log),
    }
    command = [
        sys.executable, "-m", "streamlit", "run", "app/streamlit_app.py",
        "--server.headless", "true",
        "--server.address", "127.0.0.1",
        "--server.port", str(args.port),
        "--server.baseUrlPath", f"verify-{run_id}",
        "--server.fileWatcherType", "none",
        "--browser.gatherUsageStats", "false",
    ]  # fmt: skip
    started = time.time()
    with open(evidence / "server.log", "w", encoding="utf-8") as log:
        detach = (
            {
                "creationflags": subprocess.CREATE_NEW_PROCESS_GROUP
                | subprocess.DETACHED_PROCESS
            }
            if os.name == "nt"
            else {"start_new_session": True}
        )
        process = subprocess.Popen(
            command, cwd=REPO, env=env, stdout=log, stderr=subprocess.STDOUT, **detach
        )
    state = {
        "pid": process.pid,
        "port": args.port,
        "url": url,
        "mode": args.mode,
        "fake": args.fake if args.mode == "fake" else None,
        "env": extra,
        "run_id": run_id,
        "evidence": str(evidence.relative_to(REPO)),
        "review_log": str(review_log.relative_to(REPO)),
        "commit": git_head(),
        "started_at": started,
    }
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    state_path(args.port).write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    deadline = time.monotonic() + READY_TIMEOUT
    while not healthy(url):
        if not alive(process.pid) or time.monotonic() > deadline:
            print("앱이 뜨지 않았다. 로그: " + state["evidence"] + "/server.log")
            stop_instance(state)
            return 1
        time.sleep(0.5)
    # 응답만으로는 모른다. 첫 화면이 그려지고 호출 방식 표시가 맞아야 쓸 수 있는 상태다
    first = evidence / "launch"
    if shoot(state, ["first-screen"], first) != 0 or MODE_LABEL[args.mode] not in (
        first / "first-screen-1-first.txt"
    ).read_text(encoding="utf-8"):
        print(
            "첫 화면을 그리지 못했거나 호출 방식이 다르다. 증거: "
            + str(first.relative_to(REPO))
        )
        stop_instance(state)
        return 1
    given = "".join(f", {k}={v}" for k, v in extra.items())
    print(f"준비됨: {url} (LLM_MODE={args.mode}{given}, 커밋 {state['commit']})")
    print(f"증거 폴더: {state['evidence']}")
    print(f"검수 기록: {Path(state['review_log']) / '<KST 날짜>.jsonl'}")
    return 0


def doctor(args) -> int:
    state = read_state(args.port)
    if state is None:
        print(f"{args.port} 포트에 이 스킬로 띄운 앱이 없다. launch부터 한다")
        return 1
    print(
        f"주소 {state['url']}, LLM_MODE={state['mode']}, 띄운 커밋 {state['commit']}, 지금 커밋 {git_head()}"
    )
    if state.get("env"):
        print("환경 변수: " + ", ".join(f"{k}={v}" for k, v in state["env"].items()))
    print(f"증거 폴더: {state['evidence']}")
    if found := problems(state):
        for line in found:
            print("문제: " + line)
        return 1
    print("ok: 몰아도 된다")
    return 0


def drive(args) -> int:
    state = read_state(args.port)
    if state is None or problems(state):
        print("doctor가 문제를 낸다. doctor부터 본다")
        return 1
    if wrong := mismatched(state, args.scene):
        for line in wrong:
            print("다른 앱의 장면: " + line)
        return 1
    # 이름이 없으면 이 앱에서 도는 장면만 고른다. 하네스에 빈 목록을 넘기면 보통 recorded 장면을 모두 돌린다
    scenes = args.scene or scenes_for(state)
    if not scenes:
        given = "".join(f" --env {k}={v}" for k, v in state.get("env", {}).items())
        print(
            f"이 앱에 맞는 장면이 없다(mode {state['mode']}{given}). 장면 이름을 준다"
        )
        return 1
    return shoot(state, scenes, REPO / state["evidence"] / "scenes")


def cli(args) -> int:
    bundle = Path(args.bundle).resolve()
    if (REPO / "goldset" / "holdout") in bundle.parents:
        print(
            "가린 묶음(goldset/holdout/)은 평가 스크립트만 읽는다. 개발용 묶음을 쓴다"
        )
        return 2
    out = (
        Path(args.out)
        if args.out
        else EVIDENCE_DIR / ("cli-" + time.strftime("%Y%m%d-%H%M%S"))
    )
    out.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "LLM_MODE": args.mode,
        "LLM_FAKE": args.fake,
        "PYTHONIOENCODING": "utf-8",
    }
    command = [sys.executable, "-m", "agent", str(bundle)]
    reply = subprocess.run(
        command,
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    stem = Path(args.bundle).stem
    # 리포트는 검수가 끝났을 때만 남긴다. 실패하면 빈 파일이 리포트처럼 보이므로 .log만 둔다
    if reply.returncode == 0 and reply.stdout.strip():
        (out / f"{stem}.json").write_text(reply.stdout, encoding="utf-8")
    (out / f"{stem}.log").write_text(
        f"명령: LLM_MODE={args.mode} {' '.join(command[1:])}\n종료 코드: {reply.returncode}\n"
        f"--- stderr ---\n{reply.stderr}",
        encoding="utf-8",
    )
    print(
        f"종료 코드 {reply.returncode}, 증거: {out.relative_to(REPO) if out.is_relative_to(REPO) else out}"
    )
    if reply.returncode == 0:
        report = json.loads(reply.stdout)
        print(f"판정 {report['verdict']}, 호출 {report['llm']['calls']}번")
        for f in report["findings"]:
            print(f"  {f['status']}@{f['stage']} {f['check']}: {f['reason']}")
    else:
        print(reply.stderr.strip().splitlines()[-1] if reply.stderr.strip() else "")
    return reply.returncode


def stop_instance(state: dict):
    kill_tree(state["pid"])
    deadline = time.monotonic() + 10
    while healthy(state["url"]) and time.monotonic() < deadline:
        time.sleep(0.3)
    state_path(state["port"]).unlink(missing_ok=True)


def stop(args) -> int:
    state = read_state(args.port)
    if state is None:
        print(f"{args.port} 포트에 이 스킬로 띄운 앱이 없다. 끌 것이 없다")
        return 0
    stop_instance(state)
    if healthy(state["url"]):
        print(f"끄지 못했다: 프로세스 {state['pid']}")
        return 1
    print(f"껐다. 증거는 남겼다: {state['evidence']}")
    return 0


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    def with_mode(sub):
        sub.add_argument("--mode", choices=list(MODE_LABEL), default="recorded")
        sub.add_argument(
            "--fake", choices=["error", "timeout", "broken_json"], default="error"
        )

    sub = commands.add_parser("launch", help="앱을 띄우고 첫 화면까지 확인한다")
    sub.add_argument("--port", type=int, required=True)
    with_mode(sub)
    sub.add_argument(
        "--env",
        action="append",
        default=[],
        metavar="이름=값",
        help="앱에 줄 환경 변수. 장면 파일의 env와 같게 준다. 예: --env LLM_BUNDLE_CALLS=0",
    )
    sub = commands.add_parser("doctor", help="띄운 앱을 몰아도 되는지 본다(읽기만)")
    sub.add_argument("--port", type=int, required=True)
    sub = commands.add_parser("drive", help="장면을 돌려 캡처와 화면 글자를 남긴다")
    sub.add_argument("--port", type=int, required=True)
    sub.add_argument(
        "scene",
        nargs="*",
        help="tools/scenes/의 장면 이름. 없으면 이 앱의 mode와 env에 맞는 장면 모두",
    )
    sub = commands.add_parser(
        "cli", help="묶음 하나를 CLI로 검수하고 리포트 JSON을 남긴다"
    )
    sub.add_argument("bundle")
    sub.add_argument("--out", help="증거 폴더. 없으면 .verify/evidence/cli-<시각>/")
    with_mode(sub)
    sub = commands.add_parser("stop", help="이 스킬로 띄운 앱을 끈다. 증거는 남긴다")
    sub.add_argument("--port", type=int, required=True)

    args = parser.parse_args(argv)
    return {
        "launch": launch,
        "doctor": doctor,
        "drive": drive,
        "cli": cli,
        "stop": stop,
    }[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
