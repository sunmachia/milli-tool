#!/usr/bin/env python3
"""ランキングCSVから発表用の TOP 10 画像（1920x1080 PNG）を生成する。

既定では総合ランキングとボカロ曲ランキングの2枚を output/ に出力する。
Pillow で 2 倍サイズに描画してから縮小し、文字や角丸を滑らかにしている。
"""

import argparse
import csv
import os
import re
from PIL import Image, ImageDraw, ImageFilter, ImageFont

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_OUT_DIR = os.path.join(BASE_DIR, "output")

W, H = 1920, 1080
SCALE = 2

def first_existing_font(candidates, label):
    for path in candidates:
        if os.path.exists(path):
            return path
    shown = "\n  ".join(candidates)
    raise FileNotFoundError(
        f"{label}フォントが見つかりません。以下のいずれかを配置するか、"
        f"スクリプト内のパスを環境に合わせて変更してください:\n  {shown}"
    )


# fonts（環境差を吸収するため候補から実在するものを選ぶ）
FONT_JP = first_existing_font(
    [
        "/usr/share/fonts/opentype/ipafont-gothic/ipagp.ttf",
        "/usr/share/fonts/opentype/ipafont-gothic/ipag.ttf",
        "/usr/share/fonts/truetype/fonts-japanese-gothic.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJKjp-Regular.otf",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    ],
    "日本語",
)
FONT_LATIN = first_existing_font(
    [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        FONT_JP,
    ],
    "英数字",
)
FONT_LATIN_BOLD = first_existing_font(
    [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        FONT_LATIN,
        FONT_JP,
    ],
    "英数字太字",
)

# palette
WHITE = (247, 250, 255, 255)
MUTED = (155, 173, 201, 255)
DIM = (116, 136, 168, 255)
CYAN = (103, 232, 249, 255)
GOLD = ((253, 230, 138), (245, 158, 11))
SILVER = ((241, 245, 249), (148, 163, 184))
BRONZE = ((253, 186, 116), (194, 65, 12))
BAR_DEFAULT = ((103, 232, 249), (99, 102, 241))
RANK_COLORS = {1: GOLD, 2: SILVER, 3: BRONZE}
BAR_COLORS = {1: GOLD, 2: SILVER, 3: BRONZE, 4: BAR_DEFAULT}

_FONT_CACHE = {}


def load_font(path, pixel_size):
    key = (path, pixel_size)
    if key not in _FONT_CACHE:
        _FONT_CACHE[key] = ImageFont.truetype(path, pixel_size)
    return _FONT_CACHE[key]


def has_japanese(text):
    return any(
        "\u3040" <= ch <= "\u30ff"
        or "\u3400" <= ch <= "\u9fff"
        or ch in "々〇"
        for ch in text
    )


def get_font(text, size, bold=False):
    """論理サイズ size のフォントと、日本語太字用のストローク幅を返す。"""
    if has_japanese(text):
        font = load_font(FONT_JP, int(round(size * SCALE)))
        stroke = max(1, int(round(size / 30))) if bold else 0
    else:
        path = FONT_LATIN_BOLD if bold else FONT_LATIN
        font = load_font(path, int(round(size * SCALE)))
        stroke = 0
    return font, stroke


def mix(c1, c2, t):
    return tuple(int(round(a + (b - a) * t)) for a, b in zip(c1, c2))


def interpolate_colors(colors, t):
    if len(colors) == 2:
        return mix(colors[0], colors[1], t)
    segment = min(int(t * (len(colors) - 1)), len(colors) - 2)
    local_t = t * (len(colors) - 1) - segment
    return mix(colors[segment], colors[segment + 1], local_t)


def gradient_image(w_px, h_px, colors, vertical=False):
    img = Image.new("RGBA", (w_px, h_px), (0, 0, 0, 255))
    d = ImageDraw.Draw(img)
    if vertical:
        for y in range(h_px):
            c = interpolate_colors(colors, y / max(1, h_px - 1))
            d.line([(0, y), (w_px, y)], fill=(*c, 255))
    else:
        for x in range(w_px):
            c = interpolate_colors(colors, x / max(1, w_px - 1))
            d.line([(x, 0), (x, h_px)], fill=(*c, 255))
    return img


