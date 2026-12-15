#!/usr/bin/env python3
from __future__ import annotations

import csv
import argparse
import math
import os
from pathlib import Path

os.environ.setdefault("MPLCONFIGDIR", "/tmp/specmine-matplotlib")
os.environ.setdefault("XDG_CACHE_HOME", "/tmp/specmine-xdg-cache")
os.environ.setdefault("MPLBACKEND", "Agg")
import matplotlib.pyplot as plt

from common import OUTPUTS

FEATURES=["bundle_n_words","bundle_n_headings","bundle_n_checkboxes","bundle_has_acceptance_criteria","bundle_has_requirements","bundle_has_edge_cases","bundle_n_clarification_markers"]
SCORES=["clarity_score","specificity_score","traceability_score","tests_score","average_score"]


def validated_rows(rows):
    """Exclude failed rows, including old CSVs with leaked rejected scores."""
    selected = []
    for row in rows:
        if row.get("processing_status") not in ("success", "cached"):
            continue
        try:
            scores = [int(row[column]) for column in SCORES[:-1]]
            average = float(row["average_score"])
            if not all(1 <= score <= 5 for score in scores):
                continue
            if not math.isfinite(average) or not math.isclose(average, sum(scores) / 4, abs_tol=1e-9):
                continue
        except (KeyError, TypeError, ValueError):
            continue
        selected.append(row)
    return selected


def corr(xs,ys):
    pairs=[(float(x),float(y)) for x,y in zip(xs,ys) if x not in (None,"") and y not in (None,"")]
    if len(pairs)<2:return float("nan")
    a,b=zip(*pairs); ma=sum(a)/len(a); mb=sum(b)/len(b)
    num=sum((x-ma)*(y-mb) for x,y in pairs); den=math.sqrt(sum((x-ma)**2 for x in a)*sum((y-mb)**2 for y in b))
    return num/den if den else float("nan")


def main():
    parser=argparse.ArgumentParser(description="Analyze one model/configuration's score export")
    parser.add_argument("--output-dir",type=Path,default=OUTPUTS)
    args=parser.parse_args()
    path=args.output_dir/"spec_scores.csv"; graphs=args.output_dir/"graphs"; graphs.mkdir(parents=True,exist_ok=True)
    with path.open(newline='',encoding='utf-8') as fh: rows=list(csv.DictReader(fh))
    total = len(rows)
    rows = validated_rows(rows)
    if not rows:
        raise SystemExit("No validated scores available; correlation graph was not regenerated.")
    models = {r.get("model", "unknown") for r in rows}
    if len(models) > 1:
        raise SystemExit("Multiple models in CSV; export a single model before generating correlations.")
    modes={(r.get("thinking_mode") or "default",r.get("evidence_mode") or "strict") for r in rows}
    if len(modes)>1:
        raise SystemExit("Multiple inference/evidence modes in CSV; analyze each configuration separately.")
    thinking_mode,evidence_mode=next(iter(modes))
    review_count=sum(str(r.get("requires_evidence_review","")).lower()=="true" for r in rows)
    score_cols=[s for s in SCORES if any(r.get(s) for r in rows)]; cols=score_cols+FEATURES
    matrix=[[corr([r.get(a) for r in rows],[r.get(b) for r in rows]) for b in cols] for a in cols]
    fig,ax=plt.subplots(figsize=(max(8,len(cols)*.75),max(7,len(cols)*.7)))
    im=ax.imshow(matrix,vmin=-1,vmax=1,cmap="coolwarm"); ax.set_xticks(range(len(cols)),[c.replace("bundle_","") for c in cols],rotation=50,ha="right"); ax.set_yticks(range(len(cols)),[c.replace("bundle_","") for c in cols])
    title=f"Spec rubric/structural feature correlations (n={len(rows)}; model={next(iter(models))})\nThinking: {thinking_mode}; evidence: {evidence_mode}; outcome analysis pending"
    if review_count:
        title+=f"\nEvidence requires review in {review_count} rows"
    ax.set_title(title)
    fig.colorbar(im,ax=ax,label="Pearson correlation"); fig.tight_layout(); fig.savefig(graphs/"correlation_matrix.png",dpi=180); plt.close(fig)
    print(f"Wrote {graphs/'correlation_matrix.png'} using {len(rows)} accepted score rows; excluded {total-len(rows)} rows; {review_count} rows need evidence review; follow-up-fix graphs withheld pending validated outcomes")


if __name__=="__main__": main()
