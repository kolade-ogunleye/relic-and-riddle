"""The topic's own general views, using the same rules as the picture planner."""
from typing import Any


def _own(images: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from .credits import rights_gap
    from .image_review import distinct_photos, tier
    from .scene_planner import STAND_IN_TIERS, _stand_in_view
    return distinct_photos([im for im in images if (tier(im) in STAND_IN_TIERS or
                            (tier(im) == "context" and _stand_in_view(im) == "plan")) and not rights_gap(im)])


def general(images: list[dict[str, Any]], subject: str = "") -> list[dict[str, Any]]:
    """Photos that qualify in principle. A sentence may still rule some of these out."""
    from .scene_planner import _stand_in_view, added_text
    return [im for im in _own(images) if _stand_in_view(im) in ("exterior", "interior", "plan")
            and not added_text(im, subject)]
