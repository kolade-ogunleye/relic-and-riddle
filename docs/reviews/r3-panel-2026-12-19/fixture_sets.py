"""The fixture sets the evidence renders: "prod" (the production panel of 18-19 Dec, tests/panel_phone_data.py) and
"<N>" (N failures of different topics, with the same ten info items)."""
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[3]))   # the repository root (tests.panel_phone_data)
from tests.panel_phone_data import INFO, post_all  # noqa: E402


def post_set(db, name):
    import inspect
    from src import notifications as n
    from tests.panel_phone_data import NEEDS
    if name == "prod":
        if "due_at" in inspect.signature(n.post).parameters:
            return post_all(db)
        return post_all(db, needs=[(*x[:6], {}) for x in NEEDS])   # c897893b kept no deadline
    count = int(name)
    needs = [(f"fail:run_{k}", "❌", "Run failed", f"Topic number {k} of the week",
              "Nothing was posted. The voice provider refused the request (HTTP 429) after three tries.",
              [{"text": "Re-render", "callback_data": f"rerender:{k}"},
               {"text": "Details", "callback_data": f"chist:{k}"}], {}) for k in range(count)]
    return post_all(db, needs=needs, info=INFO)
