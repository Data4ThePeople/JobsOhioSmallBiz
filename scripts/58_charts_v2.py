#!/usr/bin/env python3
"""Charts and covers for the two JobsOhio posts, in the new site design (December 28, 2026).

    ohio-income-health   2 animated GIFs and the cover
    jobsohio-grants      the cover

Follows ~/.claude/d4tp-process/CHARTS.md, "Rebuilding an older chart": only the
look changes. Data, rank correlation, income bands and circle rule are the ones
in 51_income_health_gif.py, 52_map_gif.py and 48_hero.py, which are imported
and not edited. Same frames, order, timing and loop as the old GIFs.

Each GIF also gets its first frame as a PNG, a CSV and a .meta.json, all in
posts/<slug>/images/v2/.

Usage: .venv/bin/python scripts/58_charts_v2.py [slug ...]
"""
import csv
import importlib.util
import json
import math
import os
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import PatchCollection
from matplotlib.colors import to_hex, to_rgb
from matplotlib.patches import Polygon, Rectangle
from matplotlib.ticker import FuncFormatter
from PIL import Image

sys.path.insert(0, os.path.expanduser("~/.claude/d4tp-process"))
import d4tp_chart_style as d4  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
BOLD = {"fontweight": "semibold"}
METHOD = "https://github.com/Data4ThePeople/JobsOhioSmallBiz/blob/main/DATASETS.md"


def old(name):
    """An old chart script as a module, for its data code."""
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / (name + ".py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


SCATTER, MAP, CARDS = old("51_income_health_gif"), old("52_map_gif"), old("48_hero")
d4.use()                              # after the imports: the old scripts set their own fonts


def ramp(n):
    """D4TP blue to its lightest tint, in n equal steps."""
    a, b = to_rgb(d4.ACCENT), to_rgb(d4.ACCENT_SUBTLE)
    return [to_hex([x + (y - x) * i / (n - 1) for x, y in zip(a, b)]) for i in range(n)]


RAMP = ramp(5)                        # poorest first
CIRCLE, CIRCLE_TEXT = d4.SERIES[1], d4.SERIES_TEXT[1]
NODATA = d4.DIVERGING[1]


def folder(slug):
    out = ROOT / "posts" / slug / "images" / "v2"
    out.mkdir(parents=True, exist_ok=True)
    return out


def gif(figs, path, ms):
    """Frames to a GIF through the theme's own save, keeping the first frame as a PNG."""
    ims = []
    for i, fig in enumerate(figs):
        tmp = path.with_name("%s-frame%d.png" % (path.stem, i))
        d4.save(fig, tmp)
        plt.close(fig)
        ims.append(Image.open(tmp).convert("RGB"))
        if i:
            tmp.unlink()
        else:
            tmp.replace(path.with_suffix(".png"))
    frames = [im.quantize(128, dither=Image.Dither.NONE) for im in ims]
    for f in frames:                  # the background stays pure white
        pal = f.getpalette()[:384]
        i = max(range(0, len(pal), 3), key=lambda k: sum(pal[k:k + 3]))
        f.putpalette(pal[:i] + [255, 255, 255] + pal[i + 3:])
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=ms, loop=0, optimize=True, disposal=2)
    print("%s  %dx%d  %d frames  %.0f KB" % (path.name, *ims[0].size, len(ims), path.stat().st_size / 1024))


