# /// script
# requires-python = ">=3.11"
# dependencies = ["fonttools", "brotli", "uharfbuzz"]
# ///
"""
Draw the pictures of the readmes: uv run assets/readme/build.py

The characters come from the site, so both always look the same. GitHub shows no
fonts of ours in pictures, so letters are drawn as shapes. Needs Node.js.
"""

import io
import json
import re
import subprocess
from pathlib import Path

import uharfbuzz as hb
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

HERE = Path(__file__).parent
ROOT = HERE.parent.parent
INK = "#2a1840"

# The same colors as on the site: a day for the light theme, a night for the dark
THEMES = {
    "light": {
        "sky": "#ffc21a", "text": INK, "wall": INK, "moon": "#ffe38f",
        "cloud": "#fff6dc", "far": "#f2a900", "pit": "#12081f",
    },
    "dark": {
        "sky": "#1c1036", "text": "#fff4d6", "wall": "#5a3a94", "moon": "#fff4d6",
        "cloud": "#3b2668", "far": "#2b1a50", "pit": "#0f0720",
    },
}
STEPS = ["#7a4fd0", "#6c44c2", "#5a36a8", "#4d2d94", "#40257d", "#2f1a5e"]


# ---- characters of the site

def load_art() -> dict:
    """Run the drawing code of the site and take what it draws."""
    page = (ROOT / "website/index.html").read_text()
    people = re.search(r"const legs=.*?(?=\nif\(window\.SITE_CONFIG)", page, re.DOTALL)
    plant = re.search(r"const plant=.*", page)
    code = f"""const D='{INK}';{people[0]}\n{plant[0]}
    console.log(JSON.stringify({{
      ...Object.fromEntries(P.map(p=>[p.n,p.bot?robot(p,false):person(p)])),
      sign:P.filter(p=>p.bot).map(p=>p.t), plant:plant(0,0)}}))"""
    done = subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True)
    return json.loads(done.stdout)


ART = load_art()


# ---- letters

def load_font(name: str, weight: int):
    font = TTFont(ROOT / "assets/fonts" / name)
    font.flavor = None
    data = io.BytesIO()
    instantiateVariableFont(font, {"wght": weight}).save(data)
    return hb.Font(hb.Face(data.getvalue()))


TITLE = load_font("unbounded-latin-wght-normal.woff2", 700)
TEXT = load_font("onest-latin-wght-normal.woff2", 600)


def letters(text, x, y, size, fill, font=TITLE, anchor="start", spacing=0.0):
    """Draw one line of text as shapes."""
    buffer = hb.Buffer()
    buffer.add_str(text)
    buffer.guess_segment_properties()
    hb.shape(font, buffer)
    scale, at, path = size / font.face.upem, 0, []
    for info, position in zip(buffer.glyph_infos, buffer.glyph_positions):
        funcs = hb.DrawFuncs()
        point = lambda px, py, at=at: f"{(px + at) * scale:.1f} {-py * scale:.1f}"
        funcs.set_move_to_func(lambda a, b, d, point=point: d.append(f"M{point(a, b)}"))
        funcs.set_line_to_func(lambda a, b, d, point=point: d.append(f"L{point(a, b)}"))
        funcs.set_quadratic_to_func(lambda a, b, c, e, d, point=point: d.append(f"Q{point(a, b)} {point(c, e)}"))
        funcs.set_cubic_to_func(
            lambda a, b, c, e, f, g, d, point=point: d.append(f"C{point(a, b)} {point(c, e)} {point(f, g)}"))
        funcs.set_close_path_func(lambda d: d.append("Z"))
        font.draw_glyph(info.codepoint, funcs, path)
        at += position.x_advance + spacing * font.face.upem
    x -= {"start": 0, "middle": at * scale / 2, "end": at * scale}[anchor]
    return f'<path transform="translate({x:.1f} {y})" fill="{fill}" d="{"".join(path)}"/>'


