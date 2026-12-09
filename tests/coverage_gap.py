"""기준 답안 가운데 맡은 검사가 없는 곳. 개발용 묶음 시험이 이것으로 xfail을 고른다(구현 계획서 3.2의 검사 없음)."""

from agent.check import covering


def uncovered(expected: dict) -> list[str]:
    """맡은 검사가 없는 쌍(ref 둘)과 빠진 곳(ref 하나)."""
    refs = [tuple(s["ref"] for s in m["sides"]) for m in expected["mismatches"]]
    refs += [(ref,) for ref in expected["missing"]]
    return [" ↔ ".join(r) for r in refs if not covering(*r)]