def rows_out(path, rows):
    with path.open("w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["date", "value", "series"])
        w.writerows(rows)


def cover(slug, kicker, headline, sub, draw):
    """1680x1080, PROCESS.md Step 2d: words on the left, the chart on the right."""
    fig = plt.figure(figsize=(1680 / d4.DPI, 1080 / d4.DPI), dpi=d4.DPI)
    pt = 72 / d4.DPI

    def t(y, s, size, font, c, w):
        fig.text(140 / 1680, 1 - y / 1080, s, fontsize=size * pt, family=font, color=c, fontweight=w, va="top")
    y = 300
    fig.add_artist(Rectangle((140 / 1680, 1 - (y + 8) / 1080), 64 / 1680, 8 / 1080, color=d4.ACCENT, transform=fig.transFigure))
    t(y + 40, kicker, 30, "Inter", d4.ACCENT, "semibold")
    y += 102
    for s in headline:
        t(y, s, 64, "Schibsted Grotesk", d4.TEXT, "bold")
        y += 76
    y += 26
    for s in sub:
        t(y, s, 36, "Inter", d4.TEXT_MUTED, "normal")
        y += 48
    t(942, "Data 4 The People", 28, "Inter", d4.TEXT, "semibold")
    draw(fig)
    d4.save(fig, folder(slug) / (slug + "-hero-1680x1080.png"))
    plt.close(fig)


# ---- ohio-income-health ------------------------------------------------------

def scatter_frame(rows, col, title, definition):
    pts = [(float(r["med_hh_income"]), float(r[col])) for r in rows if r["med_hh_income"] and r[col]]
    xs, ys = zip(*pts)
    ymax = 10 * math.ceil(max(ys) / 10)
    fig = plt.figure(figsize=(8, 6), dpi=d4.DPI)
    ax = fig.add_axes([0.095, 0.145, 0.875, 0.655])
    ax.scatter(xs, ys, s=20, color=d4.SERIES[0], alpha=0.4, linewidths=0)
    ax.set_xlim(0, 255000)
    ax.set_ylim(0, ymax)
    ax.set_xticks(range(0, 250001, 50000))
    ax.set_yticks(range(0, ymax + 1, 10 if ymax <= 60 else 20))
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: "$0" if v == 0 else "$%.0fk" % (v / 1000)))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: "%.0f%%" % v))
    ax.get_xticklabels()[0].set_ha("left")
    ax.get_xticklabels()[-1].set_ha("right")
    ax.set_xlabel("Median household income", labelpad=8)
    fig.text(0.03, 0.965, title, fontsize=20, va="top", **BOLD)
    words = {"diabetes": "Share of adults ever told by a doctor or other health\nprofessional they have diabetes",
             "inactivity": "Share of adults who did no physical activity outside of\nwork in the past month",
             "food_insecurity": "Share of adults whose food ran out in the past year\nbefore they had money to buy more"}.get(col, definition)
    assert words.replace("\n", " ") == definition
    fig.text(0.03, 0.905, words, fontsize=d4.NOTE_PT, color=d4.TEXT_MUTED, va="top", linespacing=1.2)
    rho = SCATTER.spearman(pts)
    label = ("Rank correlation: %.2f" % rho).replace("-", "\u2212")
    ax.text(0.985, 0.955, label, transform=ax.transAxes, ha="right", va="top", fontsize=18,
            bbox=dict(facecolor=d4.BG, edgecolor="none", pad=3), **BOLD)
    return fig, pts, rho


def money_map(ax, mode, rmax_pt, lw):
    """Tracts by income group, with a circle on each county. Returns the ranked counties."""
    d = json.loads((ROOT / "dist" / "map_data.json").read_text())
    tracts, counties = d["tracts"], d["counties"]
    incs = sorted(f["properties"]["inc"] for f in tracts if f["properties"].get("inc", 0) > 0)
    cuts = [incs[int(q * len(incs))] for q in (0.2, 0.4, 0.6, 0.8)]
    shapes, colors = [], []
    for f in tracts:
        v = f["properties"].get("inc")
        c = NODATA if not v or v <= 0 else RAMP[sum(v >= k for k in cuts)]
        for r in MAP.rings(f["geometry"]):
            shapes.append(Polygon(r, closed=True))
            colors.append(c)
    # each tract is outlined in its own color, so no white hairlines show between them
    ax.add_collection(PatchCollection(shapes, facecolor=colors, edgecolor=colors, linewidth=0.15))
    ax.add_collection(PatchCollection([Polygon(r, closed=True) for f in counties for r in MAP.rings(f["geometry"])],
                                      facecolor="none", edgecolor=d4.BG, linewidth=lw))
    vals = []
    for f in counties:
        p = f["properties"]
        vals.append((p["cash"] if mode == "total" else (p["cash"] / p["pop"] if p["pop"] else 0), p))
    vals.sort(key=lambda x: -x[0])
    top = vals[0][0]
    pts = [(v, p) for v, p in vals if v > 0]
    ax.scatter([p["c"][0] for _, p in pts], [p["c"][1] for _, p in pts],
               s=[max(rmax_pt * 0.075, rmax_pt * (v / top) ** 0.5) ** 2 for v, _ in pts],
               facecolor=to_rgb(CIRCLE) + (0.6,), edgecolor=CIRCLE_TEXT, linewidth=lw * 1.4, zorder=3)
    ax.set_xlim(-84.9, -80.45)
    ax.set_ylim(38.35, 42.0)
    ax.set_aspect(1 / 0.766)          # cos(40 degrees N), so Ohio is not stretched
    ax.axis("off")
    return vals, incs, cuts, d["meta"]


