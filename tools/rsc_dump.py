import json
import pathlib
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")
html = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")
chunks = re.findall(r"self\.__next_f\.push\((\[.*?\])\)</script>", html, re.DOTALL)
payload = ""
for c in chunks:
    try:
        arr = json.loads(c)
    except json.JSONDecodeError:
        continue
    if len(arr) > 1 and isinstance(arr[1], str):
        payload += arr[1]

i = payload.find('"tracks"')
start = payload.rfind("{", 0, i)
# walk outward until the enclosing object parses and contains "tracks"
best = None
pos = i
while start != -1:
    depth = 0
    for j in range(start, len(payload)):
        ch = payload[j]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                cand = payload[start : j + 1]
                try:
                    obj = json.loads(cand)
                    if "tracks" in obj:
                        best = obj
                except json.JSONDecodeError:
                    pass
                break
    if best is not None:
        break
    start = payload.rfind("{", 0, start)

if best is None:
    print(payload)
else:
    print(json.dumps(best, ensure_ascii=False, indent=2))
