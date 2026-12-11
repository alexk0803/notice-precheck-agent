"""화면 없는 Chrome을 CDP로 움직여 검수 흐름을 따라가며 화면을 캡처한다.

앱은 먼저 따로 띄운다. 이 도구는 앱을 띄우거나 끄지 않는다.

    LLM_MODE=recorded streamlit run app/streamlit_app.py --server.headless true --server.port 8600
    pip install -r requirements.txt
    python tools/shoot_flow.py http://localhost:8600 shots/ [--scene ko-winter-sale] [--chrome 경로]

장면은 tools/scenes/<이름>.json이다. 장면마다 새로 접속해서 처음 화면부터 따라간다.
--scene이 없으면 저장된 응답(recorded)으로 띄운 앱에서 도는 장면을 모두 돌린다.
캡처마다 같은 이름의 .txt에 그때 화면의 글자와 입력 칸 값을 남긴다.
"""

import argparse
import asyncio
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import websockets

WIDTH, HEIGHT = 1280, 1200
# 한 단계가 끝나기를 기다리는 시간(초)
STEP_TIMEOUT = 30
SCENE_DIR = Path(__file__).resolve().parent / "scenes"

# 화면 요소를 찾는 자바스크립트
# 샘플 목록(라디오). 목록 이름 끝의 묶음 id는 `code` 글자다
SAMPLE_LIST = "document.querySelector('.st-key-queue [role=radiogroup]')"
PICKED_SAMPLE = (
    "[...document.querySelectorAll('.st-key-queue input[type=radio]')].find(i => i.checked)"
    "?.closest('label')?.querySelector('code')?.innerText.trim()"
)
# 문구와 설정 칸이 든 근거 보기(접힌 칸)
EVIDENCE = "document.querySelector('.st-key-evidence details, details.st-key-evidence')"
CHECK_BUTTON = (
    "[...document.querySelectorAll('button')].find(b => b.innerText.trim() === '검수')"
)
REPORT_VERDICT = (
    "[...document.querySelectorAll('[data-testid=stAlert]')]"
    ".map(e => e.innerText.trim()).join(' / ')"
)
# 앱이 스크립트를 다시 도는 동안에만 상태 표시가 나온다
APP_IDLE = "!document.querySelector('[data-testid=stStatusWidget]')"
# 앱이 예외를 내면 Streamlit이 그 자리에 오류 상자를 그리고, 그 앞까지 그린 화면은 그대로 둔다
ERROR_BOX = "document.querySelector('[data-testid=stException]')?.innerText"
# 화면의 글자와, innerText에 잡히지 않는 입력 칸 값(고른 샘플, 문구, 설정 값, 사유와 담당자).
# 샘플 목록은 모든 묶음 이름이 화면 글자에 있어서, 고른 것은 "고른 샘플: <묶음 id>" 줄로 따로 적는다.
# 체크 상자는 켜졌으면 true다
PAGE_TEXT = (
    "(() => { const main = document.querySelector('[data-testid=stMain]') || document.body;"
    f" const picked = {PICKED_SAMPLE};"
    " const fields = ['고른 샘플: ' + (picked || ''), ...[...main.querySelectorAll("
    " '[data-testid=stTextArea], [data-testid=stNumberInput],"
    " [data-testid=stTextInput], [data-testid=stCheckbox]')].map(w => {"
    " const f = w.querySelector('input, textarea');"
    " const value = !f ? '' : f.type === 'checkbox' ? f.checked : f.value;"
    " return (w.querySelector('label')?.innerText.trim() || '') + ': ' + value; })];"
    " return main.innerText + '\\n\\n--- 입력 칸 ---\\n' + fields.join('\\n'); })()"
)


def find_chrome(given: str | None) -> str:
    """--chrome이 없으면 Windows, mac, Linux에서 흔히 쓰는 자리를 차례로 본다."""
    if given:
        return given
    windows_roots = (
        os.environ.get(name)
        for name in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")
    )
    candidates = [
        Path(root) / "Google" / "Chrome" / "Application" / "chrome.exe"
        for root in windows_roots
        if root
    ]
    candidates.append(
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    )
    for path in candidates:
        if path.exists():
            return str(path)
    for name in (
        "google-chrome",
        "google-chrome-stable",
        "chromium",
        "chromium-browser",
    ):
        if found := shutil.which(name):
            return found
    sys.exit("Chrome을 찾지 못했다. --chrome으로 실행 파일 경로를 넘긴다")