def swatches(fig, x, y, w, h):
    for i, c in enumerate(RAMP):
        fig.add_artist(Rectangle((x + i * w / 5, y), w / 5, h, facecolor=c, edgecolor=d4.BG, linewidth=0.8,
                                 transform=fig.transFigure))


def map_frame(mode):
    fig = plt.figure(figsize=(8, 5), dpi=d4.DPI)
    ax = fig.add_axes([0.01, 0.03, 0.575, 0.94])
    vals, incs, cuts, meta = money_map(ax, mode, 29.4, 0.6)
    x = 0.605

    def t(y, s, size=d4.NOTE_PT, c=d4.TEXT_MUTED, **k):
        return fig.text(x, y, s, fontsize=size, color=c, va="baseline", **k)
    t(0.905, "Circle area shows")
    for y, m, lab in ((0.84, "total", "Total dollars"), (0.775, "per", "Dollars per person")):
        on = m == mode
        t(y, lab, d4.LABEL_PT, CIRCLE_TEXT if on else d4.CONTEXT, fontweight="bold" if on else "normal")
    t(0.665, "Most money" if mode == "total" else "Most per person")
    for i, (v, p) in enumerate(vals[:3]):
        t(0.603 - i * 0.062, "%s: %s" % (p["NAME"], MAP.money(v) if mode == "total" else "$%s" % format(v, ",.0f")), 15, d4.TEXT, **BOLD)
    t(0.355, "Median household income")
    t(0.303, "by census tract")
    swatches(fig, x, 0.225, 0.37, 0.05)
    t(0.165, "$%.0fk, poorest" % (incs[0] / 1000))
    fig.text(x + 0.37, 0.165, "$%.0fk" % (incs[-1] / 1000), fontsize=d4.NOTE_PT, color=d4.TEXT_MUTED, ha="right")
    return fig, vals, incs, cuts, meta


