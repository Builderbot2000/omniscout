"""Stands in for codex, claude, agy and dsh. Behaviour comes from FAKE_* variables."""

import json
import os
import sys
import time
from pathlib import Path

name = Path(sys.argv[0]).name
args = sys.argv[1:]
prompt = args[args.index("-p") + 1] if name == "agy" else sys.stdin.read()

with open(os.environ["FAKE_LOG"], "a") as log:
    keys = sorted(k for k in os.environ if k.endswith("_API_KEY"))
    log.write(json.dumps({"tool": name, "args": args, "prompt": prompt, "keys": keys}) + "\n")

if name in os.environ.get("FAKE_HANG", "").split(","):
    time.sleep(60)
if name in os.environ.get("FAKE_FAIL", "").split(","):
    print("usage limit reached", file=sys.stderr)
    sys.exit(1)


def finding(url, rating, title="A page"):
    return {
        "url": url,
        "title": title,
        "why": "Fits.",
        "source": "Someone",
        "published": "2026-12-01",
        "kind": "article",
        "rating": rating,
    }


if "Study the examples closely" in prompt:
    purpose = os.environ.get("FAKE_NOT_EXAMPLES", "").split(",")
    opened = name not in os.environ.get("FAKE_BLIND", "").split(",")
    answer = {
        "examples": [
            {
                "url": "https://example.com/shared/",
                "is_example": "https://example.com/shared/" not in purpose,
                "opened": opened,
                "title": "Reference" if opened else "",
                "creator": "Author",
                "tags": ["rare-tag"],
                "facts": ["31 chapters"],
                "summary": "s",
                "other_works": [],
            },
            *(
                {"url": url, "is_example": False, "opened": False}
                for url in purpose
                if url and url != "https://example.com/shared/"
            ),
        ],
        "essence": ["trust regained"],
        "incidental": [],
        "site_search": ["order=new"],
        "queries": ["rare-tag trust"],
    }
elif "You plan a web scouting run" in prompt:
    count = int(prompt.split("exactly ")[1].split()[0])
    answer = {
        "title": "Tiny robots",
        "looking_for": "Small robots",
        "interesting_when": ["new"],
        "skip": ["ads"],
        "freshness": "this year",
        "angles": [
            {
                "name": f"Angle {n}",
                "focus": "x",
                "leave_to_others": "y",
                "site_searches": json.loads(os.environ.get("FAKE_SEARCHES", "[]")),
            }
            for n in range(1, count + 1)
        ],
    }
elif "Suggest a working replacement" in prompt:
    answer = {"searches": json.loads(os.environ.get("FAKE_REPAIRS", "[]"))}
elif "finished a first round" in prompt:
    answer = {"angles": [{"name": "Gap angle", "focus": "gap", "leave_to_others": ""}]}
else:
    answer = {
        "findings": [
            finding("https://www.example.com/shared/?utm_source=x", 4, "Shared page"),
            finding(f"https://example.com/{name}", 3),
        ],
        "could_not_open": [{"url": "https://example.org/wall", "reason": "paywall"}],
        "gaps": ["videos"] if os.environ.get("FAKE_GAPS") else [],
    }

text = json.dumps(answer)
if name == "codex":
    Path(args[args.index("-o") + 1]).write_text(text)
elif name == "claude":
    print(json.dumps({"is_error": False, "result": "done", "structured_output": answer}))
elif name == "agy":
    print(json.dumps({"status": "SUCCESS", "response": "", "structured_output": answer}))
else:
    print(f"Here you go:\n```json\n{text}\n```")