class Cdp:
    """Chrome 개발자 도구 프로토콜(CDP) 연결 하나."""

    def __init__(self, ws):
        self.ws, self.next_id, self.waiting = ws, 0, {}

    async def reader(self):
        async for raw in self.ws:
            message = json.loads(raw)
            if message.get("id") in self.waiting:
                self.waiting.pop(message["id"]).set_result(message)

    async def send(self, method, **params):
        self.next_id += 1
        future = asyncio.get_running_loop().create_future()
        self.waiting[self.next_id] = future
        request = {"id": self.next_id, "method": method, "params": params}
        await self.ws.send(json.dumps(request))
        message = await asyncio.wait_for(future, STEP_TIMEOUT)
        if "error" in message:
            raise RuntimeError(f"{method}: {message['error']}")
        return message["result"]

    async def js(self, expression):
        result = await self.send(
            "Runtime.evaluate",
            expression=expression,
            returnByValue=True,
            awaitPromise=True,
        )
        return result["result"].get("value")

    async def wait_for(self, expression, what):
        """expression이 참이 되고, 앱이 다시 돌기를 마칠 때까지 기다린다."""
        deadline = time.monotonic() + STEP_TIMEOUT
        settled = 0
        while time.monotonic() < deadline:
            ready = await self.js(f"!!({expression}) && {APP_IDLE}")
            # 상태 표시가 늦게 뜰 수 있어서 세 번 잇달아 조용해야 끝난 것으로 본다
            settled = settled + 1 if ready else 0
            if settled == 3:
                return
            await asyncio.sleep(0.3)
        raise TimeoutError(f"기다리다 시간이 다 됨: {what}")

    async def click(self, element_js):
        box = await self.js(
            f"(() => {{ const e = {element_js}; if (!e) return null;"
            " e.scrollIntoView({block: 'center'});"
            " const r = e.getBoundingClientRect();"
            " return [r.x + r.width / 2, r.y + r.height / 2]; })()"
        )
        if box is None:
            raise LookupError(f"화면에 없음: {element_js}")
        x, y = box
        for kind in ("mousePressed", "mouseReleased"):
            await self.send(
                "Input.dispatchMouseEvent",
                type=kind,
                x=x,
                y=y,
                button="left",
                clickCount=1,
            )

    async def key(self, key, code, vk, modifiers=0):
        for kind in ("rawKeyDown", "keyUp"):
            await self.send(
                "Input.dispatchKeyEvent",
                type=kind,
                key=key,
                code=code,
                windowsVirtualKeyCode=vk,
                modifiers=modifiers,
            )

    async def replace_input(self, element_js, text, submit_modifiers=0):
        """입력 칸을 눌러 전부 고르고 text로 바꾼 뒤 Enter로 앱에 넘긴다."""
        await self.click(element_js)
        await self.key("a", "KeyA", 65, modifiers=2)  # Ctrl+A
        await self.send("Input.insertText", text=text)
        await self.key("Enter", "Enter", 13, modifiers=submit_modifiers)


def widget_input(test_id: str, label: str, tag: str) -> str:
    """이름표에 label이 들어간 위젯의 입력 칸."""
    return (
        f"[...document.querySelectorAll('[data-testid={test_id}]')]"
        f".find(e => e.innerText.includes({json.dumps(label)}))?.querySelector('{tag}')"
    )


async def pick(cdp: Cdp, bundle_id: str):
    """샘플 목록에서 묶음 id가 꼭 같은 줄을 누른다. 앞부분만 같은 다른 묶음(…-fixed)은 걸리지 않고, 없는 묶음이면 실패한다."""
    row = (
        "[...document.querySelectorAll('.st-key-queue label')]"
        f".find(l => l.querySelector('code')?.innerText.trim() === {json.dumps(bundle_id)})"
    )
    await cdp.click(row)
    await cdp.wait_for(
        f"{PICKED_SAMPLE} === {json.dumps(bundle_id)}", f"샘플 {bundle_id}"
    )


async def open_evidence(cdp: Cdp):
    """문구와 설정 칸이 든 근거 보기를 편다. 이미 펴져 있으면 그대로 둔다."""
    if not await cdp.js(f"{EVIDENCE}?.open"):
        await cdp.click(f"{EVIDENCE}.querySelector('summary')")
        await cdp.wait_for(f"{EVIDENCE}?.open", "근거 보기 펴기")


async def check(cdp: Cdp):
    before = await cdp.js(REPORT_VERDICT)
    await cdp.click(CHECK_BUTTON)
    # 판정 글이 같아도(고쳐도 그대로 차단) 다시 돌기는 하므로 잠깐 기다린 뒤 조용해지기를 본다
    await asyncio.sleep(1.0)
    await cdp.wait_for(f"{REPORT_VERDICT}", "검수 결과")
    print(f"  검수: {before or '(없음)'} → {await cdp.js(REPORT_VERDICT)}")


async def set_discount(cdp: Cdp, item: str, pct: int):
    await open_evidence(cdp)
    await cdp.replace_input(widget_input("stNumberInput", item, "input"), str(pct))
    await cdp.wait_for("true", f"{item} 할인율 {pct}")