def paste_gradient(
    canvas,
    x,
    y,
    w,
    h,
    radius,
    colors,
    vertical=False,
    alpha=255,
    outline=None,
    outline_width=1,
):
    w_px = max(1, int(round(w * SCALE)))
    h_px = max(1, int(round(h * SCALE)))
    img = gradient_image(w_px, h_px, colors, vertical=vertical)
    mask = Image.new("L", (w_px, h_px), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle(
        (0, 0, w_px - 1, h_px - 1), radius=int(round(radius * SCALE)), fill=alpha
    )
    img.putalpha(mask)
    if outline is not None:
        od = ImageDraw.Draw(img)
        od.rounded_rectangle(
            (0, 0, w_px - 1, h_px - 1),
            radius=int(round(radius * SCALE)),
            outline=outline,
            width=max(1, int(round(outline_width * SCALE))),
        )
    canvas.alpha_composite(img, (int(round(x * SCALE)), int(round(y * SCALE))))


def make_background():
    # 3-stop vertical gradient
    top = (7, 12, 28)
    mid = (11, 17, 40)
    bottom = (13, 10, 27)
    one_px = Image.new("RGB", (1, H))
    px = one_px.load()
    for y in range(H):
        t = y / max(1, H - 1)
        if t < 0.56:
            c = mix(top, mid, t / 0.56)
        else:
            c = mix(mid, bottom, (t - 0.56) / 0.44)
        px[0, y] = c
    bg = one_px.resize((W * SCALE, H * SCALE), Image.Resampling.BICUBIC).convert("RGBA")

    # soft aurora glows (drawn at 1x, blurred, then upscaled)
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)

    def blob(cx, cy, rx, ry, color):
        gd.ellipse((cx - rx, cy - ry, cx + rx, cy + ry), fill=color)

    blob(140, 60, 620, 420, (34, 211, 238, 72))
    blob(1740, 110, 620, 410, (99, 102, 241, 78))
    blob(1560, 1010, 680, 430, (168, 85, 247, 62))
    blob(140, 1020, 520, 370, (20, 184, 166, 45))
    glow = glow.filter(ImageFilter.GaussianBlur(150))
    glow = glow.resize((W * SCALE, H * SCALE), Image.Resampling.BICUBIC)
    bg = Image.alpha_composite(bg, glow)

    # subtle dot texture to keep large flat areas from looking sterile
    dots = Image.new("RGBA", bg.size, (0, 0, 0, 0))
    dd = ImageDraw.Draw(dots)
    step = 34 * SCALE
    for gy in range(0, H * SCALE, step):
        for gx in range(0, W * SCALE, step):
            if ((gx // step) + (gy // step)) % 2 == 0:
                dd.ellipse(
                    (gx, gy, gx + 2 * SCALE, gy + 2 * SCALE),
                    fill=(255, 255, 255, 8),
                )
    bg = Image.alpha_composite(bg, dots)
    return bg


def draw_text(
    draw,
    xy,
    text,
    size,
    fill,
    bold=False,
    anchor="lm",
    max_width=None,
    min_size=12,
):
    if max_width is not None:
        while size > min_size:
            font, _ = get_font(text, size, bold=bold)
            if draw.textlength(text, font=font) <= max_width * SCALE:
                break
            size -= 1
    font, stroke = get_font(text, size, bold=bold)
    draw.text(
        (int(round(xy[0] * SCALE)), int(round(xy[1] * SCALE))),
        text,
        font=font,
        fill=fill,
        anchor=anchor,
        stroke_width=stroke,
        stroke_fill=fill if stroke else None,
    )
    return size


def text_width(draw, text, size, bold=False):
    font, _ = get_font(text, size, bold=bold)
    return draw.textlength(text, font=font) / SCALE


def load_ranking(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r["rank"] = int(r["rank"])
        r["performances"] = int(r["performances"])
        r["videos"] = int(r["videos"])
        r["members"] = int(r["members"])
    return rows


def read_as_of():
    path = os.path.join(BASE_DIR, "output", "ranking.md")
    if os.path.exists(path):
        text = open(path, encoding="utf-8").read()
        m = re.search(r"集計日時:\s*(.+)", text)
        if m:
            return m.group(1).strip()
    return "2026-12-30 10:52 UTC"


def render_ranking(
    output_path,
    title,
    subtitle,
    rows,
    as_of,
    footer_left,
    badge_text="TOP 10",
    stats=None,
):
    top10 = rows[:10]
    max_perf = max(r["performances"] for r in top10)

    if stats is None:
        total_songs = len(rows)
        total_events = sum(r["performances"] for r in rows)
        stats = [
            (f"{total_songs:,}", "楽曲"),
            (f"{total_events:,}", "歌唱イベント"),
            ("12", "メンバー"),
        ]

    canvas = make_background()

    # Layout constants (logical 1920x1080 coordinates)
    panel_x, panel_y, panel_w, panel_h = 64, 210, 1792, 794
    row_x, row_w = 88, 1744
    row_top = 273
    row_h = 66
    row_gap = 6
    header_y = 239
    divider_y = 263

    rank_cx = 136
    song_x = 190
    artist_x = 720
    bar_x, bar_w = 1074, 350
    count_right = 1586
    videos_cx = 1656
    members_cx = 1790

    # ------------------------------------------------------------
    # translucent containers
    # ------------------------------------------------------------
    glass = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(glass)
    gd.rounded_rectangle(
        (
            panel_x * SCALE,
            panel_y * SCALE,
            (panel_x + panel_w) * SCALE,
            (panel_y + panel_h) * SCALE,
        ),
        radius=28 * SCALE,
        fill=(255, 255, 255, 8),
        outline=(255, 255, 255, 22),
        width=SCALE,
    )
    gd.line(
        (
            row_x * SCALE,
            divider_y * SCALE,
            (row_x + row_w) * SCALE,
            divider_y * SCALE,
        ),
        fill=(255, 255, 255, 18),
        width=SCALE,
    )

    # stats panel
    stats_x, stats_y, stats_w, stats_h = 1210, 52, 646, 112
    gd.rounded_rectangle(
        (
            stats_x * SCALE,
            stats_y * SCALE,
            (stats_x + stats_w) * SCALE,
            (stats_y + stats_h) * SCALE,
        ),
        radius=22 * SCALE,
        fill=(255, 255, 255, 8),
        outline=(255, 255, 255, 18),
        width=SCALE,
    )
    for i in (1, 2):
        x = stats_x + stats_w * i / 3
        gd.line(
            (x * SCALE, (stats_y + 24) * SCALE, x * SCALE, (stats_y + stats_h - 24) * SCALE),
            fill=(255, 255, 255, 18),
            width=SCALE,
        )

    # footer divider
    gd.line(
        (row_x * SCALE, 1019 * SCALE, (row_x + row_w) * SCALE, 1019 * SCALE),
        fill=(255, 255, 255, 16),
        width=SCALE,
    )
    canvas = Image.alpha_composite(canvas, glass)
    draw = ImageDraw.Draw(canvas)

    # ------------------------------------------------------------
    # header
    # ------------------------------------------------------------
    # kicker
    draw.ellipse(
        (88 * SCALE, 47 * SCALE, 96 * SCALE, 55 * SCALE), fill=(103, 232, 249, 255)
    )
    draw_text(
        draw,
        (108, 51),
        "MILLIPRO 2026 / SINGING RANKING",
        15,
        (125, 221, 248, 255),
        bold=True,
        anchor="lm",
    )

    # main title + badge
    title_size = 54
    draw_text(draw, (88, 105), title, title_size, WHITE, bold=True, anchor="lm")
    title_w = text_width(draw, title, title_size, bold=True)
    badge_x = 88 + title_w + 26
    badge_y, badge_w, badge_h = 77, 136, 56
    paste_gradient(
        canvas,
        badge_x,
        badge_y,
        badge_w,
        badge_h,
        18,
        ((253, 230, 138), (245, 158, 11)),
        vertical=False,
    )
    draw = ImageDraw.Draw(canvas)
    draw_text(
        draw,
        (badge_x + badge_w / 2, badge_y + badge_h / 2 + 1),
        badge_text,
        27,
        (31, 20, 0, 255),
        bold=True,
        anchor="mm",
    )

    # subtitle
    draw_text(draw, (88, 168), subtitle, 20, (167, 184, 213, 255), anchor="lm")

    # stats values
    stat_center_y_num = stats_y + 42
    stat_center_y_label = stats_y + 82
    for i, (value, label) in enumerate(stats):
        cx = stats_x + stats_w * (i + 0.5) / 3
        draw_text(
            draw,
            (cx, stat_center_y_num),
            value,
            31,
            WHITE,
            bold=True,
            anchor="mm",
        )
        draw_text(
            draw,
            (cx, stat_center_y_label),
            label,
            14,
            (146, 164, 194, 255),
            anchor="mm",
        )

    # table headers
    header_color = (145, 163, 192, 255)
    draw_text(draw, (rank_cx, header_y), "順位", 15, header_color, anchor="mm")
    draw_text(draw, (song_x, header_y), "曲名", 15, header_color, anchor="lm")
    draw_text(draw, (artist_x, header_y), "アーティスト", 15, header_color, anchor="lm")
    draw_text(draw, (bar_x, header_y), "歌唱回数", 15, header_color, anchor="lm")
    draw_text(draw, (videos_cx, header_y), "動画数", 15, header_color, anchor="mm")
    draw_text(draw, (members_cx, header_y), "メンバー数", 15, header_color, anchor="mm")

    # ------------------------------------------------------------
    # rows: backgrounds & tracks
    # ------------------------------------------------------------
    row_layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    rd = ImageDraw.Draw(row_layer)

    for i, row in enumerate(top10):
        rank = row["rank"]
        y = row_top + i * (row_h + row_gap)
        if rank == 1:
            fill = (255, 222, 130, 20)
            outline = (255, 222, 130, 68)
        elif rank == 2:
            fill = (203, 213, 225, 13)
            outline = (203, 213, 225, 48)
        elif rank == 3:
            fill = (251, 146, 60, 15)
            outline = (251, 146, 60, 54)
        else:
            fill = (255, 255, 255, 9 if i % 2 == 0 else 6)
            outline = (255, 255, 255, 13)
        rd.rounded_rectangle(
            (
                row_x * SCALE,
                y * SCALE,
                (row_x + row_w) * SCALE,
                (y + row_h) * SCALE,
            ),
            radius=14 * SCALE,
            fill=fill,
            outline=outline,
            width=SCALE,
        )
        # track
        cy = y + row_h / 2
        rd.rounded_rectangle(
            (
                bar_x * SCALE,
                (cy - 6) * SCALE,
                (bar_x + bar_w) * SCALE,
                (cy + 6) * SCALE,
            ),
            radius=6 * SCALE,
            fill=(255, 255, 255, 18),
        )
    canvas = Image.alpha_composite(canvas, row_layer)
    draw = ImageDraw.Draw(canvas)

    # ------------------------------------------------------------
    # rows: gradients (badges, accent bars, bars)
    # ------------------------------------------------------------
    for i, row in enumerate(top10):
        rank = row["rank"]
        y = row_top + i * (row_h + row_gap)
        cy = y + row_h / 2

        # left accent for top 3
        if rank in RANK_COLORS:
            paste_gradient(
                canvas,
                row_x + 12,
                cy - 19,
                4,
                38,
                2,
                RANK_COLORS[rank],
                alpha=255,
            )

        # rank badge
        badge_w, badge_h = 46, 44
        bx, by = rank_cx - badge_w / 2, cy - badge_h / 2
        if rank in RANK_COLORS:
            paste_gradient(
                canvas, bx, by, badge_w, badge_h, 13, RANK_COLORS[rank], alpha=255
            )
        else:
            paste_gradient(
                canvas,
                bx,
                by,
                badge_w,
                badge_h,
                13,
                ((28, 44, 76), (17, 28, 51)),
                vertical=True,
                alpha=255,
                outline=(255, 255, 255, 22),
                outline_width=1,
            )

        # performance bar
        w = max(8, bar_w * row["performances"] / max_perf)
        paste_gradient(
            canvas,
            bar_x,
            cy - 6,
            w,
            12,
            6,
            BAR_COLORS.get(rank, BAR_DEFAULT),
            alpha=255,
        )

    draw = ImageDraw.Draw(canvas)

    # ------------------------------------------------------------
    # rows: text
    # ------------------------------------------------------------
    for i, row in enumerate(top10):
        rank = row["rank"]
        y = row_top + i * (row_h + row_gap)
        cy = y + row_h / 2

        rank_text_color = (31, 22, 4, 255) if rank <= 3 else (188, 204, 228, 255)
        draw_text(
            draw,
            (rank_cx, cy + 1),
            str(rank),
            22,
            rank_text_color,
            bold=True,
            anchor="mm",
        )

        song_color = (255, 248, 225, 255) if rank == 1 else WHITE
        draw_text(
            draw,
            (song_x, cy + 1),
            row["song"],
            27,
            song_color,
            bold=True,
            anchor="lm",
            max_width=505,
            min_size=18,
        )
        draw_text(
            draw,
            (artist_x, cy + 1),
            row["artist"],
            19,
            (174, 190, 216, 255),
            anchor="lm",
            max_width=335,
            min_size=14,
        )

        # count: big number + small 回
        unit_font, _ = get_font("回", 15)
        unit_w = draw.textlength("回", font=unit_font) / SCALE
        draw_text(
            draw,
            (count_right - unit_w - 4, cy + 1),
            f"{row['performances']}",
            29,
            WHITE,
            bold=True,
            anchor="rm",
        )
        draw_text(
            draw,
            (count_right, cy + 5),
            "回",
            15,
            (157, 175, 203, 255),
            anchor="rm",
        )

        draw_text(
            draw,
            (videos_cx, cy + 1),
            f"{row['videos']}本",
            18,
            (176, 192, 217, 255),
            anchor="mm",
        )
        draw_text(
            draw,
            (members_cx, cy + 1),
            f"{row['members']}名",
            18,
            (176, 192, 217, 255),
            anchor="mm",
        )

    # ------------------------------------------------------------
    # footer
    # ------------------------------------------------------------
    draw_text(
        draw,
        (row_x, 1045),
        footer_left,
        15,
        (126, 145, 176, 255),
        anchor="lm",
        max_width=1190,
        min_size=12,
    )
    draw_text(
        draw,
        (row_x + row_w, 1045),
        f"集計時点: {as_of}",
        15,
        (126, 145, 176, 255),
        anchor="rm",
    )

    # downsample for clean antialiasing
    final = canvas.resize((W, H), Image.Resampling.LANCZOS).convert("RGB")
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    final.save(output_path, "PNG", optimize=True)
    return output_path


def build_presets(as_of):
    return {
        "overall": {
            "input": os.path.join(BASE_DIR, "output", "ranking_overall.csv"),
            "output": os.path.join(DEFAULT_OUT_DIR, "ranking_top10.png"),
            "title": "2026年 歌唱楽曲ランキング",
            "subtitle": "総合ランキング ｜ タレント12チャンネル対象 ｜ 2026.01.01 – 2026.12.30 集計",
            "footer_left": "集計条件: タレント12チャンネル・抽出信頼度0.5以上・クイズ動画除外 ／ 出典: YouTube・note・うたわくポータル",
        },
        "vocaloid": {
            "input": os.path.join(BASE_DIR, "output", "ranking_vocaloid.csv"),
            "output": os.path.join(DEFAULT_OUT_DIR, "ranking_vocaloid_top10.png"),
            "title": "2026年 ボカロ曲ランキング",
            "subtitle": "ボカロ曲部門 ｜ タレント12チャンネル対象 ｜ 2026.01.01 – 2026.12.30 集計",
            "footer_left": "集計条件: タレント12チャンネル・ボカロ曲（is_vocaloid=1）・抽出信頼度0.5以上 ／ 出典: YouTube・note・うたわくポータル",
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
        default=DEFAULT_OUT_DIR,
        help="出力ディレクトリ（既定: output/）",
    )
    args = parser.parse_args()

    as_of = read_as_of()
    presets = build_presets(as_of)
    selected = list(presets) if args.preset == "all" else [args.preset]

    for key in selected:
        cfg = presets[key]
        rows = load_ranking(cfg["input"])
        out = os.path.join(args.out_dir, os.path.basename(cfg["output"]))
        render_ranking(
            output_path=out,
            title=cfg["title"],
            subtitle=cfg["subtitle"],
            rows=rows,
            as_of=as_of,
            footer_left=cfg["footer_left"],
        )
        print(f"出力完了: {out} ({len(rows[:10])}件)")


if __name__ == "__main__":
    main()
