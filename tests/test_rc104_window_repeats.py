"""A QA hold for a repeated picture must reach repair even if the judge called it minor."""
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from src import beat_images, release, scene_planner, video_qa
from src.models import QAIssue, QAReport


@pytest.mark.parametrize(("beat", "finding"), [
    (9, "Duplicate image: the photo repeats the frame used in beat 1."),
    (6, "Beat 6 and Beat 9 reuse the exact same photo and angle of the bronze head."),
])
def test_a_minor_repeat_goes_to_repair_without_withdrawing_a_good_photo(beat, finding):
    report = QAReport(issues=[
        QAIssue(beat=beat, severity="minor", issue=finding),
        QAIssue(beat=2, severity="minor", issue="The caption repeats the date."),
        QAIssue(beat=3, severity="minor", issue="The photo looks soft."),
        QAIssue(beat=0, severity="minor", issue="The cover repeats the opening photo."),
    ], summary="")
    scenes = [Path(f"p{i}.jpg") for i in range(10)]
    actual = scene_planner.without_declared(report, {}, scenes)
    assert beat_images.mismatched_beats(actual) == [beat]
    assert beat_images.picture_issues(actual) == f"Beat {beat}: {finding}"
    assert beat_images.wrong_subject_beats(actual) == []


def _review(tmp_path, monkeypatch, frames, *, names=None, issues=()):
    files = []
    for i, image in enumerate(frames):
        path = tmp_path / f"qa_{i}.png"
        if image is not None:
            Image.fromarray(image).save(path)
        files.append(path)
    monkeypatch.setattr(video_qa.free_llm, "enabled", lambda: False)
    monkeypatch.setattr(video_qa, "claude_available", lambda: True)
    monkeypatch.setattr(video_qa, "extract_frames", lambda *a: files)
    monkeypatch.setattr(video_qa, "beat_tag", lambda *a: "photo")
    monkeypatch.setattr(video_qa, "image_block", lambda *a: {"type": "image"})
    response = QAReport(issues=list(issues), summary="Model findings")
    monkeypatch.setattr(video_qa, "structured_call", lambda *a, **kw: response)
    beats = [{"start": 4 * i, "end": 4 * (i + 1), "text": "A quarry."} for i in range(len(files))]
    names = names or [f"{i}_source.jpg" for i in range(len(files))]
    return video_qa.review_render(tmp_path / "film.mp4", beats, tmp_path / "cover.jpg", tmp_path,
                                  [tmp_path / name for name in names])


def _texture(seed):
    # Distinctive features throughout a portrait frame, with repeatable camera motion.
    return np.random.default_rng(seed).integers(0, 256, (480, 270), dtype=np.uint8)


def test_reframed_view_is_repaired_on_the_later_beat_even_with_new_filenames(tmp_path, monkeypatch):
    first = _texture(1)
    closer = np.asarray(Image.fromarray(first[24:456, 14:257]).resize((270, 480))).copy()
    closer[295:353] = 0
    report = _review(tmp_path, monkeypatch, [first, _texture(2), closer])
    assert beat_images.mismatched_beats(report) == [3]
    assert "beat 1" in report.issues[0].issue
    assert beat_images.wrong_subject_beats(report) == []
    monkeypatch.setattr("src.config.MINOR_FINDINGS_BLOCK_RELEASE", False)
    assert release.holding([dict(type="video_check", **report.issues[0].model_dump())])


def test_missing_frame_does_not_renumber_remaining_photos_or_lose_an_existing_finding(tmp_path, monkeypatch):
    photo = _texture(4)
    old = QAIssue(beat=1, severity="major", issue="The picture shows the wrong site.")
    report = _review(tmp_path, monkeypatch, [photo, None, photo], issues=[old])
    assert report.issues[0] == old
    assert beat_images.mismatched_beats(report) == [1, 3]
    assert beat_images.wrong_subject_beats(report) == [1]


def test_shared_label_caption_map_video_or_continuous_hold_do_not_match(tmp_path, monkeypatch):
    a, b = _texture(7), _texture(8)
    b[295:355] = a[295:355]
    b[20:55, 10:210] = a[20:55, 10:210]
    report = _review(tmp_path, monkeypatch, [a, a, a, a, b, np.fliplr(b)],
                     names=["same.jpg", "same.jpg", "graphic_map.png", "film.mp4", "other.jpg", "reverse.jpg"])
    assert not report.issues


def test_explicit_finding_survives_once_and_is_always_repaired(tmp_path, monkeypatch):
    photo = _texture(10)
    old = QAIssue(beat=2, severity="minor", issue="The photo repeats the image from beat 1.")
    report = _review(tmp_path, monkeypatch, [photo, photo], issues=[old])
    assert report.issues == [old]
    assert beat_images.mismatched_beats(report) == [2]
