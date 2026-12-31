#!/usr/bin/env python3
"""ランキングCSVから発表用の TOP 10 画像（1920x1080 PNG）を生成する。

ORBISTA の OGP を参考にした、明るいパステルカラーのポップなデザイン。
既定では総合ランキングとボカロ曲ランキングの2枚を output/ に出力する。
右側には各ランキングの TOP10 楽曲に関連する歌唱動画のうち、最も再生数が
多い動画のサムネイルを掲載する。

Pillow で 2 倍サイズに描画してから縮小し、文字や角丸を滑らかにしている。
フォント（M PLUS Rounded 1c）とサムネイルは初回のみネットワークから取得し、
output/.cache/ にキャッシュする。
"""

import argparse
import csv
import math
import os
import random
import re
import shutil
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_OUT_DIR = BASE_DIR / "output"
CACHE_DIR = DEFAULT_OUT_DIR / ".cache"
FONT_DIR = CACHE_DIR / "fonts"
THUMB_DIR = CACHE_DIR / "thumbnails"

W, H = 1920, 1080
S = 2  # supersampling factor


# ---------------------------------------------------------------------------
# colors
# ---------------------------------------------------------------------------
def hexc(value, alpha=255):
    value = value.lstrip("#")
    return (
        int(value[0:2], 16),
        int(value[2:4], 16),
        int(value[4:6], 16),
        alpha,
    )


INK = hexc("#352b5c")
INK_SOFT = hexc("#5a4f7d")
MUTED = hexc("#6b6190")
FAINT = hexc("#8579ab")
WHITE = hexc("#ffffff")
ACCENT = hexc("#8f7bf0")
ACCENT_STRONG = hexc("#6a4fd6")
PINK = hexc("#ff8fba")
PINK_DEEP = hexc("#e95598")
PINK_SOFT = hexc("#ffe4f1")
LEMON = hexc("#ffd75e")
LEMON_SOFT = hexc("#fff6c4")
LEMON_DEEP = hexc("#ffb347")
MINT = hexc("#64d6a8")
MINT_SOFT = hexc("#ddfbea")
BLUE = hexc("#6ecff0")
BLUE_SOFT = hexc("#ddf7ff")
LAVENDER = hexc("#b49bff")
LAVENDER_SOFT = hexc("#efe7ff")

RAINBOW = (
    (255, 111, 165),
    (255, 215, 94),
    (180, 155, 255),
    (110, 207, 240),
    (100, 214, 168),
)
TITLE_GRADIENT = ((255, 111, 165), (143, 123, 240), (63, 184, 232))
TOP3_COLORS = {
    1: {"badge": ((255, 224, 122), (255, 172, 61)), "text": hexc("#5b3b00")},
    2: {"badge": ((180, 155, 255), (124, 107, 240)), "text": WHITE},
    3: {"badge": ((255, 159, 196), (255, 111, 165)), "text": WHITE},
}


# ---------------------------------------------------------------------------
# fonts
# ---------------------------------------------------------------------------
FONT_BASE_URL = "https://raw.githubusercontent.com/google/fonts/main/ofl/mplusrounded1c/"
FONT_URLS = {
    "medium": "MPLUSRounded1c-Medium.ttf",
    "bold": "MPLUSRounded1c-Bold.ttf",
    "extrabold": "MPLUSRounded1c-ExtraBold.ttf",
    "black": "MPLUSRounded1c-Black.ttf",
}
FALLBACK_JP_FONTS = [
    "/usr/share/fonts/opentype/ipafont-gothic/ipagp.ttf",
    "/usr/share/fonts/opentype/ipafont-gothic/ipag.ttf",
    "/usr/share/fonts/truetype/fonts-japanese-gothic.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJKjp-Regular.otf",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
]

FONT_FILES = {}
_FONT_CACHE = {}


def download_file(url, dest, timeout=40):
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "millipro-ranking-image/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as response, open(tmp, "wb") as f:
        shutil.copyfileobj(response, f)
    os.replace(tmp, dest)


def find_local_font(filename):
    roots = [
        FONT_DIR,
        Path.home() / ".local" / "share" / "fonts",
        Path.home() / ".fonts",
        Path("/usr/local/share/fonts"),
        Path("/usr/share/fonts"),
    ]
    for root in roots:
        if not root.exists():
            continue
        direct = root / filename
        if direct.is_file():
            return direct
        try:
            hit = next(root.rglob(filename), None)
        except OSError:
            hit = None
        if hit is not None:
            return hit
    return None


def ensure_fonts():
    """M PLUS Rounded 1c を探し、なければ output/.cache/fonts に取得する。"""
    global FONT_FILES
    FONT_DIR.mkdir(parents=True, exist_ok=True)
    paths = {}
    missing = False
    for weight, filename in FONT_URLS.items():
        found = find_local_font(filename)
        if found is None:
            target = FONT_DIR / filename
            try:
                print(f"フォントを取得中: {filename}")
                download_file(FONT_BASE_URL + filename, target)
                found = target
            except Exception as exc:  # network unavailable etc.
                print(f"警告: フォント {filename} を取得できませんでした（{exc}）")
                found = None
        if found is None:
            missing = True
        paths[weight] = found
    if missing:
        fallback = next(
            (Path(p) for p in FALLBACK_JP_FONTS if Path(p).is_file()),
            None,
        )
        if fallback is None:
            raise RuntimeError(
                "日本語フォントが見つかりません。M PLUS Rounded 1c を "
                f"{FONT_DIR} に置くか、日本語フォントをインストールしてください。"
            )
        print(f"システムフォントで代替します: {fallback}")
        for weight in paths:
            if paths[weight] is None:
                paths[weight] = fallback
    FONT_FILES = paths


def get_font(weight, size):
    key = (weight, int(round(size * S)))
    if key not in _FONT_CACHE:
        path = FONT_FILES.get(weight) or FONT_FILES.get("medium")
        _FONT_CACHE[key] = ImageFont.truetype(str(path), key[1])
    return _FONT_CACHE[key]


# ---------------------------------------------------------------------------
# generic helpers
# ---------------------------------------------------------------------------
def mix(c1, c2, t):
    return tuple(int(round(a + (b - a) * t)) for a, b in zip(c1, c2))


def interpolate_colors(colors, t):
    t = max(0.0, min(1.0, t))
    if len(colors) == 2:
        return mix(colors[0], colors[1], t)
    scaled = t * (len(colors) - 1)
    segment = min(int(scaled), len(colors) - 2)
    local_t = scaled - segment
    return mix(colors[segment], colors[segment + 1], local_t)


