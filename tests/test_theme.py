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


def test_every_weight_the_theme_uses_has_its_own_file_with_the_same_range():
    """굵기마다 파일이 하나씩 있고, 넷은 이름과 범위가 같다.

    Streamlit은 본문 굵기(baseFontWeight, 없으면 400)에서 +100, +200, +300을 얻어 쓴다.
    파일이 없는 굵기는 브라우저가 가까운 굵기로 그리거나 굵게 흉내 낸다.
    """
    weights = {int(face["weight"]) for face in FONT_FACES}
    assert len(weights) == len(FONT_FACES)
    base = CONFIG["theme"].get("baseFontWeight", 400)
    assert {base, base + 100, base + 200, base + 300} <= weights
    assert set(CONFIG["theme"]["headingFontWeights"]) <= weights
    assert len({face["family"] for face in FONT_FACES}) == 1
    assert len({face["unicodeRange"] for face in FONT_FACES}) == 1


def test_font_draws_hangul_and_digits_and_leaves_japanese_and_symbols_to_the_system():
    for char in "가힣ㄱ0%:·→":
        assert covered(char), char
    # 일본어는 이 서브셋에 없어 시스템 글꼴로 그린다. ①, ※, 「」는 Pretendard에서 작게 나온다
    for char in "あア日３①※「」":
        assert not covered(char), char