# ---- pieces

def at(x, y, body, scale=1, extra=""):
    return f'<g transform="translate({x} {y}) scale({scale})"{extra}>{body}</g>'


def robot(name, sign):
    board = (f'<rect x="-44" y="-62" width="88" height="34" rx="5" fill="#fff" stroke="{INK}" stroke-width="4"/>'
             + letters(sign, 0, -39, 17, "#c23a1e", anchor="middle"))
    return f'{ART[name]}<g transform="rotate(-7)">{board}</g>'


def logo(x, y, size):
    icon = re.search(r"<svg[^>]*>(.*)</svg>", (ROOT / "website/favicon.svg").read_text(), re.DOTALL)[1]
    return (f'<svg x="{x}" y="{y}" width="{size}" height="{size}" viewBox="0 0 64 64">'
            f'<clipPath id="logo"><rect width="64" height="64" rx="16"/></clipPath>'
            f'<g clip-path="url(#logo)">{icon}</g></svg>')


def eyes(x, y, scale=1, mouth="M-10 15h20"):
    return at(x, y, f'<path d="M0-26v-12" stroke="#fff" stroke-width="5"/><circle cy="-41" r="6" fill="#ffc21a"/>'
              f'<rect x="-40" y="-27" width="80" height="50" rx="16" fill="#fff"/>'
              f'<circle cx="-16" cy="-3" r="12" fill="{INK}"/><circle cx="16" cy="-3" r="12" fill="{INK}"/>'
              f'<circle cx="-19" cy="-1" r="5" fill="#fff"/><circle cx="13" cy="-1" r="5" fill="#fff"/>'
              f'<path d="{mouth}" stroke="{INK}" stroke-width="4" stroke-linecap="round" fill="none"/>', scale)


LEAF = ('<rect x="252" y="262" width="82" height="176" rx="4" fill="#14a39a"/>'
        '<rect x="264" y="276" width="58" height="60" rx="4" fill="#0f857e"/>'
        '<rect x="264" y="348" width="58" height="72" rx="4" fill="#0f857e"/>'
        '<circle cx="322" cy="354" r="6" fill="#ffc21a"/>')


def house(color, guests=(), leaf=LEAF):
    """The house of the site. Its floor is at 438."""
    from math import pi, sin
    colors = ["#e2492a", "#14a39a", "#7a4fd0", "#ff6fa3"]
    flags = "".join(
        f'<path d="M{360 + i * 34} {212 + sin(i / 8 * pi) * 20:.1f}h24l-12 24z" fill="{colors[i % 4]}"/>'
        for i in range(9))
    inside = "".join(at(x, 432, ART[name]) for name, x in guests)
    return (f'<path d="M232 440V182l214-54 234 54v258z" fill="{color}"/>'
            '<rect x="352" y="200" width="312" height="238" rx="6" fill="#fff0c2"/><path d="M352 402h312v36H352z" fill="#f2b879"/>'
            f'<path d="M358 208q150 46 300 0" fill="none" stroke="{INK}" stroke-width="3"/>{flags}'
            f'{at(376, 404, ART["plant"], .9)}{at(644, 404, ART["plant"], 1.1)}{inside}'
            f'<rect x="252" y="262" width="82" height="176" fill="#ffd765"/>{leaf}{eyes(293, 224)}')


def pit(t):
    """The hole under the trapdoor, and the ground around it."""
    return (f'<path d="M-900 438H78v90h-978zM182 438h1200v90H182z" fill="{t["wall"]}"/>'
            f'<path d="M78 438h104v90H78z" fill="{t["pit"]}"/>'
            '<path d="M92 438v90M168 438v90M92 458h76M92 480h76M92 502h76" stroke="#5a3a94" stroke-width="4"/>')