def linear_gradient_rgb(w, h, colors, horizontal=True):
    colors = [c[:3] for c in colors]
    if horizontal:
        strip = Image.new("RGB", (max(1, w), 1))
        px = strip.load()
        for x in range(max(1, w)):
            px[x, 0] = interpolate_colors(colors, x / max(1, w - 1))
        return strip.resize((max(1, w), max(1, h)), Image.Resampling.NEAREST)
    strip = Image.new("RGB", (1, max(1, h)))
    px = strip.load()
    for y in range(max(1, h)):
        px[0, y] = interpolate_colors(colors, y / max(1, h - 1))
    return strip.resize((max(1, w), max(1, h)), Image.Resampling.NEAREST)


def rounded_gradient_image(w, h, radius, colors, horizontal=True, outline=None, outline_width=1):
    w = max(1, int(round(w)))
    h = max(1, int(round(h)))
    grad = linear_gradient_rgb(w, h, colors, horizontal=horizontal).convert("RGBA")
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, w - 1, h - 1),
        radius=max(0, int(round(radius))),
        fill=255,
    )
    grad.putalpha(mask)
    if outline is not None:
        od = ImageDraw.Draw(grad)
        od.rounded_rectangle(
            (0, 0, w - 1, h - 1),
            radius=max(0, int(round(radius))),
            outline=outline,
            width=max(1, int(round(outline_width))),
        )
    return grad


def paste_rounded_gradient(
    canvas, x, y, w, h, radius, colors, horizontal=True, outline=None, outline_width=1
):
    img = rounded_gradient_image(
        w * S,
        h * S,
        radius * S,
        colors,
        horizontal=horizontal,
        outline=outline,
        outline_width=outline_width * S,
    )
    canvas.alpha_composite(img, (int(round(x * S)), int(round(y * S))))


def soft_shadow(canvas, x, y, w, h, radius, color=(90, 62, 160, 46), blur=18, offset=(0, 10)):
    margin = int(round(blur * 3 * S))
    bw = int(round(w * S))
    bh = int(round(h * S))
    layer = Image.new("RGBA", (bw + 2 * margin, bh + 2 * margin), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    ld.rounded_rectangle(
        (margin, margin, margin + bw - 1, margin + bh - 1),
        radius=int(round(radius * S)),
        fill=color,
    )
    layer = layer.filter(ImageFilter.GaussianBlur(blur * S))
    px = int(round((x + offset[0]) * S)) - margin
    py = int(round((y + offset[1]) * S)) - margin
    canvas.alpha_composite(layer, (px, py))


def composite_with_shadow(
    canvas, img, center_x, center_y, shadow_color=(90, 62, 160, 90), blur=10, offset=(0, 7), rotate=0
):
    if rotate:
        img = img.rotate(rotate, resample=Image.Resampling.BICUBIC, expand=True)
    alpha = img.getchannel("A")
    shadow_alpha = alpha.point(lambda a: int(a * shadow_color[3] / 255))
    shadow = Image.new("RGBA", img.size, shadow_color[:3] + (255,))
    shadow.putalpha(shadow_alpha)
    shadow = shadow.filter(ImageFilter.GaussianBlur(blur * S))
    x = int(round(center_x * S - img.width / 2))
    y = int(round(center_y * S - img.height / 2))
    canvas.alpha_composite(shadow, (x + int(round(offset[0] * S)), y + int(round(offset[1] * S))))
    canvas.alpha_composite(img, (x, y))


# ---------------------------------------------------------------------------
# text helpers
# ---------------------------------------------------------------------------
def measure(text, size, weight="medium", tracking=0.0):
    font = get_font(weight, size)
    if not text:
        return 0.0
    if tracking:
        return (sum(font.getlength(ch) for ch in text) + tracking * S * (len(text) - 1)) / S
    return font.getlength(text) / S


def draw_text(draw, x, y, text, size, fill, weight="medium", anchor="lm", max_width=None, min_size=10):
    if max_width is not None:
        while size > min_size and measure(text, size, weight) > max_width:
            size -= 1
    font = get_font(weight, size)
    draw.text((int(round(x * S)), int(round(y * S))), text, font=font, fill=fill, anchor=anchor)
    return size


def draw_tracked_text(draw, x, y, text, size, fill, weight="bold", tracking=1.0, align="left"):
    font = get_font(weight, size)
    total = measure(text, size, weight, tracking=tracking)
    if align == "center":
        x -= total / 2
    elif align == "right":
        x -= total
    cursor = x
    for ch in text:
        draw.text((int(round(cursor * S)), int(round(y * S))), ch, font=font, fill=fill, anchor="lm")
        cursor += (font.getlength(ch) + tracking * S) / S
    return total


def draw_rich_text_line(canvas, x, y_center, text, size, weight="extrabold", solid=None, gradient=None, pad=4):
    """Visual-bbox centered text segment; supports horizontal gradient fill."""
    font = get_font(weight, size)
    bbox = font.getbbox(text, anchor="ls")
    pad_px = pad * S
    w = int(bbox[2] - bbox[0]) + pad_px * 2
    h = int(bbox[3] - bbox[1]) + pad_px * 2
    mask = Image.new("L", (w, h), 0)
    md = ImageDraw.Draw(mask)
    md.text((pad_px - bbox[0], pad_px - bbox[1]), text, font=font, fill=255, anchor="ls")
    if gradient is not None:
        block = linear_gradient_rgb(w, h, gradient, horizontal=True).convert("RGBA")
    else:
        block = Image.new("RGBA", (w, h), solid)
    block.putalpha(mask)
    px = int(round(x * S)) - pad_px
    py = int(round(y_center * S)) - h // 2
    canvas.alpha_composite(block, (px, py))
    return (bbox[2] - bbox[0]) / S


NO_START_CHARS = set("、。，．・：；？！）］｝】」』〉》ーぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮヵヶ")


def wrap_lines(text, size, weight, max_width):
    tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9'’\-\.]*|.", text)
    merged = []
    for token in tokens:
        if merged and token and all(ch in NO_START_CHARS for ch in token):
            merged[-1] += token
        else:
            merged.append(token)
    lines = []
    current = ""
    for token in merged:
        candidate = current + token
        if current and measure(candidate, size, weight) > max_width:
            lines.append(current)
            current = token
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines


def fit_wrapped_lines(text, weight, max_width, max_lines=2, sizes=(28, 26, 24, 22, 20, 19, 18, 17, 16)):
    fallback = None
    for size in sizes:
        lines = wrap_lines(text, size, weight, max_width)
        if len(lines) <= max_lines:
            return size, lines
        fallback = (size, lines)
    return fallback


# ---------------------------------------------------------------------------
# shapes & decorations
# ---------------------------------------------------------------------------
def draw_pill(draw, x, y, w, h, fill, outline=None, width=1):
    draw.rounded_rectangle(
        (int(round(x * S)), int(round(y * S)), int(round((x + w) * S)), int(round((y + h) * S))),
        radius=int(round(h * S / 2)),
        fill=fill,
        outline=outline,
        width=max(1, int(round(width * S))),
    )


def star_points(cx, cy, r_outer, r_inner, points=4, rotation=-math.pi / 2):
    pts = []
    for i in range(points * 2):
        angle = rotation + i * math.pi / points
        r = r_outer if i % 2 == 0 else r_inner
        pts.append((cx + math.cos(angle) * r, cy + math.sin(angle) * r))
    return pts


def draw_sparkle(draw, cx, cy, size, fill, points=4, inner=0.26, rotation=-math.pi / 2):
    pts = star_points(cx * S, cy * S, size * S, size * inner * S, points=points, rotation=rotation)
    draw.polygon(pts, fill=fill)


def draw_circle(draw, cx, cy, radius, fill=None, outline=None, width=1):
    draw.ellipse(
        (
            (cx - radius) * S,
            (cy - radius) * S,
            (cx + radius) * S,
            (cy + radius) * S,
        ),
        fill=fill,
        outline=outline,
        width=max(1, int(round(width * S))),
    )


# ---------------------------------------------------------------------------
# background & sky decorations
# ---------------------------------------------------------------------------
def make_background():
    base = linear_gradient_rgb(
        W * S,
        H * S,
        [hexc("#fff7ef")[:3], hexc("#fbf2ff")[:3], hexc("#e8f7ff")[:3]],
        horizontal=False,
    ).convert("RGBA")

    # large dreamy pastel blobs
    blobs = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    bd = ImageDraw.Draw(blobs)
    blob_specs = [
        (-170, -120, 720, 500, (255, 190, 220, 170)),
        (1310, -200, 2160, 460, (185, 232, 255, 185)),
        (-80, 360, 660, 1040, (255, 243, 185, 150)),
        (1320, 330, 2060, 1060, (224, 212, 255, 175)),
        (560, 760, 1480, 1280, (255, 214, 235, 120)),
        (-120, 700, 420, 1180, (204, 247, 228, 150)),
    ]
    for x1, y1, x2, y2, color in blob_specs:
        bd.ellipse((x1, y1, x2, y2), fill=color)
    blobs = blobs.filter(ImageFilter.GaussianBlur(120))
    blobs = blobs.resize((W * S, H * S), Image.Resampling.BICUBIC)
    base = Image.alpha_composite(base, blobs)

    # subtle sunburst rays from the top center (ORBISTA-like festival glow)
    rays = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rays)
    cx, cy = 960, 60
    radius = 1450
    ray_count = 44
    for i in range(ray_count):
        start = -math.pi * 0.98 + i * (math.pi * 1.96 / ray_count)
        width = (math.pi * 1.96 / ray_count) * 0.44
        pts = [
            (cx, cy),
            (cx + math.cos(start) * radius, cy + math.sin(start) * radius),
            (cx + math.cos(start + width) * radius, cy + math.sin(start + width) * radius),
        ]
        rd.polygon(pts, fill=(255, 232, 160, 30))
    rays = rays.resize((W * S, H * S), Image.Resampling.BICUBIC)
    base = Image.alpha_composite(base, rays)

    return base


