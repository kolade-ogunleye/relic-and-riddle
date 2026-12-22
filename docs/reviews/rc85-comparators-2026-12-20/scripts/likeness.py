"""Likeness gate: the video check's scale-still question (video_qa.review_scale_still) on rendered stills.
Free tier only: aborts unless SCRIPT_ENGINE is free; the Claude and OpenAI fallbacks are switched off.
usage: python likeness.py <repo> <out.json> <label> <still>..."""
import json
import sys
from pathlib import Path
repo, out, label, stills = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4:]
sys.path.insert(0, str(repo))
from src import config, free_llm, video_qa  # noqa: E402
if config.SCRIPT_ENGINE != "free" or not free_llm.available():
    sys.exit(f"not run: engine {config.SCRIPT_ENGINE!r}, free available {free_llm.available()}")
free_llm.claude_fallback_ready = lambda *a, **k: False
free_llm.ALLOW_PAID_FALLBACK = False

def _no_openai(*a, **k):
    raise free_llm.LLMError("OpenAI tier switched off for the likeness gate")
free_llm._openai_takes = _no_openai
LINES = {"kailasa": "Kailasa Temple rises 107 feet from the rock.", "obelisk": "The unfinished obelisk is 138 feet long.",
         "golgumbaz": "The mausoleum stands 178 feet tall.", "derinkuyu": "Derinkuyu goes down about 280 feet."}
res = {}
with free_llm.free_only():
    for s in stills:
        line = next((v for k, v in LINES.items() if Path(s).name.startswith(k)), "It stood about as tall as this.")
        r = video_qa.review_scale_still(Path(s), line, label)
        res[Path(s).name] = None if r is None else {"reads_as_label": r.comparison_reads_as_label,
                                                     "reads_as": r.comparison_reads_as,
                                                     "issues": [i.issue for i in r.issues]}
        print(Path(s).name, res[Path(s).name] and (res[Path(s).name]["reads_as_label"], res[Path(s).name]["reads_as"]))
out.write_text(json.dumps({"label": label, "results": res}, indent=1), encoding="utf-8")
