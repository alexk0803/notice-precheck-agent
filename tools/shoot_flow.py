"""화면 없는 Chrome을 CDP로 움직여 검수 흐름을 따라가며 화면을 캡처한다.

앱은 먼저 따로 띄운다. 이 도구는 앱을 띄우거나 끄지 않는다.

    LLM_MODE=recorded streamlit run app/streamlit_app.py --server.headless true --server.port 8600
    pip install websockets
    python tools/shoot_flow.py http://localhost:8600 shots/ [--scene ko-winter-sale] [--chrome 경로]

장면마다 새로 접속해서 처음 화면부터 따라간다. 장면은 아래 SCENES 표에 있다.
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
DEBUG_PORT = 9333
# 한 단계가 끝나기를 기다리는 시간(초)
STEP_TIMEOUT = 30

# 장면 하나는 (이름, 단계 목록)이다. 단계는 (동작, 인자...)이고 동작은 STEPS에 있다
SCENES = {
    "ja-discount": [
        ("pick", "dev-sale-popeye"),
        ("check",),
        ("shoot", "1-blocked"),
        ("set_discount", "わんわんポップアイ", 30),
        ("check",),
        ("shoot", "2-releasable"),
    ],
    "ja-weekday": [
        ("pick", "dev-weekday-model-boshu"),
        ("check",),
        ("shoot", "1-blocked"),
    ],
    "ko-winter-sale": [
        ("pick", "dev-ko-winter-sale"),
        ("check",),
        ("shoot", "1-blocked"),
        ("set_discount", "반짝반짝 눈꽃 장갑", 30),
        ("check",),
        ("shoot", "2-setting-fixed"),
        ("edit_notice", "12월 25일(목)", "12월 25일(금)"),
        ("check",),
        ("shoot", "3-wording-fixed"),
    ],
}

# 화면 요소를 찾는 자바스크립트
# 고른 샘플의 이름은 innerText가 아니라 입력 칸의 value에 있다
SELECTBOX = "document.querySelector('[data-testid=stSelectbox] input')"
CHECK_BUTTON = (
    "[...document.querySelectorAll('button')].find(b => b.innerText.trim() === '검수')"
)
REPORT_VERDICT = (
    "[...document.querySelectorAll('[data-testid=stAlert]')]"
    ".map(e => e.innerText.trim()).join(' / ')"
)
# 앱이 스크립트를 다시 도는 동안에만 상태 표시가 나온다
APP_IDLE = "!document.querySelector('[data-testid=stStatusWidget]')"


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
    # 괄호까지 쳐야 이름이 앞부분만 같은 다른 묶음(…-fixed)이 걸리지 않는다
    await cdp.click(SELECTBOX)
    await cdp.send("Input.insertText", text=f"({bundle_id})")
    await asyncio.sleep(0.5)
    await cdp.key("Enter", "Enter", 13)
    await cdp.wait_for(
        f"{SELECTBOX}.value.includes({json.dumps(f'({bundle_id})')})",
        f"샘플 {bundle_id}",
    )


async def check(cdp: Cdp):
    before = await cdp.js(REPORT_VERDICT)
    await cdp.click(CHECK_BUTTON)
    # 판정 글이 같아도(고쳐도 그대로 차단) 다시 돌기는 하므로 잠깐 기다린 뒤 조용해지기를 본다
    await asyncio.sleep(1.0)
    await cdp.wait_for(f"{REPORT_VERDICT}", "검수 결과")
    print(f"  검수: {before or '(없음)'} → {await cdp.js(REPORT_VERDICT)}")


async def set_discount(cdp: Cdp, item: str, pct: int):
    await cdp.replace_input(widget_input("stNumberInput", item, "input"), str(pct))
    await cdp.wait_for("true", f"{item} 할인율 {pct}")


async def edit_notice(cdp: Cdp, old: str, new: str):
    # 문구 칸의 글은 innerText에 잡히지 않으므로 칸의 value를 읽어 바꾼다
    area = widget_input("stTextArea", "공지", "textarea")
    text = await cdp.js(f"{area}.value")
    if old not in text:
        raise LookupError(f"공지에 '{old}'가 없음")
    await cdp.replace_input(area, text.replace(old, new), submit_modifiers=2)
    await cdp.wait_for(f"{area}.value.includes({json.dumps(new)})", "공지 고침")


STEPS = {
    "pick": pick,
    "check": check,
    "set_discount": set_discount,
    "edit_notice": edit_notice,
}


async def shoot(cdp: Cdp, path: Path):
    await cdp.js(
        "window.scrollTo(0, 0); document.querySelectorAll('section, [data-testid=stMain]')"
        ".forEach(e => e.scrollTop = 0)"
    )
    await asyncio.sleep(0.5)
    shot = await cdp.send("Page.captureScreenshot", format="png")
    path.write_bytes(base64.b64decode(shot["data"]))
    print(f"  저장: {path}")


async def run_scene(cdp: Cdp, app_url: str, name: str, out_dir: Path):
    print(name)
    await cdp.send("Page.navigate", url=app_url)
    await cdp.wait_for(f"{SELECTBOX} && {CHECK_BUTTON}", "첫 화면")
    try:
        for action, *args in SCENES[name]:
            if action == "shoot":
                await shoot(cdp, out_dir / f"{name}-{args[0]}.png")
            else:
                await STEPS[action](cdp, *args)
    except (LookupError, TimeoutError):
        # 어디서 멈췄는지 보도록 그때 화면을 남긴다
        await shoot(cdp, out_dir / f"{name}-error.png")
        raise


def page_socket_url() -> str:
    for _ in range(50):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{DEBUG_PORT}/json") as reply:
                targets = json.load(reply)
            return next(t for t in targets if t["type"] == "page")[
                "webSocketDebuggerUrl"
            ]
        except (OSError, StopIteration):
            time.sleep(0.2)
    raise RuntimeError("Chrome 개발자 도구에 연결하지 못했다")


async def shoot_scenes(socket_url: str, app_url: str, scenes: list, out_dir: Path):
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
                await run_scene(cdp, app_url, name, out_dir)
        finally:
            reader.cancel()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("url", help="띄워 둔 앱의 주소. 예: http://localhost:8600")
    parser.add_argument("out_dir", type=Path, help="캡처를 저장할 폴더")
    parser.add_argument(
        "--scene",
        action="append",
        choices=list(SCENES),
        help="찍을 장면. 여러 번 줄 수 있고, 없으면 모두 찍는다",
    )
    parser.add_argument("--chrome", help="Chrome 실행 파일 경로")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    profile = tempfile.mkdtemp(prefix="shoot-flow-")
    browser = subprocess.Popen(
        [
            find_chrome(args.chrome),
            "--headless=new",
            f"--remote-debugging-port={DEBUG_PORT}",
            f"--user-data-dir={profile}",
            f"--window-size={WIDTH},{HEIGHT}",
            "--no-first-run",
            "--hide-scrollbars",
            "about:blank",
        ]
    )
    try:
        scenes = args.scene or list(SCENES)
        asyncio.run(shoot_scenes(page_socket_url(), args.url, scenes, args.out_dir))
    finally:
        browser.terminate()
        browser.wait(timeout=10)
        shutil.rmtree(profile, ignore_errors=True)


if __name__ == "__main__":
    main()