def draw_bunting(canvas):
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    colors = [(110, 207, 240), (255, 215, 94), (255, 143, 186), (180, 155, 255), (100, 214, 168)]
    n_flags = 23
    string_color = hexc("#b9a8ea")

    def string_y(x):
        t = x / W
        return 14 + 22 * math.sin(math.pi * t)

    # string
    pts = [(x * S, string_y(x) * S) for x in range(0, W + 1, 8)]
    d.line(pts, fill=string_color, width=int(round(2.2 * S)), joint="curve")

    # small bead circles along the string
    for i in range(n_flags + 1):
        x = W * (i / n_flags)
        y = string_y(x)
        r = 3.4
        d.ellipse(
            ((x - r) * S, (y - 10) * S, (x + r) * S, (y - 10 + 2 * r) * S),
            fill=hexc("#fffdf8"),
            outline=colors[i % len(colors)],
            width=int(round(2 * S)),
        )

    # pennants
    for i in range(n_flags):
        x = W * ((i + 0.5) / n_flags)
        y = string_y(x)
        half = 13.5
        height = 27
        x1 = (i / n_flags) * W + 8
        x2 = ((i + 1) / n_flags) * W - 8
        top_y = string_y((x1 + x2) / 2)
        d.polygon(
            [(x1 * S, top_y * S), (x2 * S, top_y * S), (x * S, (top_y + height) * S)],
            fill=colors[i % len(colors)],
        )
        # subtle highlight strip on the left edge
        d.line(
            [(x1 * S, (top_y + 1) * S), (x * S, (top_y + height - 1) * S)],
            fill=(255, 255, 255, 120),
            width=int(round(2 * S)),
        )

    canvas.alpha_composite(layer)