async def set_price(cdp: Cdp, item: str, price: int):
    await open_evidence(cdp)
    field = widget_input("stNumberInput", f"{item} 판매가", "input")
    await cdp.replace_input(field, str(price))
    await cdp.wait_for("true", f"{item} 판매가 {price}")


async def set_replica(cdp: Cdp, item: str, allowed: bool):
    """설정의 "<아이템> 레플리카 허용" 상자가 allowed가 되게 한다. 이미 그렇면 누르지 않는다."""
    await open_evidence(cdp)
    box = widget_input("stCheckbox", f"{item} 레플리카 허용", "input")
    if await cdp.js(f"{box}?.checked") != allowed:
        # 상자 자체는 보이지 않게 숨어 있어서 이름표를 누른다
        await cdp.click(f"{box}?.closest('label')")
    await cdp.wait_for(
        f"{box}.checked === {json.dumps(allowed)}", f"{item} 레플리카 허용 {allowed}"
    )


async def edit_notice(cdp: Cdp, old: str, new: str):
    # 문구 칸의 글은 innerText에 잡히지 않으므로 칸의 value를 읽어 바꾼다
    await open_evidence(cdp)
    area = widget_input("stTextArea", "공지", "textarea")
    text = await cdp.js(f"{area}.value")
    if old not in text:
        raise LookupError(f"공지에 '{old}'가 없음")
    await cdp.replace_input(area, text.replace(old, new), submit_modifiers=2)
    await cdp.wait_for(f"{area}.value.includes({json.dumps(new)})", "공지 고침")


async def reveal(cdp: Cdp, element_js: str):
    """element_js가 아직 화면에 없거나 근거 보기 안의 것이면 근거 보기를 편다.
    근거 보기의 제목 줄(summary) 자체는 그대로 둔다. 먼저 펴면 누를 때 도로 접힌다."""
    inside = (
        f"(() => {{ const e = {element_js}, d = {EVIDENCE};"
        " return !!e && !!d && d.contains(e) && e !== d.querySelector('summary'); })()"
    )
    if not await cdp.js(f"!!({element_js})") or await cdp.js(inside):
        await open_evidence(cdp)


async def fill(cdp: Cdp, label: str, text: str):
    """이름표가 label인 한 줄 입력 칸(기각 사유, 해제 사유, 담당자, 근거 보기의 해금 조건)에 text를 넣고 Enter로 넘긴다."""
    field = widget_input("stTextInput", label, "input")
    await reveal(cdp, field)
    await cdp.replace_input(field, text)
    await cdp.wait_for(f"{field}.value === {json.dumps(text)}", f"{label} 입력")


async def click_text(cdp: Cdp, text: str):
    """글자에 text가 든 버튼, 접힌 칸("일치 2건"), 탭("비교표")을 누른다. 접힌 칸 글자 앞에는 아이콘 이름이 붙는다.
    근거 보기 안의 것("아이템 정보 1개")이면 근거 보기를 먼저 편다."""
    target = (
        "[...document.querySelectorAll('button, summary, [role=tab]')]"
        f".find(e => e.innerText.includes({json.dumps(text)}))"
    )
    await reveal(cdp, target)
    await cdp.click(target)
    await cdp.wait_for("true", f"'{text}' 누름")


async def expect(cdp: Cdp, text: str):
    """화면의 글자나 입력 칸 값에 text가 나올 때까지 기다린다. 안 나오면 장면이 실패한다."""
    await cdp.wait_for(f"{PAGE_TEXT}.includes({json.dumps(text)})", f"화면에 '{text}'")
    print(f"  확인: {text}")


STEPS = {
    "pick": pick,
    "check": check,
    "set_discount": set_discount,
    "set_price": set_price,
    "set_replica": set_replica,
    "edit_notice": edit_notice,
    "fill": fill,
    "click_text": click_text,
    "expect": expect,
}


def scene_path(name: str) -> Path:
    """장면 이름(tools/scenes/의 파일)이나 .json 파일 경로."""
    path = Path(name)
    return path if path.suffix == ".json" else SCENE_DIR / f"{name}.json"


def load_scene(name: str) -> dict:
    """장면 파일을 읽고, 모르는 동작이 없는지 본다."""
    scene = json.loads(scene_path(name).read_text(encoding="utf-8"))
    for action, *_ in scene["steps"]:
        if action != "shoot" and action not in STEPS:
            raise ValueError(f"{name}: 모르는 동작 {action}")
    return scene


