"""Compare the portrait windows already sampled by video QA. No new looks or changes to source identity."""
from pathlib import Path

import cv2
import numpy as np

from .models import QAIssue, QAReport

WIDTH, HEIGHT = 270, 480
AREA = WIDTH * HEIGHT
Features = tuple[np.ndarray, np.ndarray]


def _features(frame: Path) -> Features | None:
    # Do not let the film's caption pill or its lettering become evidence of a repeated photograph.
    if not frame.is_file():
        return None
    gray = cv2.imdecode(np.fromfile(frame, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if gray is None or gray.shape[0] <= gray.shape[1]:
        return None
    image = cv2.resize(gray, (WIDTH, HEIGHT), interpolation=cv2.INTER_AREA)
    mask = np.full_like(image, 255)
    mask[280:372] = 0
    points, descriptors = cv2.SIFT.create(nfeatures=300).detectAndCompute(image, mask)
    if descriptors is None or len(points) < 16:
        return None
    return np.asarray([p.pt for p in points], dtype=np.float32), descriptors


def _same_view(first: Features, later: Features) -> bool:
    """Strong local matches spread over both windows under one small rotation, translation and zoom.

    Shared labels can supply many matches in a narrow strip. Require both distributed support and
    substantial overlap after aligning the frames. Different views of the same subject can stay.
    """
    points, features = first
    other, descriptors = later
    pairs = cv2.BFMatcher(cv2.NORM_L2).knnMatch(features, descriptors, k=2)
    matches = [m for m, n in pairs if m.distance < .78 * n.distance]
    if len(matches) < 16:
        return False
    left = points[[m.queryIdx for m in matches]]
    right = other[[m.trainIdx for m in matches]]
    matrix, mask = cv2.estimateAffinePartial2D(left, right, method=cv2.RANSAC, ransacReprojThreshold=4)
    if matrix is None or mask is None or abs(np.degrees(np.arctan2(matrix[1, 0], matrix[0, 0]))) > 6:
        return False
    aligned = mask[:, 0] != 0
    if aligned.sum() < 16 or aligned.mean() < .55:
        return False
    for points_in_view in (left[aligned], right[aligned]):
        if cv2.contourArea(cv2.convexHull(points_in_view)) < .10 * AREA:
            return False
    # Matching borders can span both frames. Require corresponding points in the interior of both.
    inside = aligned.copy()
    for x, y in (left.T, right.T):
        inside &= (x > WIDTH * .15) & (x < WIDTH * .85) & (y > HEIGHT * .20) & (y < HEIGHT * .80)
    if inside.sum() < 3:
        return False
    corners = np.asarray([[0, 0], [WIDTH, 0], [WIDTH, HEIGHT], [0, HEIGHT]], dtype=np.float32)
    mapped = cv2.transform(corners[None], matrix)[0]
    common = cv2.intersectConvexConvex(corners, mapped)[0]
    return common >= .35 * (AREA + cv2.contourArea(mapped) - common)


def compare(report: QAReport | None, frames: list[Path], assets: list | None) -> QAReport | None:
    """Add at most one repeat per later beat. Keep every original finding, including uncertain repeats."""
    from .beat_images import shown_again
    from .scene_planner import _shot_key
    from .video_qa import is_reconstruction

    if report is None or not assets or len(frames) < 2 or len(frames) != len(assets):
        return report
    cited = {i.beat for i in report.issues if shown_again(i.issue)}
    earlier: list[tuple[int, int, Features]] = []
    added = []
    previous = None
    start = 0
    for beat, (frame, asset) in enumerate(zip(frames, assets, strict=True), 1):
        try:
            key = _shot_key(Path(asset)) if asset and not is_reconstruction(asset) else None
        except (AttributeError, KeyError, TypeError, ValueError, OSError):
            # Incomplete lineage on one shot must not lose the other beats' independent QA.
            key = None
        if key != previous:
            start = beat
        previous = key
        if not key:
            continue
        try:
            view = _features(frame)
            if view is None:
                continue
            if beat not in cited:
                for first, held, other in earlier:
                    if held != start and _same_view(other, view):
                        added.append(QAIssue(beat=beat, severity="minor",
                                            issue=f"The photo repeats the view shown on beat {first}."))
                        break
            earlier.append((beat, start, view))
        except (OSError, cv2.error):
            # An unreadable sample cannot establish a match or cancel the independent video check.
            continue
    return report.model_copy(update={"issues": [*report.issues, *added]}) if added else report