def draw_planet(canvas, cx, cy, radius):
    size_w, size_h = 260, 200
    layer = Image.new("RGBA", (size_w * S, size_h * S), (0, 0, 0, 0))
    c = (layer.width / 2, layer.height / 2)

    def ring_layer(arc=False):
        ring = Image.new("RGBA", layer.size, (0, 0, 0, 0))
        rd = ImageDraw.Draw(ring)
        rx, ry = 88 * S, 24 * S
        box = (c[0] - rx, c[1] - ry, c[0] + rx, c[1] + ry)
        if arc:
            rd.arc(box, start=0, end=180, fill=hexc("#ffd1e8"), width=int(round(4.5 * S)))
        else:
            rd.ellipse(box, outline=hexc("#ffc3e1"), width=int(round(4.5 * S)))
        return ring.rotate(-22, resample=Image.Resampling.BICUBIC, center=c)

    # back ring
    back = ring_layer(arc=False)
    layer = Image.alpha_composite(layer, back)

    # planet gradient
    d = radius * 2 * S
    planet = linear_gradient_rgb(
        d,
        d,
        [hexc("#b49bff")[:3], hexc("#d9b8ff")[:3], hexc("#ffb5da")[:3]],
        horizontal=False,
    ).convert("RGBA")
    mask = Image.new("L", (d, d), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, d - 1, d - 1), fill=255)
    planet.putalpha(mask)
    layer.alpha_composite(planet, (int(c[0] - d / 2), int(c[1] - d / 2)))

    # glossy highlight
    highlight = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    hd = ImageDraw.Draw(highlight)
    hx = c[0] - radius * 0.32 * S
    hy = c[1] - radius * 0.34 * S
    hr = radius * 0.34 * S
    hd.ellipse((hx - hr, hy - hr * 0.75, hx + hr, hy + hr * 0.75), fill=(255, 255, 255, 110))
    highlight = highlight.filter(ImageFilter.GaussianBlur(2 * S))
    layer = Image.alpha_composite(layer, highlight)

    # front ring arc
    front = ring_layer(arc=True)
    layer = Image.alpha_composite(layer, front)

    layer = layer.rotate(-18, resample=Image.Resampling.BICUBIC, expand=True)
    px = int(round(cx * S - layer.width / 2))
    py = int(round(cy * S - layer.height / 2))
    canvas.alpha_composite(layer, (px, py))


def draw_confetti_and_stars(canvas):
    rng = random.Random(20261230)
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    palette = [
        hexc("#ff8fba", 225),
        hexc("#ffd75e", 235),
        hexc("#6ecff0", 220),
        hexc("#b49bff", 220),
        hexc("#64d6a8", 220),
        hexc("#ffffff", 235),
    ]

    # hand-placed sparkles in the header sky
    sparkles = [
        (902, 58, 9, LEMON),
        (1070, 152, 6, PINK),
        (1210, 62, 13, WHITE),
        (1375, 108, 7, LEMON),
        (1500, 54, 10, BLUE),
        (1556, 160, 8, LAVENDER),
        (812, 158, 7, BLUE),
        (960, 180, 5, PINK),
        (1792, 172, 8, LEMON),
        (1818, 206, 6, MINT),
        (24, 152, 7, PINK),
        (38, 182, 5, BLUE),
    ]
    for cx, cy, size, color in sparkles:
        draw_sparkle(d, cx, cy, size, color)

    # confetti pieces in the header band (avoid header text and sticker zones)
    header_zones = [
        (40, 36, 820, 202),  # kicker + title + chips
        (1605, 30, 1815, 202),  # TOP 10 sticker
    ]
    placed = 0
    attempts = 0
    while placed < 26 and attempts < 800:
        attempts += 1
        x = rng.uniform(20, W - 20)
        y = rng.uniform(28, 198)
        if any(x1 <= x <= x2 and y1 <= y <= y2 for x1, y1, x2, y2 in header_zones):
            continue
        # keep the planet area mostly clear
        if math.hypot(x - 1845, y - 86) < 80:
            continue
        color = rng.choice(palette)
        kind = rng.choice(["dot", "rect", "ring", "sparkle"])
        size = rng.uniform(4.5, 9.5)
        if kind == "dot":
            draw_circle(d, x, y, size * 0.42, fill=color)
        elif kind == "ring":
            draw_circle(d, x, y, size * 0.55, outline=color, width=1.8)
        elif kind == "sparkle":
            draw_sparkle(d, x, y, size * 0.95, color)
        else:
            angle = rng.uniform(-55, 55)
            w, h = size * 1.25, size * 0.55
            cos_a, sin_a = math.cos(math.radians(angle)), math.sin(math.radians(angle))
            corners = [(-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)]
            pts = [
                ((x + px * cos_a - py * sin_a) * S, (y + px * sin_a + py * cos_a) * S)
                for px, py in corners
            ]
            d.polygon(pts, fill=color)
        placed += 1

    # a few pieces near the bottom corners around the footer
    for cx, cy, size, color, kind in [
        (32, 1040, 11, PINK, "sparkle"),
        (70, 1062, 5, BLUE, "dot"),
        (1884, 1040, 10, LEMON, "sparkle"),
        (1846, 1062, 5, MINT, "dot"),
        (1600, 1050, 5, LAVENDER, "dot"),
        (360, 1058, 4, LEMON, "dot"),
    ]:
        if kind == "sparkle":
            draw_sparkle(d, cx, cy, size, color)
        else:
            draw_circle(d, cx, cy, size, fill=color)

    canvas.alpha_composite(layer)


# ---------------------------------------------------------------------------
# thumbnail loading & polaroid
# ---------------------------------------------------------------------------
def ensure_thumbnail(video_id):
    THUMB_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = THUMB_DIR / f"{video_id}.jpg"
    if cache_path.is_file() and cache_path.stat().st_size > 2000:
        return cache_path
    errors = []
    for name in ("maxresdefault", "sddefault", "hqdefault"):
        url = f"https://i.ytimg.com/vi/{video_id}/{name}.jpg"
        try:
            download_file(url, cache_path, timeout=30)
            if cache_path.stat().st_size > 2000:
                return cache_path
        except Exception as exc:
            errors.append(f"{name}: {exc}")
    raise RuntimeError(
        f"動画 {video_id} のサムネイルを取得できませんでした。\n  " + "\n  ".join(errors)
    )


def center_crop_resize(im, target_w, target_h):
    src_ratio = im.width / im.height
    dst_ratio = target_w / target_h
    if src_ratio > dst_ratio:
        new_w = int(round(im.height * dst_ratio))
        x0 = (im.width - new_w) // 2
        im = im.crop((x0, 0, x0 + new_w, im.height))
    elif src_ratio < dst_ratio:
        new_h = int(round(im.width / dst_ratio))
        y0 = (im.height - new_h) // 2
        im = im.crop((0, y0, im.width, y0 + new_h))
    return im.resize((target_w, target_h), Image.Resampling.LANCZOS)


