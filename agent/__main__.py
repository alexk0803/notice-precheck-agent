"""묶음 하나를 검사하고 리포트를 JSON으로 출력한다.

    python -m agent goldset/dev/dev-sale-popeye.json [--record]

호출 방식은 LLM_MODE(live, recorded, recorded_or_live, fake)로 고르고, 없으면 recorded다.
"""

import argparse
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path

from agent import check_bundle, load_bundle, make_llm

ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


def load_dotenv(path=ENV_PATH):
    """저장소의 .env를 읽어 환경 변수에 없는 값만 채운다."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8-sig") as env_file:
        for line in env_file:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("bundle", help="묶음 파일(.json)")
    parser.add_argument(
        "--record",
        action="store_true",
        help="실제 호출의 응답을 묶음 폴더의 responses/에 저장한다 (LLM_MODE=live)",
    )
    args = parser.parse_args(argv)
    load_dotenv()
    try:
        bundle = load_bundle(args.bundle)
        llm = make_llm(Path(args.bundle).parent / "responses", record=args.record)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    report = check_bundle(bundle, llm)
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(asdict(report), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
