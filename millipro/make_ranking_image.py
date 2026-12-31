#!/usr/bin/env python3
"""ミリプロ人気曲ランキングの発表用画像（1920x1080 PNG）を生成する。

ORBISTA の OGP を参考にした明るいパステル×ポップなデザイン。
総合ランキングとボカロ曲ランキングの2枚を output/ に出力する。

- 1位は大きく、2位→3位→4位→5位以降の順にカードサイズを段階的に縮小
- 5位〜10位は同じサイズのカード（3列×2段）
- 各曲カードに、その曲の歌唱動画のうち最多再生の横動画（Shortを除く）のサムネイルを掲載
- ツリー投稿用に、採用動画のタイムスタンプ付きリンク一覧（Markdown）も出力

Pillow で2倍サイズに描画してから縮小し、文字や角丸を滑らかにしている。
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
INK_SOFT = hexc("#574b7c")
MUTED = hexc("#6f6494")
FAINT = hexc("#8d82ad")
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

# 各順位のアクセント（数字グラデーション・バッジ・ライン）
RANK_GRADIENTS = {
    1: ((255, 203, 84), (255, 139, 92)),
    2: ((180, 155, 255), (124, 107, 240)),
    3: ((255, 159, 196), (255, 111, 165)),
    4: ((111, 224, 186), (54, 185, 145)),
    5: ((121, 205, 245), (63, 166, 232)),
    6: ((180, 155, 255), (124, 107, 240)),
    7: ((255, 159, 196), (255, 111, 165)),
    8: ((255, 210, 122), (255, 166, 77)),
    9: ((111, 224, 186), (54, 185, 145)),
    10: ((188, 174, 255), (143, 123, 240)),
}
RANK_SOLIDS = {
    1: hexc("#f09a3e"),
    2: hexc("#6f5bd8"),
    3: hexc("#e14f8f"),
    4: hexc("#2fa982"),
    5: hexc("#3f9bc9"),
    6: hexc("#6f5bd8"),
    7: hexc("#e14f8f"),
    8: hexc("#e6903f"),
    9: hexc("#2fa982"),
    10: hexc("#7c6bd8"),
}
RANK_SOFTS = {
    1: hexc("#fff3d6"),
    2: hexc("#efeaff"),
    3: hexc("#ffe9f2"),
    4: hexc("#e3fbf1"),
    5: hexc("#e6f5fd"),
    6: hexc("#efeaff"),
    7: hexc("#ffe9f2"),
    8: hexc("#fff3df"),
    9: hexc("#e3fbf1"),
    10: hexc("#f0ecff"),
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
    req = urllib.request.Request(url, headers={"User-Agent": "millipro-ranking-image/2.0"})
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
        fallback = next((Path(p) for p in FALLBACK_JP_FONTS if Path(p).is_file()), None)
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
        ImageDraw.Draw(grad).rounded_rectangle(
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


def soft_shadow(canvas, x, y, w, h, radius, color=(90, 62, 160, 42), blur=14, offset=(0, 8)):
    margin = int(round(blur * 3 * S))
    bw = int(round(w * S))
    bh = int(round(h * S))
    layer = Image.new("RGBA", (bw + 2 * margin, bh + 2 * margin), (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(
        (margin, margin, margin + bw - 1, margin + bh - 1),
        radius=int(round(radius * S)),
        fill=color,
    )
    layer = layer.filter(ImageFilter.GaussianBlur(blur * S))
    px = int(round((x + offset[0]) * S)) - margin
    py = int(round((y + offset[1]) * S)) - margin
    canvas.alpha_composite(layer, (px, py))


def draw_card(canvas, x, y, w, h, radius, fill=WHITE, outline=hexc("#ece3ff"), outline_width=1.8, shadow=True):
    if shadow:
        soft_shadow(canvas, x, y, w, h, radius, color=(90, 62, 160, 38), blur=13, offset=(0, 7))
    d = ImageDraw.Draw(canvas)
    d.rounded_rectangle(
        (x * S, y * S, (x + w) * S, (y + h) * S),
        radius=int(round(radius * S)),
        fill=fill,
        outline=outline,
        width=max(1, int(round(outline_width * S))),
    )
    return d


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
            lines.append(current.strip())
            current = token.lstrip()
        else:
            current = candidate
    if current.strip():
        lines.append(current.strip())
    if not lines:
        lines = [text.strip()]

    # 2行に折り返す場合は、文字数・幅がなるべく均等になる位置で改行する
    if len(lines) == 2:
        best = None
        for i in range(1, len(merged)):
            line1 = "".join(merged[:i]).strip()
            line2 = "".join(merged[i:]).strip()
            if not line1 or not line2:
                continue
            w1, w2 = measure(line1, size, weight), measure(line2, size, weight)
            if w1 <= max_width and w2 <= max_width:
                score = abs(w1 - w2)
                if best is None or score < best[0]:
                    best = (score, [line1, line2])
        if best is not None:
            lines = best[1]
    return lines


def fit_wrapped_lines(text, weight, max_width, max_lines=2, sizes=(40, 38, 36, 34, 32, 30, 28, 26, 24, 22)):
    fallback = None
    for size in sizes:
        lines = wrap_lines(text, size, weight, max_width)
        if len(lines) <= max_lines:
            return size, lines
        fallback = (size, lines)
    size, lines = fallback
    # それでも収まらない場合は末尾を省略する
    extra = "".join(lines[max_lines - 1:])
    while extra and measure(extra + "…", size, weight) > max_width:
        extra = extra[:-1]
    return size, lines[: max_lines - 1] + [extra + "…"]


def draw_wrapped(draw, x, center_y, lines, size, fill, weight="bold", align="left", line_gap=0.30):
    gap = size * line_gap
    total = len(lines) * size + max(0, len(lines) - 1) * gap
    first = center_y - total / 2 + size / 2
    for i, line in enumerate(lines):
        yy = first + i * (size + gap)
        if align == "center":
            draw_text(draw, x, yy, line, size, fill, weight=weight, anchor="mm")
        else:
            draw_text(draw, x, yy, line, size, fill, weight=weight, anchor="lm")


def draw_rank_number(canvas, draw, x, y_center, rank, size, suffix_size=None, anchor="left", suffix_color=None):
    if suffix_size is None:
        suffix_size = max(14, size * 0.28)
    if suffix_color is None:
        suffix_color = INK_SOFT
    number = str(rank)
    w = measure(number, size, "black")
    suffix_w = measure("位", suffix_size, "extrabold")
    total = w + 2 + suffix_w
    if anchor == "center":
        x = x - total / 2
    draw_rich_text_line(canvas, x, y_center, number, size, weight="black", gradient=RANK_GRADIENTS[rank])
    draw_text(draw, x + w + 3, y_center + size * 0.20, "位", suffix_size, suffix_color, weight="extrabold", anchor="lm")
    return total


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
        ((cx - radius) * S, (cy - radius) * S, (cx + radius) * S, (cy + radius) * S),
        fill=fill,
        outline=outline,
        width=max(1, int(round(width * S))),
    )


def draw_play_icon(draw, cx, cy, size, fill=WHITE):
    pts = [
        ((cx - size * 0.30) * S, (cy - size * 0.48) * S),
        ((cx + size * 0.52) * S, cy * S),
        ((cx - size * 0.30) * S, (cy + size * 0.48) * S),
    ]
    draw.polygon(pts, fill=fill)


# ---------------------------------------------------------------------------
# background & sky decorations
# ---------------------------------------------------------------------------
def make_background():
    base = linear_gradient_rgb(
        W * S,
        H * S,
        [hexc("#fff8ef")[:3], hexc("#fbf1ff")[:3], hexc("#e8f7ff")[:3]],
        horizontal=False,
    ).convert("RGBA")

    blobs = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    bd = ImageDraw.Draw(blobs)
    blob_specs = [
        (-170, -120, 720, 500, (255, 190, 220, 170)),
        (1230, -200, 2160, 520, (185, 232, 255, 185)),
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

    rays = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rays)
    cx, cy = 960, 30
    radius = 1500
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
    n_flags = 24
    string_color = hexc("#b9a8ea")

    def string_y(x):
        t = x / W
        return 5 + 17 * math.sin(math.pi * t)

    pts = [(x * S, string_y(x) * S) for x in range(0, W + 1, 8)]
    d.line(pts, fill=string_color, width=int(round(2.0 * S)), joint="curve")

    for i in range(n_flags + 1):
        x = W * (i / n_flags)
        y = string_y(x) - 7
        r = 3.0
        d.ellipse(
            ((x - r) * S, (y - r) * S, (x + r) * S, (y + r) * S),
            fill=hexc("#fffdf8"),
            outline=colors[i % len(colors)],
            width=int(round(1.8 * S)),
        )

    for i in range(n_flags):
        x1 = (i / n_flags) * W + 9
        x2 = ((i + 1) / n_flags) * W - 9
        x = (x1 + x2) / 2
        top_y = string_y((x1 + x2) / 2)
        height = 22
        d.polygon(
            [(x1 * S, top_y * S), (x2 * S, top_y * S), (x * S, (top_y + height) * S)],
            fill=colors[i % len(colors)],
        )
        d.line(
            [(x1 * S, (top_y + 1) * S), (x * S, (top_y + height - 1) * S)],
            fill=(255, 255, 255, 110),
            width=int(round(1.8 * S)),
        )
    canvas.alpha_composite(layer)


def draw_planet(canvas, cx, cy, radius):
    size = int(radius * 3.1 * S)
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    c = size / 2

    def ring_layer(arc=False):
        ring = Image.new("RGBA", layer.size, (0, 0, 0, 0))
        rd = ImageDraw.Draw(ring)
        rx, ry = radius * 2.0 * S, radius * 0.55 * S
        box = (c - rx, c - ry, c + rx, c + ry)
        if arc:
            rd.arc(box, start=0, end=180, fill=hexc("#ffd1e8"), width=int(round(radius * 0.11 * S)))
        else:
            rd.ellipse(box, outline=hexc("#ffc3e1"), width=int(round(radius * 0.11 * S)))
        return ring.rotate(-22, resample=Image.Resampling.BICUBIC, center=(c, c))

    layer = Image.alpha_composite(layer, ring_layer(False))
    d = radius * 2 * S
    planet = linear_gradient_rgb(
        d, d,
        [hexc("#b49bff")[:3], hexc("#d9b8ff")[:3], hexc("#ffb5da")[:3]],
        horizontal=False,
    ).convert("RGBA")
    mask = Image.new("L", (d, d), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, d - 1, d - 1), fill=255)
    planet.putalpha(mask)
    layer.alpha_composite(planet, (int(c - d / 2), int(c - d / 2)))

    highlight = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    hd = ImageDraw.Draw(highlight)
    hx = c - radius * 0.32 * S
    hy = c - radius * 0.34 * S
    hr = radius * 0.34 * S
    hd.ellipse((hx - hr, hy - hr * 0.75, hx + hr, hy + hr * 0.75), fill=(255, 255, 255, 110))
    highlight = highlight.filter(ImageFilter.GaussianBlur(2 * S))
    layer = Image.alpha_composite(layer, highlight)
    layer = Image.alpha_composite(layer, ring_layer(True))
    layer = layer.rotate(-16, resample=Image.Resampling.BICUBIC, expand=True)
    canvas.alpha_composite(layer, (int(round(cx * S - layer.width / 2)), int(round(cy * S - layer.height / 2))))


def draw_sky_decor(canvas):
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    sparkles = [
        (884, 70, 8.5, LEMON),
        (1048, 134, 6, PINK),
        (1218, 78, 11, WHITE),
        (1330, 42, 7, LEMON),
        (1358, 148, 6.5, BLUE),
        (748, 148, 6, BLUE),
        (918, 146, 5, PINK),
        (1396, 174, 5, MINT),
        (14, 120, 5, PINK),
        (1906, 112, 6, LEMON),
        (1230, 122, 4.5, LAVENDER),
    ]
    for cx, cy, size, color in sparkles:
        draw_sparkle(d, cx, cy, size, color)
    canvas.alpha_composite(layer)


# ---------------------------------------------------------------------------
# thumbnails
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


def paste_thumbnail(canvas, video_id, x, y, w, h, radius=14, views=None, play_badge=True):
    soft_shadow(canvas, x, y, w, h, radius, color=(66, 44, 120, 70), blur=8, offset=(0, 5))
    path = ensure_thumbnail(video_id)
    try:
        im = Image.open(path).convert("RGB")
    except Exception as exc:
        raise RuntimeError(f"サムネイル画像を開けませんでした: {path} ({exc})") from exc
    target_w, target_h = int(round(w * S)), int(round(h * S))
    im = center_crop_resize(im, target_w, target_h).convert("RGBA")
    mask = Image.new("L", (target_w, target_h), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, target_w - 1, target_h - 1), radius=int(round(radius * S)), fill=255
    )
    im.putalpha(mask)
    canvas.alpha_composite(im, (int(round(x * S)), int(round(y * S))))
    d = ImageDraw.Draw(canvas)
    # subtle white frame
    d.rounded_rectangle(
        (x * S, y * S, (x + w) * S, (y + h) * S),
        radius=int(round(radius * S)),
        outline=(255, 255, 255, 235),
        width=int(round(2.2 * S)),
    )
    if play_badge:
        r = 12 if w > 300 else (10 if w > 220 else 8)
        pcx = x + w - r - 8
        pcy = y + h - r - 8
        d.ellipse(
            ((pcx - r) * S, (pcy - r) * S, (pcx + r) * S, (pcy + r) * S),
            fill=hexc("#ffffff"),
        )
        draw_play_icon(d, pcx + r * 0.12, pcy, r * 1.05, fill=RANK_SOLIDS[1])
    if views is not None:
        label = f"{views:,}回再生"
        fs = 14
        tw = measure(label, fs, "bold")
        pill_w = 34 + tw + 14
        pill_h = 30
        px = x + 12
        py = y + h - pill_h - 12
        draw_pill(d, px, py, pill_w, pill_h, hexc("#352b5c"))
        draw_play_icon(d, px + 17, py + pill_h / 2, 10, fill=LEMON)
        draw_text(d, px + 29, py + pill_h / 2 - 0.5, label, fs, WHITE, weight="bold", anchor="lm")


# ---------------------------------------------------------------------------
# data
# ---------------------------------------------------------------------------
# 各曲の歌唱動画のうち YouTube 再生数が最多の横動画（Short除外、2026-12-31 時点）。
# 値は (video_id, 再生数, 再生開始秒, リンク一覧用のメモ)。
# 横動画のカバーがない曲は、その曲を歌っている横動画（歌枠・初配信・3Dお披露目など）から選定。
# 両ランキングの上位10曲（重複曲は同じ動画）で15動画すべて別動画になるよう調整している。
HIGHLIGHTS = {
    "overall": {
        "夜明けと蛍": ("ssvo2Umq0sc", 3028065, None, "小廻こま / カバー動画"),
        "IRIS OUT": ("pb4bJ6x8oSg", 178421, 4041, "夕霧レイ / 初配信"),
        "セレナーデ": ("dJoLignQRJI", 607612, None, "雨夜リズ / カバー動画"),
        "少女レイ": ("N6iEdW5cpzk", 249159, 1056, "音ノ乃のの / 歌枠"),
        "ロミオとシンデレラ": ("MxrnywtLkR0", 809212, None, "あくび・でもんすぺーど / カバー動画"),
        "ワールドイズマイン": ("gFYHMAmcO8Q", 280183, None, "甘狼このみ / カバー動画"),
        "天ノ弱": ("N1Kq4eA-LEc", 1469600, None, "海琳あおい / カバー動画"),
        "スピカ": ("q3tEzgAzLso", 870674, None, "小廻こま / カバー動画"),
        "プロポーズ": ("DD882w-CWFI", 173149, 4572, "音ノ乃のの / 歌枠"),
        "怪獣の花唄": ("cphW85uNiuI", 777864, None, "夕霧レイ / カバー動画"),
    },
    "vocaloid": {
        "夜明けと蛍": ("ssvo2Umq0sc", 3028065, None, "小廻こま / カバー動画"),
        "少女レイ": ("N6iEdW5cpzk", 249159, 1056, "音ノ乃のの / 歌枠"),
        "ロミオとシンデレラ": ("MxrnywtLkR0", 809212, None, "あくび・でもんすぺーど / カバー動画"),
        "ワールドイズマイン": ("gFYHMAmcO8Q", 280183, None, "甘狼このみ / カバー動画"),
        "天ノ弱": ("N1Kq4eA-LEc", 1469600, None, "海琳あおい / カバー動画"),
        "シャルル": ("AInQgd85za4", 143207, 3039, "音ノ瀬らこ / 歌枠"),
        "ブリキノダンス": ("n352wHV8CgM", 215300, 1321, "音ノ乃のの / 歌枠"),
        "アンノウン・マザーグース": ("WjtcVv76D4s", 163574, 174, "眠雲ツクリ / 3Dお披露目配信"),
        "ヒバナ": ("hWBXe9Kz740", 113078, 1995, "音ノ乃のの / 歌枠"),
        "フォニイ": ("4QLgCAymgI0", 156381, 3045, "海琳あおい / 初配信"),
    },
}


def load_ranking(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        row["rank"] = int(row["rank"])
        row["performances"] = int(row["performances"])
        row["videos"] = int(row["videos"])
        row["members"] = int(row["members"])
    return rows


def attach_highlights(rows, preset_key):
    mapping = HIGHLIGHTS[preset_key]
    top = rows[:10]
    for row in top:
        if row["song"] not in mapping:
            raise RuntimeError(
                f"曲「{row['song']}」の再生数最多動画が HIGHLIGHTS[{preset_key!r}] にありません。"
            )
        video_id, views, start_sec, note = mapping[row["song"]]
        row["video_id"] = video_id
        row["views"] = views
        row["start_sec"] = start_sec
        row["video_note"] = note
    return top


def format_timestamp(seconds):
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}"


def write_links_file(output_path, preset, rows, as_of):
    top = attach_highlights(rows, preset["key"])
    lines = [
        f"# ミリプロ人気曲ランキング {preset['links_title']}",
        "",
        f"- 集計時点: {as_of}",
        "- 動画はすべて横動画（Short除外）。時間付きリンクは該当曲の歌唱開始位置です。",
        "",
    ]
    for row in top:
        ts = f"（{format_timestamp(row['start_sec'])}〜）" if row["start_sec"] is not None else ""
        url = f"https://youtu.be/{row['video_id']}"
        if row["start_sec"] is not None:
            url += f"?t={row['start_sec']}"
        lines.append(
            f"- **{row['rank']}位 {row['song']} / {row['artist']}** — {row['video_note']}{ts}"
        )
        lines.append(f"  {url}")
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output_path


def read_as_of():
    path = BASE_DIR / "output" / "ranking.md"
    if path.exists():
        text = path.read_text(encoding="utf-8")
        match = re.search(r"集計日時:\s*(.+)", text)
        if match:
            return match.group(1).strip()
    return "2026-12-30 10:52 UTC"


# ---------------------------------------------------------------------------
# cards
# ---------------------------------------------------------------------------
def draw_accent_bar(canvas, x, y, w, rank, h=5):
    paste_rounded_gradient(
        canvas, x, y, w, h, h / 2, RANK_GRADIENTS[rank], horizontal=True
    )


def draw_hero_card(canvas, row, x, y, w, h):
    rank = row["rank"]
    d = draw_card(canvas, x, y, w, h, 30, fill=hexc("#fffdfa"), outline=hexc("#f0e2c8"), outline_width=2.2)
    paste_rounded_gradient(canvas, x + 26, y + 15, w - 52, 6, 3, RAINBOW, horizontal=True)

    paste_thumbnail(
        canvas,
        row["video_id"],
        x + 20,
        y + 30,
        428,
        241,
        radius=18,
        views=row["views"],
        play_badge=True,
    )

    d = ImageDraw.Draw(canvas)
    draw_rank_number(canvas, d, x + 26, y + 342, rank, 132, suffix_size=40, suffix_color=INK_SOFT)

    # 1位バッジ
    badge_x, badge_y, badge_w, badge_h = x + 190, y + 306, 248, 82
    d = ImageDraw.Draw(canvas)
    d.rounded_rectangle(
        (badge_x * S, badge_y * S, (badge_x + badge_w) * S, (badge_y + badge_h) * S),
        radius=24 * S,
        fill=RANK_SOFTS[rank],
        outline=hexc("#ffe3a6"),
        width=int(round(1.6 * S)),
    )
    draw_sparkle(d, badge_x + badge_w - 24, badge_y + 23, 9, hexc("#ffc94a"))
    draw_sparkle(d, badge_x + 24, badge_y + badge_h - 21, 6, hexc("#ff9ec4"))
    draw_text(
        d, badge_x + badge_w / 2, badge_y + 27,
        "ミリプロの歌みたで", 15.5, MUTED, weight="bold", anchor="mm",
    )
    draw_text(
        d, badge_x + badge_w / 2, badge_y + 54,
        "1番歌われた曲", 22, RANK_SOLIDS[rank], weight="black", anchor="mm",
    )

    # title / artist
    title_max_w = w - 52
    title_size, lines = fit_wrapped_lines(
        row["song"], "extrabold", title_max_w, max_lines=2,
        sizes=(50, 48, 46, 44, 42, 40, 38, 36, 34, 32, 30),
    )
    draw_wrapped(d, x + 26, y + 454, lines, title_size, INK, weight="extrabold", align="left")
    draw_text(
        d, x + 26, y + 514, row["artist"], 23, MUTED, weight="bold",
        anchor="lm", max_width=title_max_w, min_size=16,
    )

    # divider
    d.line(
        [((x + 26) * S, (y + 538) * S), ((x + w - 26) * S, (y + 538) * S)],
        fill=hexc("#ece4fb"), width=int(round(1.4 * S)),
    )

    # stats
    stats = [
        (f"{row['performances']}回", "歌唱回数", hexc("#ffeef6")),
        (f"{row['members']}人", "歌ったメンバー", hexc("#eef0ff")),
        (f"{row['videos']}本", "歌唱動画", hexc("#e6fbf3")),
    ]
    gap = 10
    bw = (title_max_w - gap * 2) / 3
    by = y + 552
    bh = 96
    for i, (value, label, bg) in enumerate(stats):
        bx = x + 26 + i * (bw + gap)
        d.rounded_rectangle(
            (bx * S, by * S, (bx + bw) * S, (by + bh) * S),
            radius=18 * S,
            fill=bg,
            outline=hexc("#f1e8fb"),
            width=int(round(1.2 * S)),
        )
        draw_text(d, bx + bw / 2, by + 34, value, 31, INK, weight="black", anchor="mm")
        draw_text(d, bx + bw / 2, by + 70, label, 12.5, MUTED, weight="bold", anchor="mm")

    # info panel
    px, py, pw, ph = x + 20, y + 664, w - 40, 196
    paste_rounded_gradient(
        canvas, px, py, pw, ph, 22,
        (hexc("#f8f2ff")[:3], hexc("#eaf7ff")[:3]),
        horizontal=True, outline=hexc("#e6d9fa"), outline_width=1.6,
    )
    d = ImageDraw.Draw(canvas)
    draw_sparkle(d, px + pw - 26, py + 26, 8, WHITE)
    draw_sparkle(d, px + pw - 44, py + 42, 5, LEMON)
    draw_tracked_text(d, px + 22, py + 28, "ABOUT THIS RANKING", 10.5, hexc("#7a5bc7"), weight="extrabold", tracking=1.4)
    rows_info = [
        ("対象", "ミリプロ タレント12チャンネル"),
        ("抽出", "歌唱判定 信頼度 0.5 以上"),
        ("除外", "クイズ・テスト系動画"),
        ("期間", "2026.01.01 – 12.30"),
    ]
    for i, (label, value) in enumerate(rows_info):
        ry = py + 68 + i * 32
        draw_text(d, px + 24, ry, label, 12.5, ACCENT_STRONG, weight="extrabold", anchor="lm")
        draw_text(d, px + 72, ry, value, 15, INK, weight="bold", anchor="lm", max_width=pw - 96, min_size=12)


def draw_wide_card(canvas, row, x, y, w, h, rank, thumb_w, thumb_h, number_size, title_sizes, max_lines=2):
    d = draw_card(canvas, x, y, w, h, 26, outline=hexc("#ece3ff"))
    draw_accent_bar(canvas, x + 22, y + 12, w - 44, rank, h=5)

    if rank == 2:
        thumb_x, thumb_y = x + 18, y + (h - thumb_h) / 2
        text_x = thumb_x + thumb_w + 18
        pad_r = 18
    else:
        thumb_x, thumb_y = x + 16, y + (h - thumb_h) / 2
        text_x = thumb_x + thumb_w + 14
        pad_r = 16
    paste_thumbnail(canvas, row["video_id"], thumb_x, thumb_y, thumb_w, thumb_h, radius=16)

    d = ImageDraw.Draw(canvas)
    text_w = x + w - pad_r - text_x
    rank_y = y + (72 if rank == 2 else 64)
    draw_rank_number(canvas, d, text_x, rank_y, rank, number_size, suffix_size=max(18, number_size * 0.27))
    d = ImageDraw.Draw(canvas)

    title_center = y + 176
    title_size, lines = fit_wrapped_lines(
        row["song"], "extrabold", text_w, max_lines=max_lines,
        sizes=title_sizes,
    )
    draw_wrapped(d, text_x, title_center, lines, title_size, INK, weight="extrabold", align="left")
    draw_text(
        d, text_x, y + 242, row["artist"], 18.5 if rank == 2 else 16.5, MUTED,
        weight="bold", anchor="lm", max_width=text_w, min_size=12,
    )

    # stats box
    box_y = y + h - 16 - 54
    box_h = 54
    d.rounded_rectangle(
        (text_x * S, box_y * S, (text_x + text_w) * S, (box_y + box_h) * S),
        radius=16 * S,
        fill=RANK_SOFTS[rank],
        outline=hexc("#efe6fb"),
        width=int(round(1.2 * S)),
    )
    draw_text(
        d, text_x + 12, box_y + box_h / 2, f"{row['performances']}回歌唱",
        17.5 if rank == 2 else 15.5, RANK_SOLIDS[rank], weight="extrabold", anchor="lm",
    )
    draw_text(
        d, text_x + text_w - 12, box_y + box_h / 2, f"{row['members']}人",
        14 if rank == 2 else 12.5, MUTED, weight="bold", anchor="rm",
    )


def draw_fourth_card(canvas, row, x, y, w, h):
    rank = row["rank"]
    d = draw_card(canvas, x, y, w, h, 24, outline=hexc("#e5f5ef"))
    draw_accent_bar(canvas, x + 20, y + 11, w - 40, rank, h=5)

    paste_thumbnail(canvas, row["video_id"], x + 16, y + 20, w - 32, 161, radius=15)

    d = ImageDraw.Draw(canvas)
    draw_rank_number(canvas, d, x + 18, y + 207, rank, 47, suffix_size=17)
    d = ImageDraw.Draw(canvas)

    title_w = w - 36
    title_size, lines = fit_wrapped_lines(
        row["song"], "extrabold", title_w, max_lines=2,
        sizes=(27, 26, 25, 24, 23, 22, 21, 20, 19, 18),
    )
    draw_wrapped(d, x + 18, y + 257, lines, title_size, INK, weight="extrabold", align="left")
    draw_text(
        d, x + 18, y + 300, row["artist"], 14.5, MUTED, weight="bold",
        anchor="lm", max_width=title_w, min_size=11,
    )

    box_x, box_y, box_w, box_h = x + 16, y + 314, w - 32, 28
    d.rounded_rectangle(
        (box_x * S, box_y * S, (box_x + box_w) * S, (box_y + box_h) * S),
        radius=14 * S,
        fill=RANK_SOFTS[rank],
        outline=hexc("#efe6fb"),
        width=int(round(1.0 * S)),
    )
    draw_text(
        d, box_x + 11, box_y + box_h / 2, f"{row['performances']}回歌唱",
        14.5, RANK_SOLIDS[rank], weight="extrabold", anchor="lm",
    )
    draw_text(
        d, box_x + box_w - 11, box_y + box_h / 2, f"{row['members']}人",
        12.5, MUTED, weight="bold", anchor="rm",
    )


def draw_small_card(canvas, row, x, y, w, h, max_performances):
    rank = row["rank"]
    d = draw_card(canvas, x, y, w, h, 22, outline=hexc("#ece3ff"))
    draw_accent_bar(canvas, x + 18, y + 10, w - 36, rank, h=4)

    paste_thumbnail(canvas, row["video_id"], x + 14, y + 63, 214, 120, radius=14)

    text_x = x + 241
    text_w = x + w - 14 - text_x
    d = ImageDraw.Draw(canvas)
    draw_rank_number(canvas, d, text_x, y + 47, rank, 48, suffix_size=18)
    d = ImageDraw.Draw(canvas)

    title_size, lines = fit_wrapped_lines(
        row["song"], "extrabold", text_w, max_lines=2,
        sizes=(25, 24, 23, 22, 21, 20, 19, 18, 17, 16),
    )
    draw_wrapped(d, text_x, y + 107, lines, title_size, INK, weight="extrabold", align="left")
    draw_text(
        d, text_x, y + 146, row["artist"], 14.5, MUTED, weight="bold",
        anchor="lm", max_width=text_w, min_size=10,
    )

    draw_text(
        d, text_x, y + 171, f"{row['performances']}回歌唱",
        14, RANK_SOLIDS[rank], weight="extrabold", anchor="lm",
    )
    draw_text(
        d, text_x + text_w, y + 171, f"{row['members']}人",
        13, MUTED, weight="bold", anchor="rm",
    )

    # performance bar
    track_x, track_y, track_w, track_h = text_x, y + 198, text_w, 7
    d.rounded_rectangle(
        (track_x * S, track_y * S, (track_x + track_w) * S, (track_y + track_h) * S),
        radius=track_h * S / 2,
        fill=hexc("#f1eafb"),
    )
    ratio = max(0.0, min(1.0, row["performances"] / max(1, max_performances)))
    fill_w = max(12, track_w * ratio)
    fill_img = rounded_gradient_image(
        int(round(fill_w * S)), int(round(track_h * S)), track_h * S / 2,
        RANK_GRADIENTS[rank], horizontal=True,
    )
    canvas.alpha_composite(fill_img, (int(round(track_x * S)), int(round(track_y * S))))


# ---------------------------------------------------------------------------
# header & footer
# ---------------------------------------------------------------------------
def draw_header(canvas, draw, preset, rows, as_of):
    # kicker
    kicker = "MILLIPRO 2026 / SINGING RANKING"
    ksize = 11.5
    ktrack = 1.15
    kw = measure(kicker, ksize, "extrabold", tracking=ktrack)
    kx, ky, kh = 30, 48, 26
    kw_box = 14 * 2 + 7 + 7 + kw
    soft_shadow(canvas, kx, ky, kw_box, kh, kh / 2, color=(90, 62, 160, 32), blur=6, offset=(0, 3))
    draw_pill(draw, kx, ky, kw_box, kh, WHITE, outline=hexc("#e9e0ff"), width=1.4)
    draw_circle(draw, kx + 14 + 3.2, ky + kh / 2, 3.4, fill=PINK)
    draw_tracked_text(draw, kx + 14 + 6.4 + 7, ky + kh / 2, kicker, ksize, ACCENT_STRONG, weight="extrabold", tracking=ktrack)

    # main title: ミリプロ人気曲ランキング
    title_y = 104
    cursor = 30
    w = draw_rich_text_line(canvas, cursor, title_y, "ミリプロ", 54, weight="extrabold", solid=INK)
    cursor += w + 4
    w = draw_rich_text_line(canvas, cursor, title_y, "人気曲", 54, weight="extrabold", gradient=TITLE_GRADIENT)
    cursor += w + 4
    draw_rich_text_line(canvas, cursor, title_y, "ランキング", 54, weight="extrabold", solid=INK)
    draw = ImageDraw.Draw(canvas)

    # subtitle: ミリプロの歌みたで1番歌われた曲 TOP10
    sub_y = 147
    cursor = 32
    w = draw_rich_text_line(canvas, cursor, sub_y, "ミリプロの歌みたで", 19, weight="bold", solid=INK_SOFT)
    cursor += w + 2
    w = draw_rich_text_line(
        canvas, cursor, sub_y, preset["subtitle_mid"], 21, weight="extrabold",
        gradient=(PINK_DEEP, ACCENT_STRONG),
    )
    cursor += w + 8
    draw_rich_text_line(canvas, cursor, sub_y, "TOP 10", 21, weight="extrabold", solid=INK)
    draw = ImageDraw.Draw(canvas)

    # right summary card
    cx, cy, cw, ch = 1408, 48, 488, 108
    d = draw_card(canvas, cx, cy, cw, ch, 26, fill=WHITE, outline=hexc("#eadfff"), outline_width=1.8, shadow=True)
    # category block
    bx, by, bw, bh = cx + 12, cy + 12, 178, ch - 24
    paste_rounded_gradient(canvas, bx, by, bw, bh, 20, preset["category_gradient"], horizontal=True)
    d = ImageDraw.Draw(canvas)
    draw_sparkle(d, bx + bw - 22, by + 20, 6.5, WHITE)
    draw_text(d, bx + bw / 2, by + 24, "RANKING", 10.5, hexc("#fff4fb"), weight="extrabold", anchor="mm", max_width=bw - 20)
    draw_text(d, bx + bw / 2, by + 46, preset["category_top"], 19.5, WHITE, weight="extrabold", anchor="mm", max_width=bw - 18, min_size=14)
    draw_text(d, bx + bw / 2, by + 72, preset["category_bottom"], 22, WHITE, weight="black", anchor="mm")

    # snapshot stats
    sx = bx + bw + 16
    sw = cx + cw - 16 - sx
    total_perf = sum(r["performances"] for r in rows)
    draw_text(
        d, sx, cy + 30, f"{len(rows):,}曲 / {total_perf:,}回歌唱",
        18, INK, weight="extrabold", anchor="lm", max_width=sw, min_size=12,
    )
    draw_text(
        d, sx, cy + 57, f"{preset['members']}人の歌みたから集計",
        14.5, MUTED, weight="bold", anchor="lm", max_width=sw, min_size=11,
    )
    draw_text(
        d, sx, cy + 81, "2026.01.01 – 12.30 時点",
        12.5, FAINT, weight="bold", anchor="lm", max_width=sw, min_size=10,
    )
    return ImageDraw.Draw(canvas)


def draw_footer(canvas, draw, preset, as_of):
    y = 1067
    draw_text(
        draw, 24, y, preset["footer_left"], 11.5, hexc("#7a6f9c"), weight="bold",
        anchor="lm", max_width=1430, min_size=9.5,
    )
    draw_text(
        draw, 1896, y, f"集計時点: {as_of}", 11.5, hexc("#7a6f9c"), weight="bold", anchor="rm",
    )


# ---------------------------------------------------------------------------
# main rendering
# ---------------------------------------------------------------------------
def render_ranking(output_path, preset, rows, as_of):
    canvas = make_background()
    draw_planet(canvas, 1300, 94, 33)
    draw_bunting(canvas)
    draw_sky_decor(canvas)

    draw = ImageDraw.Draw(canvas)
    draw = draw_header(canvas, draw, preset, rows, as_of)

    top = attach_highlights(rows, preset["key"])

    # 1位：左の大きなヒーローカード
    draw_hero_card(canvas, top[0], 24, 172, 468, 880)

    # 2位・3位・4位：上段（右へ行くほど小さく）
    draw_wide_card(
        canvas, top[1], 510, 172, 588, 354, 2,
        thumb_w=314, thumb_h=177, number_size=88,
        title_sizes=(36, 34, 32, 30, 28, 26, 24, 22),
    )
    draw_wide_card(
        canvas, top[2], 1114, 172, 448, 354, 3,
        thumb_w=224, thumb_h=126, number_size=64,
        title_sizes=(30, 28, 26, 24, 22, 20, 19, 18),
    )
    draw_fourth_card(canvas, top[3], 1578, 172, 318, 354)

    # 5位〜10位：同じサイズのカード 3列×2段
    grid_x, grid_y, grid_w, grid_h = 510, 542, 1386, 510
    gap_x, gap_y = 14, 14
    card_w = (grid_w - gap_x * 2) / 3
    card_h = (grid_h - gap_y) / 2
    max_perf = top[0]["performances"]
    for idx in range(6):
        row = top[4 + idx]
        col, r = idx % 3, idx // 3
        x = grid_x + col * (card_w + gap_x)
        y = grid_y + r * (card_h + gap_y)
        draw_small_card(canvas, row, x, y, card_w, card_h, max_perf)

    draw = ImageDraw.Draw(canvas)
    draw_footer(canvas, draw, preset, as_of)

    final = canvas.resize((W, H), Image.Resampling.LANCZOS).convert("RGB")
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    final.save(output_path, "PNG", optimize=True)
    return output_path


def build_presets():
    return {
        "overall": {
            "key": "overall",
            "input": BASE_DIR / "output" / "ranking_overall.csv",
            "output_name": "ranking_top10.png",
            "links_name": "ranking_top10_links.md",
            "links_title": "総合 TOP10 動画リンク",
            "subtitle_mid": "1番歌われた曲",
            "category_top": "総合ランキング",
            "category_bottom": "TOP 10",
            "category_gradient": ((255, 111, 165), (143, 123, 240)),
            "members": 12,
            "footer_left": (
                "集計条件: タレント12チャンネル・抽出信頼度0.5以上・クイズ/テスト動画除外"
                " ｜ サムネイル: 各曲の歌唱動画から最多再生の横動画（Short除外・重複なし）"
                " ｜ 出典: YouTube・note・うたわくポータル"
            ),
        },
        "vocaloid": {
            "key": "vocaloid",
            "input": BASE_DIR / "output" / "ranking_vocaloid.csv",
            "output_name": "ranking_vocaloid_top10.png",
            "links_name": "ranking_vocaloid_top10_links.md",
            "links_title": "ボカロ曲 TOP10 動画リンク",
            "subtitle_mid": "1番歌われたボカロ曲",
            "category_top": "ボカロ曲",
            "category_bottom": "TOP 10",
            "category_gradient": ((63, 166, 232), (64, 190, 150)),
            "members": 12,
            "footer_left": (
                "集計条件: タレント12チャンネル・ボカロ曲（is_vocaloid=1）・抽出信頼度0.5以上"
                " ｜ サムネイル: 各曲の歌唱動画から最多再生の横動画（Short除外・重複なし）"
                " ｜ 出典: YouTube・note・うたわくポータル"
            ),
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
        links_path = Path(args.out_dir) / preset["links_name"]
        write_links_file(links_path, preset, rows, as_of)
        print(f"リンク一覧: {links_path}")


if __name__ == "__main__":
    main()