def build_polaroid(thumb_path):
    """白フチのポラロイド風サムネイルを 2x 解像度で組み立てる。"""
    frame_w, frame_h = 338, 196
    pad = 7
    img_w, img_h = frame_w - pad * 2, 182
    frame = Image.new("RGBA", (frame_w * S, frame_h * S), (0, 0, 0, 0))
    fd = ImageDraw.Draw(frame)
    fd.rounded_rectangle(
        (0, 0, frame_w * S - 1, frame_h * S - 1),
        radius=17 * S,
        fill=WHITE,
        outline=hexc("#e6dcff"),
        width=int(round(1.5 * S)),
    )
    try:
        thumb = Image.open(thumb_path).convert("RGB")
    except Exception as exc:
        raise RuntimeError(f"サムネイル画像を開けませんでした: {thumb_path} ({exc})") from exc
    thumb = center_crop_resize(thumb, img_w * S, img_h * S).convert("RGBA")
    mask = Image.new("L", thumb.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, thumb.width - 1, thumb.height - 1), radius=11 * S, fill=255
    )
    thumb.putalpha(mask)
    frame.alpha_composite(thumb, (pad * S, pad * S))
    return frame


# ---------------------------------------------------------------------------
# data
# ---------------------------------------------------------------------------
def load_ranking(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        row["rank"] = int(row["rank"])
        row["performances"] = int(row["performances"])
        row["videos"] = int(row["videos"])
        row["members"] = int(row["members"])
    return rows


def read_as_of():
    path = BASE_DIR / "output" / "ranking.md"
    if path.exists():
        text = path.read_text(encoding="utf-8")
        match = re.search(r"集計日時:\s*(.+)", text)
        if match:
            return match.group(1).strip()
    return "2026-12-30 10:52 UTC"


# ---------------------------------------------------------------------------
# header
# ---------------------------------------------------------------------------
def draw_kicker(canvas, draw, x, y):
    label = "MILLIPRO 2026 / SINGING RANKING"
    size = 13
    tracking = 1.25
    text_w = measure(label, size, "extrabold", tracking=tracking)
    h = 32
    w = 17 * 2 + 7 + 9 + text_w
    soft_shadow(canvas, x, y, w, h, h / 2, color=(90, 62, 160, 36), blur=8, offset=(0, 4))
    draw_pill(draw, x, y, w, h, WHITE, outline=hexc("#e9e0ff"), width=1.5)
    draw_circle(draw, x + 17 + 3.5, y + h / 2, 3.8, fill=PINK)
    draw_tracked_text(
        draw,
        x + 17 + 7 + 9,
        y + h / 2,
        label,
        size,
        ACCENT_STRONG,
        weight="extrabold",
        tracking=tracking,
    )
    return w


def draw_header_title(canvas, x, y_center, prefix, accent, suffix, size=54):
    cursor = x
    w = draw_rich_text_line(canvas, cursor, y_center, prefix, size, weight="extrabold", solid=INK)
    cursor += w + 16
    w = draw_rich_text_line(
        canvas, cursor, y_center, accent, size, weight="extrabold", gradient=TITLE_GRADIENT
    )
    cursor += w + 2
    w = draw_rich_text_line(canvas, cursor, y_center, suffix, size, weight="extrabold", solid=INK)
    return cursor + w - x


def draw_chips(draw, x, y, chips):
    cursor = x
    h = 30
    size = 13.5
    for chip in chips:
        label = chip["label"]
        dot = chip["color"]
        bg = chip["bg"]
        text_w = measure(label, size, "bold")
        w = 14 + 7 + 7 + text_w + 15
        draw_pill(draw, cursor, y, w, h, bg, outline=hexc("#e6dcff"), width=1.2)
        draw_circle(draw, cursor + 14 + 3.5, y + h / 2, 3.8, fill=dot)
        draw_text(draw, cursor + 14 + 7 + 7, y + h / 2 - 0.5, label, size, INK_SOFT, weight="bold")
        cursor += w + 10
    return cursor - x


def build_top10_sticker():
    """キラッとした「TOP 10」の星型シール（2x）を作る。"""
    size = 210
    img = Image.new("RGBA", (size * S, size * S), (0, 0, 0, 0))
    cx = cy = size * S / 2

    # outer white border starburst
    outer_pts = star_points(cx, cy, 93 * S, 86 * S, points=24)
    ImageDraw.Draw(img).polygon(outer_pts, fill=WHITE)

    # inner gradient starburst
    grad = linear_gradient_rgb(
        size * S,
        size * S,
        [hexc("#ffe27a")[:3], hexc("#ffd75e")[:3], hexc("#ffb1c8")[:3]],
        horizontal=False,
    ).convert("RGBA")
    mask = Image.new("L", (size * S, size * S), 0)
    inner_pts = star_points(cx, cy, 86 * S, 79 * S, points=24)
    ImageDraw.Draw(mask).polygon(inner_pts, fill=255)
    grad.putalpha(mask)
    img = Image.alpha_composite(img, grad)

    d = ImageDraw.Draw(img)
    # little decorative sparkles on the sticker
    draw_sparkle(d, cx / S - 54, cy / S - 22, 6.5, hexc("#ffffff"))
    draw_sparkle(d, cx / S + 54, cy / S + 27, 5.5, hexc("#ffffff"))
    draw_circle(d, cx / S + 46, cy / S - 42, 3.2, fill=hexc("#ffffff"))

    # text
    draw_text(d, cx / S, cy / S - 20, "TOP", 18, hexc("#5b4388"), weight="extrabold", anchor="mm")
    draw_text(d, cx / S, cy / S + 15, "10", 47, INK, weight="black", anchor="mm")
    return img


def draw_header(canvas, draw, preset):
    draw_kicker(canvas, draw, 64, 49)

    title_y = 123
    draw_header_title(canvas, 66, title_y, "2026年", preset["title_accent"], "ランキング", size=54)

    draw_chips(draw, 64, 162, preset["chips"])

    sticker = build_top10_sticker()
    composite_with_shadow(
        canvas,
        sticker,
        1704,
        120,
        shadow_color=(90, 62, 160, 77),
        blur=10,
        offset=(0, 7),
        rotate=-7,
    )


# ---------------------------------------------------------------------------
# ranking table
# ---------------------------------------------------------------------------
def row_positions():
    return {
        "row_x": 80,
        "row_w": 1340,
        "rows_top": 270,
        "row_h": 66,
        "row_gap": 7,
        "rank_cx": 124,
        "song_x": 168,
        "song_max": 330,
        "artist_x": 516,
        "artist_max": 200,
        "bar_x": 746,
        "bar_w": 260,
        "count_right": 1108,
        "videos_cx": 1208,
        "members_cx": 1330,
        "header_y": 250,
    }


def draw_table_header(draw, pos):
    color = hexc("#8b7fae")
    size = 13.5
    y = pos["header_y"]
    draw_text(draw, pos["rank_cx"], y, "順位", size, color, weight="bold", anchor="mm")
    draw_text(draw, pos["song_x"], y, "曲名", size, color, weight="bold")
    draw_text(draw, pos["artist_x"], y, "アーティスト", size, color, weight="bold")
    draw_text(
        draw,
        (pos["bar_x"] + pos["count_right"]) / 2,
        y,
        "歌唱回数",
        size,
        color,
        weight="bold",
        anchor="mm",
    )
    draw_text(draw, pos["videos_cx"], y, "動画数", size, color, weight="bold", anchor="mm")
    draw_text(draw, pos["members_cx"], y, "メンバー数", size, color, weight="bold", anchor="mm")


def draw_ranking_rows(canvas, draw, rows, pos):
    top10 = rows[:10]
    max_perf = max(r["performances"] for r in top10)
    row_x, row_w = pos["row_x"], pos["row_w"]
    row_h, row_gap = pos["row_h"], pos["row_gap"]
    rows_top = pos["rows_top"]

    for i, row in enumerate(top10):
        rank = row["rank"]
        y = rows_top + i * (row_h + row_gap)
        cy = y + row_h / 2

        if rank == 1:
            colors = (hexc("#fff4bf")[:3], hexc("#fffbef")[:3])
            outline = hexc("#ffd75e")
            fill_mode = "gradient"
        elif rank == 2:
            colors = (hexc("#f1ebff")[:3], hexc("#fbfaff")[:3])
            outline = hexc("#cdbcff")
            fill_mode = "gradient"
        elif rank == 3:
            colors = (hexc("#ffeef6")[:3], hexc("#fffbfd")[:3])
            outline = hexc("#ffc1dc")
            fill_mode = "gradient"
        else:
            if i % 2 == 0:
                colors = (hexc("#fbf9ff")[:3], hexc("#fbf9ff")[:3])
            else:
                colors = (hexc("#ffffff")[:3], hexc("#ffffff")[:3])
            outline = hexc("#ece4ff")
            fill_mode = "solid"

        if fill_mode == "gradient":
            paste_rounded_gradient(
                canvas,
                row_x,
                y,
                row_w,
                row_h,
                18,
                colors,
                horizontal=True,
                outline=outline,
                outline_width=1.6,
            )
        else:
            draw.rounded_rectangle(
                (row_x * S, y * S, (row_x + row_w) * S, (y + row_h) * S),
                radius=18 * S,
                fill=colors[0] + (255,),
                outline=outline,
                width=int(round(1.4 * S)),
            )

        # rank badge
        badge_w, badge_h = 46, 44
        bx = pos["rank_cx"] - badge_w / 2
        by = cy - badge_h / 2
        if rank in TOP3_COLORS:
            spec = TOP3_COLORS[rank]
            paste_rounded_gradient(
                canvas,
                bx,
                by,
                badge_w,
                badge_h,
                14,
                spec["badge"],
                horizontal=True,
            )
            rank_color = spec["text"]
            rank_weight = "black"
        else:
            draw.rounded_rectangle(
                (bx * S, by * S, (bx + badge_w) * S, (by + badge_h) * S),
                radius=14 * S,
                fill=hexc("#efe7ff"),
                outline=hexc("#e2d6ff"),
                width=int(round(1.4 * S)),
            )
            rank_color = ACCENT_STRONG
            rank_weight = "extrabold"

        draw_text(draw, pos["rank_cx"], cy + 0.5, str(rank), 21, rank_color, weight=rank_weight, anchor="mm")

        # song & artist
        draw_text(
            draw,
            pos["song_x"],
            cy - 0.5,
            row["song"],
            25,
            INK,
            weight="bold",
            anchor="lm",
            max_width=pos["song_max"],
            min_size=17,
        )
        draw_text(
            draw,
            pos["artist_x"],
            cy,
            row["artist"],
            17,
            MUTED,
            weight="medium",
            anchor="lm",
            max_width=pos["artist_max"],
            min_size=13,
        )

        # progress bar
        bar_x = pos["bar_x"]
        bar_w = pos["bar_w"]
        bar_h = 13
        draw.rounded_rectangle(
            (bar_x * S, (cy - bar_h / 2) * S, (bar_x + bar_w) * S, (cy + bar_h / 2) * S),
            radius=bar_h * S / 2,
            fill=hexc("#efe9fb"),
        )
        fill_w = max(10.0, bar_w * row["performances"] / max_perf)
        if rank == 1:
            bar_colors = ((255, 207, 87), (255, 158, 66))
        elif rank == 2:
            bar_colors = ((172, 152, 255), (110, 207, 240))
        elif rank == 3:
            bar_colors = ((255, 143, 186), (255, 178, 107))
        else:
            bar_colors = ((143, 123, 240), (110, 207, 240))
        paste_rounded_gradient(
            canvas, bar_x, cy - bar_h / 2, fill_w, bar_h, bar_h / 2, bar_colors, horizontal=True
        )

        # performance count
        unit = "回"
        unit_size = 14
        unit_w = measure(unit, unit_size, "bold")
        draw_text(
            draw,
            pos["count_right"] - unit_w - 4,
            cy + 0.5,
            f"{row['performances']}",
            27,
            INK,
            weight="extrabold",
            anchor="rm",
        )
        draw_text(
            draw,
            pos["count_right"],
            cy + 3,
            unit,
            unit_size,
            MUTED,
            weight="bold",
            anchor="rm",
        )

        # videos / members
        draw_text(
            draw,
            pos["videos_cx"],
            cy,
            f"{row['videos']}本",
            16.5,
            INK_SOFT,
            weight="bold",
            anchor="mm",
        )
        draw_text(
            draw,
            pos["members_cx"],
            cy,
            f"{row['members']}名",
            16.5,
            INK_SOFT,
            weight="bold",
            anchor="mm",
        )


# ---------------------------------------------------------------------------
# sidebar (featured video + snapshot)
# ---------------------------------------------------------------------------
def draw_sidebar(canvas, draw, featured, rows, x, top, width, featured_h, snapshot_h):
    gap = 14

    # --- featured panel background ---
    soft_shadow(canvas, x, top, width, featured_h, 28, color=(90, 62, 160, 26), blur=14, offset=(0, 6))
    paste_rounded_gradient(
        canvas,
        x,
        top,
        width,
        featured_h,
        28,
        (hexc("#f8f1ff")[:3], hexc("#eaf7ff")[:3]),
        horizontal=False,
        outline=hexc("#e6d9ff"),
        outline_width=2,
    )

    cx = x + width / 2
    inner_x = x + 22
    inner_w = width - 44

    # little corner decorations
    draw_sparkle(draw, x + width - 26, top + 26, 8, LEMON)
    draw_sparkle(draw, x + 27, top + 32, 5.5, PINK)
    # tiny star trio at the bottom edge
    bottom_star_y = top + featured_h - 26
    draw_circle(draw, cx - 34, bottom_star_y, 2.6, fill=PINK)
    draw_sparkle(draw, cx, bottom_star_y, 7.5, LEMON)
    draw_circle(draw, cx + 34, bottom_star_y, 2.6, fill=BLUE)

    # pill label
    label = "TOP10楽曲 最多再生動画"
    label_size = 14
    label_w = measure(label, label_size, "extrabold")
    pill_w = 16 * 2 + 10 + 8 + label_w
    pill_h = 32
    pill_x = cx - pill_w / 2
    pill_y = top + 22
    paste_rounded_gradient(
        canvas,
        pill_x,
        pill_y,
        pill_w,
        pill_h,
        pill_h / 2,
        ((232, 93, 158), (124, 95, 230)),
        horizontal=True,
    )
    draw = ImageDraw.Draw(canvas)
    # play triangle icon
    tx = pill_x + 16
    ty = pill_y + pill_h / 2
    draw.polygon(
        [
            ((tx) * S, (ty - 5.5) * S),
            ((tx + 9) * S, ty * S),
            ((tx) * S, (ty + 5.5) * S),
        ],
        fill=WHITE,
    )
    draw_text(
        draw,
        tx + 10 + 8,
        ty - 0.5,
        label,
        label_size,
        WHITE,
        weight="extrabold",
        anchor="lm",
    )

    # polaroid thumbnail
    thumb_center_y = top + 182
    polaroid = build_polaroid(ensure_thumbnail(featured["video_id"]))
    composite_with_shadow(
        canvas,
        polaroid,
        cx,
        thumb_center_y,
        shadow_color=(90, 62, 160, 96),
        blur=11,
        offset=(0, 8),
        rotate=-2.0,
    )
    draw = ImageDraw.Draw(canvas)

    # video title (max 2 lines)
    title_max_width = inner_w
    title_size, title_lines = fit_wrapped_lines(
        featured["title"], "bold", title_max_width, max_lines=2, sizes=(28, 26, 24, 22, 21, 20, 19, 18, 17, 16)
    )
    title_block_center = top + 338
    line_gap = title_size * 0.34
    total_h = len(title_lines) * title_size + (len(title_lines) - 1) * line_gap
    first_y = title_block_center - total_h / 2 + title_size / 2
    for i, line in enumerate(title_lines):
        draw_text(
            draw,
            cx,
            first_y + i * (title_size + line_gap),
            line,
            title_size,
            INK,
            weight="bold",
            anchor="mm",
        )

    # subtitle / channel
    draw_text(
        draw,
        cx,
        title_block_center + 44,
        featured["subtitle"],
        15,
        MUTED,
        weight="bold",
        anchor="mm",
        max_width=inner_w,
        min_size=12,
    )

    # views bubble
    bubble_y = title_block_center + 62
    bubble_h = 72
    soft_shadow(canvas, inner_x, bubble_y, inner_w, bubble_h, 18, color=(90, 62, 160, 26), blur=10, offset=(0, 5))
    draw.rounded_rectangle(
        (
            inner_x * S,
            bubble_y * S,
            (inner_x + inner_w) * S,
            (bubble_y + bubble_h) * S,
        ),
        radius=18 * S,
        fill=WHITE,
        outline=hexc("#ebe1ff"),
        width=int(round(1.4 * S)),
    )
    # play circle
    pcx = inner_x + 38
    pcy = bubble_y + bubble_h / 2
    paste_rounded_gradient(
        canvas, pcx - 21, pcy - 21, 42, 42, 21, ((255, 111, 165), (143, 123, 240)), horizontal=True
    )
    draw = ImageDraw.Draw(canvas)
    draw.polygon(
        [
            ((pcx - 4) * S, (pcy - 7.5) * S),
            ((pcx + 8) * S, pcy * S),
            ((pcx - 4) * S, (pcy + 7.5) * S),
        ],
        fill=WHITE,
    )
    # views text
    tx = inner_x + 70
    draw_text(
        draw,
        tx,
        bubble_y + 22,
        "YouTube 再生数",
        11.5,
        FAINT,
        weight="bold",
        anchor="lm",
    )
    views_str = f"{featured['views']:,}"
    draw_text(
        draw,
        tx,
        bubble_y + 46,
        views_str,
        25,
        INK,
        weight="extrabold",
        anchor="lm",
    )
    draw_text(
        draw,
        tx + measure(views_str, 25, "extrabold") + 5,
        bubble_y + 50,
        "回再生",
        12.5,
        MUTED,
        weight="bold",
        anchor="lm",
    )

    # --- snapshot panel ---
    snap_y = top + featured_h + gap
    soft_shadow(canvas, x, snap_y, width, snapshot_h, 26, color=(90, 62, 160, 26), blur=12, offset=(0, 6))
    paste_rounded_gradient(
        canvas,
        x,
        snap_y,
        width,
        snapshot_h,
        26,
        (hexc("#fff6c4")[:3], hexc("#ffe8f2")[:3], hexc("#e8f2ff")[:3]),
        horizontal=True,
        outline=hexc("#f0e3ff"),
        outline_width=2,
    )
    draw = ImageDraw.Draw(canvas)
    draw_sparkle(draw, x + 24, snap_y + 24, 7, WHITE)
    draw_sparkle(draw, x + width - 26, snap_y + 34, 5.5, WHITE)
    draw_tracked_text(
        draw,
        cx,
        snap_y + 30,
        "RANKING SNAPSHOT",
        10.5,
        hexc("#7a5bc7"),
        weight="extrabold",
        tracking=1.5,
        align="center",
    )

    stats = [
        (f"{len(rows):,}", "楽曲"),
        (f"{sum(r['performances'] for r in rows):,}", "歌唱イベント"),
        ("12", "メンバー"),
    ]
    col_w = width / 3
    for idx, (value, label) in enumerate(stats):
        col_cx = x + col_w * (idx + 0.5)
        draw_text(draw, col_cx, snap_y + 84, value, 26, INK, weight="black", anchor="mm")
        draw_text(draw, col_cx, snap_y + 113, label, 11.5, MUTED, weight="bold", anchor="mm")
        if idx < 2:
            line_x = x + col_w * (idx + 1)
            draw.line(
                [(line_x * S, (snap_y + 68) * S), (line_x * S, (snap_y + 122) * S)],
                fill=hexc("#dccdf1"),
                width=int(round(1.4 * S)),
            )

    # small date/condition strip
    draw.line(
        [(inner_x * S, (snap_y + 138) * S), ((inner_x + inner_w) * S, (snap_y + 138) * S)],
        fill=hexc("#e6d6f5"),
        width=int(round(1.2 * S)),
    )
    draw_text(
        draw,
        cx,
        snap_y + 164,
        "2026.01.01 – 12.30 ／ 抽出信頼度 0.5 以上",
        11.5,
        MUTED,
        weight="bold",
        anchor="mm",
        max_width=inner_w,
        min_size=10,
    )


# ---------------------------------------------------------------------------
# main rendering
# ---------------------------------------------------------------------------
def render_ranking(output_path, preset, rows, as_of):
    canvas = make_background()

    # sky decorations (behind everything else)
    draw_planet(canvas, 1847, 86, 43)
    draw_bunting(canvas)
    draw_confetti_and_stars(canvas)

    # header
    draw = ImageDraw.Draw(canvas)
    draw_header(canvas, draw, preset)

    # main white card
    card_x, card_y, card_w, card_h = 48, 210, 1824, 816
    soft_shadow(canvas, card_x, card_y, card_w, card_h, 34, color=(90, 62, 160, 54), blur=24, offset=(0, 16))
    canvas_draw = ImageDraw.Draw(canvas)
    canvas_draw.rounded_rectangle(
        (
            card_x * S,
            card_y * S,
            (card_x + card_w) * S,
            (card_y + card_h) * S,
        ),
        radius=34 * S,
        fill=WHITE,
        outline=hexc("#eee5ff"),
        width=int(round(1.6 * S)),
    )

    # rainbow accent line near the top of the card
    paste_rounded_gradient(
        canvas,
        card_x + 36,
        card_y + 13,
        card_w - 72,
        6,
        3,
        RAINBOW,
        horizontal=True,
    )

    draw = ImageDraw.Draw(canvas)
    pos = row_positions()

    # sidebar first (right), table header & rows on the left
    draw_sidebar(
        canvas,
        draw,
        preset["featured"],
        rows,
        x=1446,
        top=234,
        width=394,
        featured_h=538,
        snapshot_h=214,
    )
    draw = ImageDraw.Draw(canvas)
    draw_table_header(draw, pos)
    draw_ranking_rows(canvas, draw, rows, pos)
    draw = ImageDraw.Draw(canvas)

    # footer
    draw_text(
        draw,
        64,
        1052,
        preset["footer_left"],
        12.5,
        hexc("#7c719d"),
        weight="bold",
        anchor="lm",
        max_width=1250,
        min_size=10,
    )
    draw_text(
        draw,
        1856,
        1052,
        f"集計時点: {as_of}",
        12.5,
        hexc("#7c719d"),
        weight="bold",
        anchor="rm",
    )

    # downsample for clean anti-aliasing
    final = canvas.resize((W, H), Image.Resampling.LANCZOS).convert("RGB")
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    final.save(output_path, "PNG", optimize=True)
    return output_path


def build_presets():
    chip = lambda label, color, bg: {"label": label, "color": color, "bg": bg}
    # featured video: 各ランキングのTOP10楽曲に紐づく歌唱動画のうち最多再生のもの
    # （2026-12-31 時点の YouTube 再生数で選定）
    overall_featured = {
        "video_id": "ssvo2Umq0sc",
        "title": "夜明けと蛍",
        "subtitle": "小廻こま（cover） ／ n-buna",
        "views": 3028065,
    }
    vocaloid_featured = {
        "video_id": "nfc7qZJ4wPo",
        "title": "【say the word on beat】リズムに合わせてボカロを歌ってみた！？",
        "subtitle": "小廻こま ／ ヒバナ を含む動画",
        "views": 7779022,
    }
    return {
        "overall": {
            "input": BASE_DIR / "output" / "ranking_overall.csv",
            "output_name": "ranking_top10.png",
            "title_accent": "歌唱楽曲",
            "chips": [
                chip("タレント12チャンネル対象", PINK, PINK_SOFT),
                chip("2026.01.01 – 12.30", BLUE, BLUE_SOFT),
                chip("抽出信頼度 0.5 以上", MINT, MINT_SOFT),
            ],
            "footer_left": "集計条件: タレント12チャンネル・抽出信頼度0.5以上・クイズ動画除外 ／ 出典: YouTube・note・うたわくポータル",
            "featured": overall_featured,
        },
        "vocaloid": {
            "input": BASE_DIR / "output" / "ranking_vocaloid.csv",
            "output_name": "ranking_vocaloid_top10.png",
            "title_accent": "ボカロ曲",
            "chips": [
                chip("ボカロ曲部門", LEMON, LEMON_SOFT),
                chip("タレント12チャンネル対象", PINK, PINK_SOFT),
                chip("2026.01.01 – 12.30", BLUE, BLUE_SOFT),
            ],
            "footer_left": "集計条件: タレント12チャンネル・ボカロ曲（is_vocaloid=1）・抽出信頼度0.5以上 ／ 出典: YouTube・note・うたわくポータル",
            "featured": vocaloid_featured,
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--preset",
        choices=["overall", "vocaloid", "all"],
        default="all",
        help="出力するランキング（既定: all = 総合とボカロ）",
    )
    parser.add_argument(
        "--out-dir",
        default=str(DEFAULT_OUT_DIR),
        help="出力ディレクトリ（既定: output/）",
    )
    args = parser.parse_args()

    ensure_fonts()
    as_of = read_as_of()
    presets = build_presets()
    selected = list(presets) if args.preset == "all" else [args.preset]

    for key in selected:
        preset = presets[key]
        rows = load_ranking(preset["input"])
        out_path = Path(args.out_dir) / preset["output_name"]
        render_ranking(out_path, preset, rows, as_of)
        print(f"出力完了: {out_path} ({min(10, len(rows))}件)")


if __name__ == "__main__":
    main()
