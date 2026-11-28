"""Freeze cycle 6, stream opfb (operator feedback on dev run roman_self_healing_concrete_1795857682, 2026-11-28).

F4: the loop bridge holds the LAST body frame. With the default constant-rate sync, an image output fed a window
that starts late in the programme was padded from t=0 with copies of the window's first frame and stopped by
`-frames:v 1000` after 33.3 s of them, so on any Reel narrated longer than that the bridge held the window's first
frame (the Roman run: body frame 1451 of 1456, a 12.4 step at the hand-over against ~4 of normal motion).
"""
from __future__ import annotations

import inspect
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from src import video_composer


def _ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if not exe:
        pytest.skip("FFmpeg is required")
    return exe


@pytest.mark.parametrize("vo_dur", [4.0, 40.0], ids=["short programme", "longer than 1000 frames"])
def test_the_held_frame_is_the_last_frame_of_the_body(tmp_path, vo_dur):
    """The composer's own graph shape (split, a trimmed window on the card branch, the body output cut by -t and a
    longer audio output), at a size a test can afford; the held file must equal the body's last frame."""
    ff = _ffmpeg()
    body, last, audio = tmp_path / "body.mkv", tmp_path / "last.png", tmp_path / "a.wav"
    graph = (f"[0:v]format=yuv420p,split[v_graded][v_card_src];[v_graded]null[v_final];"
             f"[v_card_src]trim=start={vo_dur - 0.2:.3f}:end={vo_dur:.3f},format=rgb24[v_last];[1:a]anull[a_final]")
    subprocess.run([ff, "-y", "-hide_banner", "-v", "error",
                    "-f", "lavfi", "-i", f"testsrc2=s=96x64:r=30:d={vo_dur + 1}",
                    "-f", "lavfi", "-i", f"sine=d={vo_dur + 1}", "-filter_complex", graph,
                    "-map", "[v_final]", "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p", "-r", "30",
                    "-t", f"{vo_dur:.3f}", str(body),
                    *video_composer.held_frame_output("[v_last]", last),
                    "-map", "[a_final]", "-c:a", "pcm_s16le", "-t", f"{vo_dur + 1:.3f}", str(audio)],
                   check=True, capture_output=True, timeout=300)
    frames = tmp_path / "f"
    frames.mkdir()
    subprocess.run([ff, "-y", "-v", "error", "-i", str(body), "-vf", f"select=gte(n\\,{round(vo_dur * 30) - 6})",
                    "-fps_mode", "passthrough", str(frames / "%02d.png")], check=True, capture_output=True, timeout=300)
    tail = sorted(frames.glob("*.png"))
    held = np.asarray(Image.open(last).convert("RGB"), np.float32)
    mad = [float(np.abs(np.asarray(Image.open(p).convert("RGB"), np.float32) - held).mean()) for p in tail]
    assert len(mad) == 6 and min(range(6), key=lambda k: mad[k]) == 5, mad   # the last body frame, not N-5
    assert mad[-1] < 0.6 * min(mad[:-1]), mad                               # by a clear margin


def test_the_bridge_reads_its_held_frame_through_that_output():
    src = inspect.getsource(video_composer.VideoComposer._render_with_loop_bridge)
    assert 'held_frame_output("[v_last]", last)' in src
    args = video_composer.held_frame_output("[v_last]", Path("x.png"))
    assert args[args.index("-fps_mode") + 1] == "passthrough" and "-frames:v" not in args
