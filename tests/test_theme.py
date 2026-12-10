"""화면 테마의 글꼴 설정을 지킨다.

글꼴 파일이 빠지거나 경로가 어긋나도 화면은 깨지지 않고 시스템 글꼴로 말없이 돌아가서, 시험으로 잡는다.
"""

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = tomllib.loads(
    (ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8")
)
FONT_FACES = CONFIG["theme"]["fontFaces"]


def ranges():
    """글꼴마다 적은 범위(unicodeRange)를 (처음, 끝) 글자 번호로 낸다."""
    for face in FONT_FACES:
        for part in face["unicodeRange"].split(","):
            start, _, end = part.strip().removeprefix("U+").partition("-")
            yield int(start, 16), int(end or start, 16)


def covered(char: str) -> bool:
    return any(low <= ord(char) <= high for low, high in ranges())


def test_theme_font_is_a_file_the_app_serves():
    assert CONFIG["server"]["enableStaticServing"] is True
    first_family = CONFIG["theme"]["font"].split(",")[0].strip()
    assert first_family in {face["family"] for face in FONT_FACES}
    for face in FONT_FACES:
        # 앱이 내는 주소 app/static/<파일>은 저장소의 app/static/<파일>이다
        assert face["url"].startswith("app/static/"), face["url"]
        assert (ROOT / face["url"]).is_file(), face["url"]
    # SIL OFL은 글꼴을 나눠 줄 때 라이선스를 함께 두게 한다
    assert (ROOT / "app" / "static" / "Pretendard-OFL.txt").is_file()


def test_font_draws_hangul_and_digits_and_leaves_japanese_and_symbols_to_the_system():
    for char in "가힣ㄱ0%:·→":
        assert covered(char), char
    # 일본어는 이 글꼴에 일부만 있어 한 줄 안에서 글꼴이 섞인다. ①, ※, 「」는 이 글꼴에서 작게 나온다
    for char in "あア日３①※「」":
        assert not covered(char), char
