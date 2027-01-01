# /// script
# requires-python = ">=3.11"
# dependencies = ["pillow"]
# ///
"""
Draw the avatar of the bot: uv run assets/profile/build.py

The door is the one from assets/icon/icon.svg. It closes, opens and blinks for
4 seconds, and the first frame is the icon itself. Needs ffmpeg.
"""

import subprocess
from itertools import pairwise
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).parent
SIZE, SMOOTH, FPS, SECONDS = 640, 3, 30, 4
CORAL, INK, TEAL, SHADE = "#ff8f6b", "#2a1840", "#14a39a", "#0f857e"

# Corners of the leaf in the units of the icon: top left, top right, bottom
# right, bottom left
OPEN = ((31, 13), (51, 7), (51, 64), (31, 64))
CLOSED = ((13, 13), (47, 13), (47, 64), (13, 64))
# Panels as parts of the leaf: left, top, right, bottom
PANELS = ((.2, .118, .8, .42), (.2, .49, .8, .88))


def ease(value: float) -> float:
    """Start and stop softly."""
    value = min(max(value, 0), 1)
    return value * value * (3 - 2 * value)


def between(time: float, *points: tuple[float, float]) -> float:
    """Get the value at a time, points are times with their values."""
    for (start, a), (end, b) in pairwise(points):
        if time <= end:
            return a + (b - a) * ease((time - start) / (end - start))
    return points[-1][1]


def draw(time: float) -> Image.Image:
    """Draw one frame."""
    scale = SIZE * SMOOTH / 64
    image = Image.new("RGB", (SIZE * SMOOTH,) * 2, CORAL)
    pen = ImageDraw.Draw(image)

    def shape(points, color):
        pen.polygon([(x * scale, y * scale) for x, y in points], color)

    def circle(x, y, rx, color, ry=None):
        ry = rx if ry is None else ry
        pen.ellipse([(x - rx) * scale, (y - ry) * scale,
                     (x + rx) * scale, (y + ry) * scale], color)

    is_open = between(time, (0, 1), (1, 1), (1.4, 0), (2, 0), (2.7, .75), (3.2, .75), (3.6, 1), (4, 1))
    look = between(time, (0, 0), (2.7, 0), (2.8, -1), (3.2, -1), (3.4, 0), (4, 0))
    blink = between(time, (0, 1), (.45, 1), (.53, .06), (.63, 1), (3.7, 1), (3.78, .06), (3.88, 1), (4, 1))

    shape(((13, 13), (47, 13), (47, 64), (13, 64)), INK)
    for x in (18, 26):
        circle(x, 31, 3.7, "#fff", 3.7 * blink)
        if blink > .4:
            circle(x + .8 + look * 1.6, 31.3, 1.7, INK, 1.7 * blink)

    leaf = [(a + (c - a) * is_open, b + (d - b) * is_open)
            for (a, b), (c, d) in zip(CLOSED, OPEN)]

    def inside(u, v):
        left = [a + (b - a) * v for a, b in zip(leaf[0], leaf[3])]
        right = [a + (b - a) * v for a, b in zip(leaf[1], leaf[2])]
        return [a + (b - a) * u for a, b in zip(left, right)]

    shape(leaf, TEAL)
    for left, top, right, bottom in PANELS:
        shape((inside(left, top), inside(right, top), inside(right, bottom), inside(left, bottom)), SHADE)
    knob = inside(.2 - .06 * (1 - is_open), .436)
    circle(*knob, 2.3, "#ffc21a")
    return image.resize((SIZE, SIZE), Image.LANCZOS)


def main():
    draw(0).save(HERE / "avatar.jpg", quality=95, subsampling=0)
    ffmpeg = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{SIZE}x{SIZE}", "-r", str(FPS), "-i", "-", "-c:v", "libx264",
         "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
         str(HERE / "avatar.mp4")],
        stdin=subprocess.PIPE,
    )
    for frame in range(FPS * SECONDS):
        ffmpeg.stdin.write(draw(frame / FPS).tobytes())
    ffmpeg.stdin.close()
    if ffmpeg.wait():
        raise SystemExit("ffmpeg did not make the film")


if __name__ == "__main__":
    main()