def bubble(button, pressed="", bar=""):
    """A message with the button and the time that is left."""
    return ('<path d="M34 190h192a16 16 0 0 1 16 16v66a16 16 0 0 1-16 16h-82l-14 17v-17H34a16 16 0 0 1-16-16v-66a16 16 0 0 1 16-16z" fill="#fff"/>'
            f'<rect x="32" y="204" width="196" height="7" rx="3.500" fill="#eae2f7"/><rect x="32" y="204" width="196" height="7" rx="3.500" fill="#e2492a"{bar}/>'
            f'<rect x="32" y="224" width="196" height="50" rx="12" fill="{INK}"{pressed}/>'
            + (letters(button, 130, 256, 20, "#fff", TEXT, "middle") if button else
               '<path d="M116 249l10 10 19-20" fill="none" stroke="#fff" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/>'))


def picture(name, width, height, body, label, style="", radius=28):
    text = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-label="{label}">'
            f'{f"<style>{style}</style>" if style else ""}'
            f'<clipPath id="card"><rect width="{width}" height="{height}" rx="{radius}"/></clipPath>'
            f'<g clip-path="url(#card)">{body}</g></svg>\n')
    (HERE / f"{name}.svg").write_text(text)


def headline(lines, x, y, size, color):
    return "".join(letters(line, x, y + i * size * 1.12, size, color, spacing=-.03) for i, line in enumerate(lines))


# ---- the big picture: one guest comes in, one robot falls. It plays twice and stops

STORY = """
.a{animation:12s 1s 2 both}
.guest{animation-name:guest}.robot{animation-name:robot}.leaf{animation-name:leaf;transform-origin:252px 0}
.l{animation-name:l;transform-origin:78px 443px}.r{animation-name:r;transform-origin:182px 443px}
.bar{animation-name:bar;animation-timing-function:linear;transform-origin:32px 0}.yes{animation-name:yes}.ask{animation-name:ask}
@keyframes guest{0%,20%{transform:none;opacity:1}30%{transform:translateX(163px);opacity:1}32%{transform:translateX(163px);opacity:0}33%,88%{transform:translateX(-800px);opacity:0}89%{transform:translateX(-800px);opacity:1}100%{transform:none;opacity:1}}
@keyframes robot{0%,36%{transform:translateX(-170px);opacity:1}43%,76%{transform:none;opacity:1}82%{transform:translateY(420px);opacity:1}83%,88%{transform:translateX(-970px);opacity:0}89%{transform:translateX(-970px);opacity:1}100%{transform:translateX(-170px);opacity:1}}
@keyframes leaf{0%,18%,35%,100%{transform:none}22%,31%{transform:scaleX(.14)}}
@keyframes l{0%,74%,88%,100%{transform:none}77%,85%{transform:rotate(82deg)}}
@keyframes r{0%,74%,88%,100%{transform:none}77%,85%{transform:rotate(-82deg)}}
@keyframes bar{0%{transform:scaleX(1)}18%{transform:scaleX(.7)}19%,44%{transform:scaleX(1)}75%{transform:scaleX(0)}90%,100%{transform:scaleX(1)}}
@keyframes yes{0%,14%{fill:#2a1840}16%,19%{fill:#14a39a}20%,100%{fill:#2a1840}}
@keyframes ask{0%,20%{opacity:1}22%,42%{opacity:0}44%,76%{opacity:1}78%,98%{opacity:0}100%{opacity:1}}
@media(prefers-reduced-motion:reduce){.a{animation:none}.robot{transform:translateX(-170px)}}
"""