def recorded_scenes() -> list[str]:
    """--scene이 없을 때 돌릴 장면. 저장된 응답으로 띄운 앱에서 도는 것만 고른다.
    환경 변수(env)를 따로 주어 띄운 앱에서 도는 장면은 뺀다."""
    names = sorted(p.stem for p in SCENE_DIR.glob("*.json"))
    return [
        n
        for n in names
        if load_scene(n)["mode"] == "recorded" and not load_scene(n).get("env")
    ]


async def shoot(cdp: Cdp, path: Path):
    await cdp.js(
        "window.scrollTo(0, 0); document.querySelectorAll('section, [data-testid=stMain]')"
        ".forEach(e => e.scrollTop = 0)"
    )
    await asyncio.sleep(0.5)
    shot = await cdp.send("Page.captureScreenshot", format="png")
    path.write_bytes(base64.b64decode(shot["data"]))
    path.with_suffix(".txt").write_text(await cdp.js(PAGE_TEXT), encoding="utf-8")
    print(f"  저장: {path}")


class ErrorBox(Exception):
    """화면에 오류 상자가 떴다. 기다리던 글자가 다 나와도 그 장면은 실패다."""


async def run_scene(cdp: Cdp, app_url: str, name: str, out_dir: Path):
    stem = Path(name).stem
    print(stem)
    await cdp.send("Page.navigate", url=app_url)
    await cdp.wait_for(f"{SAMPLE_LIST} && {CHECK_BUTTON}", "첫 화면")
    try:
        for action, *args in load_scene(name)["steps"]:
            if action == "shoot":
                await shoot(cdp, out_dir / f"{stem}-{args[0]}.png")
            else:
                await STEPS[action](cdp, *args)
            if error := await cdp.js(ERROR_BOX):
                raise ErrorBox(f"{action} 뒤 화면에 오류 상자: {error.splitlines()[0]}")
    except (LookupError, TimeoutError, ErrorBox):
        # 어디서 멈췄는지 보도록 그때 화면을 남긴다
        await shoot(cdp, out_dir / f"{stem}-error.png")
        raise


def page_socket_url(debug_port: int) -> str:
    for _ in range(50):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{debug_port}/json") as reply:
                targets = json.load(reply)
            return next(t for t in targets if t["type"] == "page")[
                "webSocketDebuggerUrl"
            ]
        except (OSError, StopIteration):
            time.sleep(0.2)
    raise RuntimeError("Chrome 개발자 도구에 연결하지 못했다")


async def shoot_scenes(
    socket_url: str, app_url: str, scenes: list, out_dir: Path
) -> list[str]:
    """장면을 모두 돌리고, 실패한 장면마다 "이름: 이유"를 돌려준다."""
    failures = []
    async with websockets.connect(socket_url, max_size=None) as ws:
        cdp = Cdp(ws)
        reader = asyncio.create_task(cdp.reader())
        await cdp.send(
            "Emulation.setDeviceMetricsOverride",
            width=WIDTH,
            height=HEIGHT,
            deviceScaleFactor=1,
            mobile=False,
        )
        try:
            for name in scenes:
                try:
                    await run_scene(cdp, app_url, name, out_dir)
                except (LookupError, TimeoutError, ErrorBox) as error:
                    print(f"  실패: {error}")
                    failures.append(f"{Path(name).stem}: {error}")
        finally:
            reader.cancel()
    return failures


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("url", help="띄워 둔 앱의 주소. 예: http://localhost:8600")
    parser.add_argument("out_dir", type=Path, help="캡처를 저장할 폴더")
    parser.add_argument(
        "--scene",
        action="append",
        help="돌릴 장면 이름(tools/scenes/) 또는 장면 파일(.json). 여러 번 줄 수 있다",
    )
    parser.add_argument("--chrome", help="Chrome 실행 파일 경로")
    parser.add_argument(
        "--debug-port",
        type=int,
        default=9333,
        help="Chrome 개발자 도구 포트. 동시에 둘을 돌리면 서로 다르게 준다",
    )
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    scenes = args.scene or recorded_scenes()
    for name in scenes:
        load_scene(name)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    profile = tempfile.mkdtemp(prefix="shoot-flow-")
    browser = subprocess.Popen(
        [
            find_chrome(args.chrome),
            "--headless=new",
            f"--remote-debugging-port={args.debug_port}",
            f"--user-data-dir={profile}",
            f"--window-size={WIDTH},{HEIGHT}",
            "--no-first-run",
            "--hide-scrollbars",
            "about:blank",
        ]
    )
    try:
        socket_url = page_socket_url(args.debug_port)
        failures = asyncio.run(shoot_scenes(socket_url, args.url, scenes, args.out_dir))
    finally:
        browser.terminate()
        browser.wait(timeout=10)
        shutil.rmtree(profile, ignore_errors=True)
    print(f"장면 {len(scenes)}개 중 실패 {len(failures)}개")
    for line in failures:
        print(f"  {line}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
