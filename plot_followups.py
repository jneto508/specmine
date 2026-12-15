"""Draw the presentation's grade-by-follow-up chart from replayed counts."""
from collections import Counter

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch
from matplotlib.ticker import MultipleLocator

categories = [
    ("verified_fix", "Verified fix", "#126C65"),
    ("candidate_only", "Unverified fix candidate", "#E2A84C"),
    ("complete_zero", "Complete window, zero fixes", "#537CAD"),
    ("screen_no_signal", "Screened, no qualifying signal", "#A3ADBD"),
    ("no_usable_link", "No usable implementation link", "#E0E5EB"),
]


def plot_followups(series, base, inferred):
    plot_counts = {row["grade"]: row for row in series}
    outcomes = Counter()
    for row in series:
        outcomes.update({key: row[key] for key, _, _ in categories})
    plt.rcParams.update({
        "font.family": "DejaVu Sans",
        "font.size": 10,
        "text.color": "#17263A",
        "axes.labelcolor": "#41516A",
        "xtick.color": "#41516A",
        "ytick.color": "#17263A",
        "pdf.fonttype": 42,
        "figure.facecolor": "white",
        "axes.facecolor": "white",
    })
    fig = plt.figure(figsize=(11.8, 8.0))
    ax = fig.add_axes([0.116, 0.207, 0.83, 0.532])
    grades = list(plot_counts)
    ys = list(range(len(grades)))
    totals = [sum(plot_counts[g][key] for key, _, _ in categories) for g in grades]

    fig.text(0.071, 0.941, "Spec grades and follow-up fix signals",
             fontsize=27, weight="bold", va="top")
    fig.text(0.073, 0.883,
             "500 graded OpenSpec packages   |   History cutoff Dec 14, 2026",
             fontsize=12, color="#495C75", va="top")
    fig.legend(
        handles=[Patch(facecolor=color, label=f"{label} ({outcomes[key]})") for key, label, color in categories],
        loc="upper left", bbox_to_anchor=(0.072, 0.837),
        frameon=False, ncol=3, fontsize=9.3, handlelength=1.13,
        handletextpad=0.55, columnspacing=1.6, borderaxespad=0.0, labelspacing=0.66,
    )

    left = [0] * len(grades)
    for key, _, color in categories:
        width = [plot_counts[grade][key] for grade in grades]
        ax.barh(ys, width, left=left, height=0.65, color=color, zorder=3)
        left = [start + length for start, length in zip(left, width)]
    for y, total in zip(ys, totals):
        ax.annotate(f"{total}", (total, y), xytext=(6, 0), textcoords="offset points",
                    va="center", color="#364860", fontsize=9.5)

    ax.set_xlim(0, max(totals) * 1.10)
    ax.set_ylim(len(grades) - 0.45, -0.55)
    ax.set_yticks(ys, grades)
    ax.set_ylabel("Mean saved spec grade (out of 5)", labelpad=18, fontsize=11, weight="normal")
    ax.set_xlabel("Number of specs", labelpad=9, fontsize=11, weight="normal")
    ax.xaxis.set_major_locator(MultipleLocator(50))
    ax.grid(axis="x", color="#E0E6EF", linewidth=0.85, zorder=1)
    ax.tick_params(axis="both", length=0, pad=7)
    for spine in ax.spines.values():
        spine.set_visible(False)

    fig.add_artist(plt.Line2D([0.073, 0.946], [0.122, 0.122], transform=fig.transFigure,
                             linewidth=0.8, color="#DDE4ED"))
    fig.text(0.073, 0.098,
             "Candidates show corrective language and either touch a focal file or reference the implementation.",
             size=9.5, color="#415570")
    fig.text(0.073, 0.070,
             "A screened spec with no qualifying signal still has an unresolved outcome. Some windows are shorter than 180 days.",
             size=9.5, color="#415570")
    fig.text(0.073, 0.042,
             f"Implementation links are inferred for {inferred} of the {outcomes['candidate_only']} candidate-only specs.",
             size=9.5, color="#415570")
    fig.savefig(base.with_suffix(".png"), dpi=200)
    fig.savefig(base.with_suffix(".pdf"))
    plt.close(fig)