def draw_hero(theme, t):
    scene = (house(t["wall"], [("Taras", 430), ("Amina", 512), ("Ivan", 590)], f'<g class="a leaf">{LEAF}</g>') + pit(t)
             + f'<g class="a ask">{bubble("I’m not a bot", " class=\"a yes\"", " class=\"a bar\"")}</g>'
             + f'<g class="a guest">{at(130, 432, ART["Olena"])}</g>'
             + f'<g class="a robot">{at(130, 432, robot("Crypto King", "x100!"))}</g>'
             + '<rect class="a l" x="78" y="436" width="52" height="9" fill="#e2492a"/>'
             + '<rect class="a r" x="130" y="436" width="52" height="9" fill="#e2492a"/>')
    body = (f'<path d="M0 0h1280v520H0z" fill="{t["sky"]}"/><circle cx="1196" cy="92" r="66" fill="{t["moon"]}"/>'
            + at(580, 16, scene) + logo(62, 50, 60) + letters("Doorty", 138, 92, 32, t["text"], spacing=-.02)
            + headline(["New members", "knock first"], 61, 186, 58, t["text"]))
    picture(f"hero-{theme}", 1280, 520, body, "Doorty. New members knock first.", STORY)


# ---- three moments

def draw_moments(theme, t):
    def moment(name, label, visitor, leaf=LEAF, front="", back=""):
        body = (f'<path d="M0 0h400v330H0z" fill="{t["sky"]}"/>'
                + at(28, -158, house(t["wall"], (), leaf) + pit(t) + back + visitor + front))
        picture(f"{name}-{theme}", 400, 330, body, label, radius=20)

    doors = ('<rect x="78" y="436" width="52" height="9" fill="#e2492a"/><rect x="130" y="436" width="52" height="9" fill="#e2492a"/>')
    dropped = ('<rect x="78" y="436" width="9" height="52" fill="#e2492a"/><rect x="173" y="436" width="9" height="52" fill="#e2492a"/>')
    ajar = f'<g transform="translate(217 0) scale(.14 1)">{LEAF}</g>'
    moment("knock", "A guest waits at the door", at(130, 432, ART["Olena"]), front=doors + bubble("I’m not a bot"))
    moment("welcome", "The door is open, the guest comes in", at(299, 432, ART["Olena"]), ajar, doors)
    moment("goodbye", "The floor opens under a silent robot",
           f'<g transform="rotate(14 130 470)">{at(130, 492, robot("Crypto King", "x100!"))}</g>', front=dropped)


# ---- above the description of the public bot, without words for all languages
# Telegram takes only pictures: after a change make description.png from the
# SVG in a browser, 640x360

def draw_description(t):
    scene = (house(t["wall"], [("Taras", 430), ("Amina", 512), ("Ivan", 590)]) + pit(t) + bubble("")
             + at(130, 432, ART["Olena"]) + '<rect x="78" y="436" width="104" height="9" fill="#e2492a"/>')
    body = (f'<path d="M0 0h640v360H0z" fill="{t["sky"]}"/><circle cx="96" cy="62" r="34" fill="{t["moon"]}"/>'
            + at(20, -55, scene, .86))
    picture("../profile/description", 640, 360, body, "A guest waits at the door, friends are inside.", radius=0)


# ---- the other readmes

def draw_banner(name, theme, t, lines, body, label):
    size = 60
    top = 160 + size * .36 - (len(lines) - 1) * size * .56
    picture(f"{name}-{theme}", 1280, 320, f'<path d="M0 0h1280v320H0z" fill="{t["sky"]}"/>' + body
            + headline(lines, 62, top, size, t["text"]), label)


def cloud(x, y, scale, color):
    return at(x, y, f'<path d="M-250 60a58 58 0 0 1 14-114 92 92 0 0 1 158-52A118 118 0 0 1 136-74 78 78 0 0 1 262-12 40 40 0 0 1 250 60z" fill="{color}"/>', scale)