def income_health():
    slug = "ohio-income-health"
    out = folder(slug)
    rows = SCATTER.load()
    figs, table, rho = [], [], {}
    for col, title, definition in SCATTER.MEASURES:
        fig, pts, r = scatter_frame(rows, col, title, definition)
        figs.append(fig)
        rho[col] = r
        if not table:
            incomes = [x for x, _ in pts]
            table += [("2020-2024", round(x), "Tract %d income" % i) for i, x in enumerate(incomes, 1)]
        assert incomes == [x for x, _ in pts]
        table += [("2025", y, "Tract %d %s" % (i, title.lower())) for i, (_, y) in enumerate(pts, 1)]
        assert len(pts) == 3115
    gif(figs, out / "01-income-health-ohio.gif", SCATTER.HOLD_MS)
    rows_out(out / "01-income-health-ohio.csv", table)
    d4.write_meta(
        out / "01-income-health-ohio", title="Income and eight health measures in Ohio", width="wide",
        caption="Each dot is one of 3,115 census tracts; income of $250k or more is shown at $250k. Health figures are "
                "model-based estimates. Rank correlation compares the order of tracts on income and on health. It runs "
                "from \u22121 to 1; 0 means no pattern.",
        source="Census Bureau, American Community Survey 2020-2024; CDC PLACES 2025", method_link=METHOD,
        alt="Animated scatter plot of 3,115 Ohio census tracts in blue, cycling through eight health measures, with median "
            "household income across and the share of adults up. In every frame the dots are highest at low incomes and fall as "
            "income rises, flattening above about $100,000. Rank correlation with income: food insecurity \u22120.87, fair or poor "
            "health \u22120.86, no leisure-time activity \u22120.82, smoking \u22120.80, short sleep \u22120.78, diabetes "
            "\u22120.74, obesity \u22120.74, loneliness \u22120.70.")

    figs, table = [], []
    for mode, label in MAP.TOTAL_FRAMES:
        fig, vals, incs, cuts, meta = map_frame(mode)
        figs.append(fig)
        table += [("FY2014 to FY2025", round(v, 2), "%s County, %s" % (p["NAME"], label.lower())) for v, p in vals]
    gif(figs, out / "02-jobsohio-map.gif", MAP.HOLD_MS)
    rows_out(out / "02-jobsohio-map.csv", table)
    print("  placed", meta["placed"], "income", incs[0], incs[-1], "cuts", cuts)
    d4.write_meta(
        out / "02-jobsohio-map", title="Where JobsOhio\u2019s grant money went in Ohio", width="wide",
        caption="%s placed in an Ohio county, FY2014 to FY2025. Tracts are in five equal groups by income; darker is poorer."
                % MAP.money(meta["placed"]),
        source="JobsOhio Form 990, Schedule I; Census Bureau, American Community Survey 2020-2024", method_link=METHOD,
        alt="Animated map of Ohio. Census tracts are shaded blue by median household income in five equal groups, darker for "
            "poorer. Orange circles on each county show JobsOhio grant dollars, alternating between total dollars and dollars per "
            "person. By total, the largest are Cuyahoga at $227.7 million, Franklin at $150.3 million and Licking at $145.9 "
            "million. Per person, the largest are Licking at $802, Belmont at $566 and Logan at $456.")

    def draw(fig):
        ax = fig.add_axes([770 / 1680, 235 / 1080, 780 / 1680, 755 / 1080])
        money_map(ax, "total", 24, 0.6)
        k = 72 / d4.DPI
        fig.text(790 / 1680, 185 / 1080, "Grant dollars by county", fontsize=28 * k, color=CIRCLE_TEXT, va="center", **BOLD)
        fig.text(790 / 1680, 143 / 1080, "(circle area)", fontsize=26 * k, color=d4.TEXT_MUTED, va="center")
        swatches(fig, 1190 / 1680, 170 / 1080, 360 / 1680, 30 / 1080)
        fig.text(1190 / 1680, 143 / 1080, "Lower", fontsize=26 * k, color=d4.TEXT_MUTED, va="center")
        fig.text(1550 / 1680, 143 / 1080, "Higher", fontsize=26 * k, color=d4.TEXT_MUTED, va="center", ha="right")
        fig.text(1370 / 1680, 105 / 1080, "Household income", fontsize=26 * k, color=d4.TEXT_MUTED, va="center", ha="center")
    cover(slug, "DATA STORY", ["Where JobsOhio\u2019s", "grant money", "landed"], ["Ohio counties, fiscal", "years 2014 to 2025"], draw)


# ---- jobsohio-grants ---------------------------------------------------------

def grants():
    """The two-by-two on the old cover, each share of dollars drawn as a square's area."""
    cell = CARDS.figures()["cell"]
    print("  shares of dollars, shares of companies:", {k: (round(a, 1), round(b, 1)) for k, (a, b) in cell.items()})

    def draw(fig):
        ax = fig.add_axes([690 / 1680, 150 / 1080, 860 / 1680, 780 / 1080])
        ax.set_xlim(0, 860)
        ax.set_ylim(780, 0)
        ax.axis("off")
        k = 72 / d4.DPI
        side = 410 / max(c for c, _ in cell.values()) ** 0.5
        cx, cy = {"ohio": 295, "other": 640}, {"small": 235, "large": 560}
        ax.text(60, 20, "Grant dollars to businesses (square area)", fontsize=30 * k, ha="left", va="center", **BOLD)
        for h, lab in (("ohio", "Based in Ohio"), ("other", "Based elsewhere")):
            ax.text(cx[h], 85, lab, fontsize=28 * k, color=d4.TEXT_MUTED, ha="center", va="center")
        for s, lab, slot in (("small", "Small", 0), ("large", "Large", 1)):
            ax.text(60, cy[s], lab, fontsize=30 * k, color=d4.SERIES_TEXT[slot], ha="left", va="center", **BOLD)
            for h in cx:
                a = side * cell[(s, h)][0] ** 0.5
                ax.add_patch(Rectangle((cx[h] - a / 2, cy[s] - a / 2), a, a, color=d4.SERIES[slot], linewidth=0))
    cover("jobsohio-grants", "INTERACTIVE TOOL", ["Every JobsOhio", "grant, in one", "searchable tool"],
          ["Fiscal years", "2014 to 2025"], draw)


POSTS = {"ohio-income-health": income_health, "jobsohio-grants": grants}

if __name__ == "__main__":
    for s in sys.argv[1:] or POSTS:
        POSTS[s]()
        print("done", s)
