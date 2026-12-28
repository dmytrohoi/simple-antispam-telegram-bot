# /// script
# requires-python = ">=3.11"
# dependencies = ["fonttools", "brotli", "uharfbuzz"]
# ///
"""
Pictures and fonts of the teaser: uv run video/doorty-teaser/art.py

Everything comes from the site and the readme builder, so the film looks the same.
Boxes are in units of the site. main.blood uses the same boxes. Needs Node.js and macOS (sips).
"""

import subprocess
import tempfile
from pathlib import Path

FILM = Path(__file__).parent
ROOT = FILM.parent.parent
OUT = FILM / "art"
SCALE = 2.8  # pixels for one unit of the site

# The builder draws all readme pictures at its end. Only its functions are wanted here.
BUILDER = ROOT / "assets/readme/build.py"
source, end, _ = BUILDER.read_text().partition("\nfor theme, colors in THEMES.items():\n    draw_hero(")
if not end:
    raise SystemExit("assets/readme/build.py has another end now, it would redraw the readme pictures")
kit = {"__file__": str(BUILDER), "__name__": "kit"}
exec(compile(source, str(BUILDER), "exec"), kit)  # noqa: S102 - a file of this repository
at, ART, INK, robot, letters = kit["at"], kit["ART"], kit["INK"], kit["robot"], kit["letters"]
DAY = kit["THEMES"]["light"]

SOIL, SHAFT, CELLAR = INK, DAY["pit"], "#170b2a"
CEILING, FLOOR = 1130, 1990  # the shaft ends, and the ground under the pile


def save(name, box, body):
    x, y, w, h = box
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{round(w * SCALE)}" height="{round(h * SCALE)}" '
           f'viewBox="{x} {y} {w} {h}">{body}</svg>')
    with tempfile.NamedTemporaryFile("w", suffix=".svg") as file:
        file.write(svg)
        file.flush()
        subprocess.run(["sips", "-s", "format", "png", file.name, "--out", str(OUT / f"{name}.png")],
                       check=True, capture_output=True)


def face(body):
    return at(293, 224, body)


def world():
    house = kit["house"](DAY["wall"], leaf="")
    # Eyes and mouth move in the film
    blank = face(f'<rect x="-40" y="-27" width="80" height="50" rx="16" fill="#fff"/>'
                 f'<circle cx="-16" cy="-3" r="12" fill="{INK}"/><circle cx="16" cy="-3" r="12" fill="{INK}"/>')
    def ladder(top, end, color):
        rungs = "".join(f"M92 {y}h76" for y in range(top, end, 22))
        return f'<path d="M92 {top - 22}V{end}M168 {top - 22}V{end}{rungs}" stroke="{color}" stroke-width="4" fill="none"/>'

    save("world", (-130, -270, 880, 2280),
         f'<path d="M-130-270h880v710h-880z" fill="{DAY["sky"]}"/><circle cx="661" cy="-80" r="66" fill="{DAY["moon"]}"/>'
         f'<path d="M-130 438h880v{CEILING - 438}h-880z" fill="{SOIL}"/>'
         f'<path d="M-130 {CEILING}h880v880h-880z" fill="{CELLAR}"/>'
         f'<path d="M78 438h104v{CEILING - 437}H78z" fill="{SHAFT}"/>'
         # Dim where the camera falls past it: bright rungs would flash
         f'{ladder(460, 592, "#5a3a94")}{ladder(614, CEILING + 40, "#33205a")}'
         f'<path d="M-130 {FLOOR}h880v40h-880z" fill="{SHAFT}"/>{house}{blank}')


def pile():
    """The bots that stayed silent before. Middle of each one, and how far it is turned."""
    names = ["Crypto King", "Free Prizes", "Hot Deals 24"]
    heap = [(-78, 1962, 62), (-12, 1956, -38), (62, 1964, 96), (128, 1958, 12), (200, 1966, -84), (272, 1956, 36), (342, 1964, -58),
            (-44, 1904, -14), (30, 1896, 58), (112, 1900, -96), (190, 1894, 24), (262, 1900, 82), (324, 1912, 8),
            (76, 1852, -66), (176, 1846, 40)]
    save("pile", (-160, 1740, 580, 250), "".join(
        f'<g transform="translate({x} {y}) rotate({turn}) translate(0 74)">{ART[names[i * 2 % 3]]}</g>'
        for i, (x, y, turn) in enumerate(heap)))


def fonts():
    for name, weight in [("unbounded", 700), ("onest", 600)]:
        font = kit["TTFont"](ROOT / f"assets/fonts/{name}-latin-wght-normal.woff2")
        font.flavor = None
        del font["GSUB"]  # no joined letters: the film draws each letter alone, "fi" got a gap
        kit["instantiateVariableFont"](font, {"wght": weight}).save(OUT / f"{name}.ttf")


OUT.mkdir(exist_ok=True)
world()
pile()
PERSON = (-48, -156, 96, 162)
for name, who in [("guest", "Olena"), ("taras", "Taras"), ("amina", "Amina"), ("ivan", "Ivan")]:
    save(name, PERSON, ART[who])
save("robot", (-56, -156, 112, 162), robot("Crypto King", "x100!"))
save("door", (252, 262, 82, 176), kit["LEAF"])
save("pupil", (-5, -5, 10, 10), '<circle r="5" fill="#fff"/>')
for name, line in [("flat", "M-10 15h20"), ("smile", "M-11 11q11 10 22 0"), ("oh", "M-11 17q11-9 22 0")]:
    save(name, (-14, 6, 28, 16), f'<path d="{line}" stroke="{INK}" stroke-width="4" stroke-linecap="round" fill="none"/>')
SCALE = 8
icon = (ROOT / "assets/icon/icon.svg").read_text().split(">", 1)[1].rsplit("</svg>", 1)[0]
save("logo", (0, 0, 64, 64), f'<clipPath id="c"><rect width="64" height="64" rx="14"/></clipPath><g clip-path="url(#c)">{icon}</g>')
fonts()
print("\n".join(f"{p.name} {p.stat().st_size // 1024} KB" for p in sorted(OUT.iterdir())))