def draw_others(theme, t):
    shelf = "".join(f'<circle cx="{790 + i * 46}" cy="{272 + i % 2 * 8}" r="40"/>' for i in range(8))
    small = house(t["wall"], [("Taras", 430), ("Amina", 512), ("Ivan", 590)])
    draw_banner("cloud", theme, t, ["No server,", "no domain"],
                cloud(700, 96, .3, t["far"]) + cloud(1200, 70, .36, t["far"])
                + cloud(960, 262, 1.16, t["cloud"]) + at(716, 6, small, .53) + f'<g fill="{t["cloud"]}">{shelf}</g>',
                "A house with a party inside stands on a cloud.")

    colors, windows = ["#7a4fd0", "#e2492a", "#14a39a", "#c4457f"], ""
    for i in range(24):
        x, y = 676 + i % 8 * 66, 60 + i // 8 * 58
        if i * 7 % 5 < 2 or i == 12:
            windows += at(x, y, f'<rect width="60" height="46" rx="6" fill="#ffd765"/><path d="M12 46v-14a18 18 0 0 1 36 0v14z" fill="{colors[i % 4]}"/>'
                          f'<circle cx="24" cy="30" r="5" fill="#fff"/><circle cx="37" cy="30" r="5" fill="#fff"/><circle cx="25" cy="30" r="2.300" fill="{INK}"/><circle cx="38" cy="30" r="2.300" fill="{INK}"/>', .9)
        else:
            windows += at(x, y, '<rect width="60" height="46" rx="6" fill="#6a559b"/><path d="M0 6a6 6 0 0 1 6-6h22q0 30-18 46H6a6 6 0 0 1-6-6zM60 6a6 6 0 0 0-6-6H32q0 30 18 46h4a6 6 0 0 0 6-6z" fill="#8f78bd"/>', .9)
    draw_banner("public", theme, t, ["One bot", "for everybody"],
                f'<path d="M650 340V42l286-36 286 36v298z" fill="{INK if theme == "light" else "#3b2668"}"/>{windows}'
                '<path d="M808 238h92v90h-92zM960 238h144v90H960z" fill="#fff0c2"/><path d="M808 308h92v20h-92zM960 308h144v20H960z" fill="#f2b879"/>'
                f'<rect x="900" y="238" width="60" height="90" fill="#ffd765"/><path d="M900 238l24 10v90h-24z" fill="#14a39a"/><circle cx="917" cy="290" r="3.500" fill="#ffc21a"/>'
                + at(1010, 318, ART["Ivan"], .6) + at(1062, 318, ART["Amina"], .6) + at(854, 318, ART["Taras"], .6),
                "A big building. Many windows are lit, people live there.")

    hole = '<path d="M-92-46l34-30 40 14 34-24 48 22 34 44-22 34 14 34-52 26-38-16-46 20-40-30 8-38z" fill="#12081f"/>'
    draw_banner("security", theme, t, ["Found a hole", "in the door?"],
                f'<path d="M690-20h520v360H690z" fill="{t["wall"]}"/><path d="M730-20h440v360H730z" fill="#14a39a"/>'
                '<rect x="766" y="26" width="368" height="330" rx="14" fill="#0f857e"/><circle cx="1140" cy="186" r="15" fill="#ffc21a"/>'
                + at(950, 176, f'{hole}<clipPath id="hole"><path d="M-92-46l34-30 40 14 34-24 48 22 34 44-22 34 14 34-52 26-38-16-46 20-40-30 8-38z"/></clipPath>'
                     f'<g clip-path="url(#hole)">{at(4, 146, ART["Hot Deals 24"], 1.35)}</g>', 1.32),
                "A robot looks through a hole in a door.")


# ---- numbers of the steps, like on a house

def draw_numbers():
    for i, color in enumerate(STEPS):
        body = (f'<rect x="1.500" y="1.500" width="57" height="57" rx="13" fill="{color}" stroke="#a98be6" stroke-width="3"/>'
                + letters(str(i + 1), 30, 41, 31, "#fff", anchor="middle"))
        picture(f"step-{i + 1}", 60, 60, body, f"Step {i + 1}", radius=14)


for theme, colors in THEMES.items():
    draw_hero(theme, colors)
    draw_moments(theme, colors)
    draw_others(theme, colors)
draw_numbers()
draw_description(THEMES["light"])
