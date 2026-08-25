"""Builds contact_sheet.html — the primary manual-evaluation surface.

Three views, in the order they are useful:

  Candidates  every retained frame in chronological order, with the timestamp,
              the reasons it was kept and the detector scores behind it.
  Coverage    a dense uniform filmstrip of the whole video with a marker above
              every sampled position that has a candidate near it. Absence is
              the thing a grid of kept frames structurally cannot show, so this
              is what makes a false negative visible: a run of filmstrip cells
              with no marker is a gap to go and check.
  Rejected    frames that were considered and dropped, with the reason. This
              separates "the detector never saw it" from "the detector saw it
              and a threshold rejected it" — two failures with different fixes.

Deliberately plain: no build step, no external assets, opens from disk.
"""

from __future__ import annotations

import html
import json
from pathlib import Path

CSS = """
:root { --bg:#fbfbfc; --fg:#1a1c22; --muted:#6b7280; --line:#e3e5ea; --accent:#2563eb;
        --warn:#b45309; --bad:#b91c1c; --good:#15803d; }
* { box-sizing:border-box; }
body { margin:0; padding:24px; background:var(--bg); color:var(--fg);
       font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; }
h1 { font-size:22px; margin:0 0 4px; }
h2 { font-size:16px; margin:32px 0 12px; padding-bottom:6px; border-bottom:1px solid var(--line); }
.sub { color:var(--muted); margin-bottom:18px; }
.summary { display:flex; flex-wrap:wrap; gap:8px 28px; padding:14px 18px; background:#fff;
           border:1px solid var(--line); border-radius:8px; margin-bottom:8px; }
.summary div { min-width:150px; }
.summary b { display:block; font-size:19px; }
.summary span { color:var(--muted); font-size:12px; text-transform:uppercase; letter-spacing:.04em; }
.grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(340px,1fr)); gap:16px; }
.card { background:#fff; border:1px solid var(--line); border-radius:8px; overflow:hidden;
        display:flex; flex-direction:column; }
.card img { width:100%; display:block; background:#eee; cursor:zoom-in; }
.card .meta { padding:9px 11px; font-size:12px; }
.card .ts { font-weight:600; font-variant-numeric:tabular-nums; }
.card .num { color:var(--muted); float:right; }
.tags { margin:6px 0 0; }
.tag { display:inline-block; padding:1px 7px; margin:2px 3px 0 0; border-radius:10px;
       font-size:11px; background:#eef2ff; color:#3730a3; }
.tag.cut { background:#ecfdf5; color:#065f46; }
.tag.local { background:#fef3c7; color:#92400e; }
.tag.safety { background:#f3f4f6; color:#4b5563; }
.tag.erase { background:#fee2e2; color:#991b1b; }
.scores { margin-top:6px; color:var(--muted); font-family:ui-monospace,SFMono-Regular,Menlo,monospace;
          font-size:11px; white-space:pre-wrap; }
.tx { margin-top:7px; padding-top:7px; border-top:1px dashed var(--line); color:#374151;
      font-style:italic; max-height:60px; overflow:auto; }
.film { display:flex; flex-wrap:wrap; gap:2px; background:#fff; padding:10px;
        border:1px solid var(--line); border-radius:8px; }
.cell { position:relative; }
.cell img { display:block; width:96px; height:54px; object-fit:cover; background:#ddd; }
.cell .bar { height:5px; margin-top:1px; background:#e5e7eb; }
.cell.hit .bar { background:var(--good); }
.cell.gap .bar { background:var(--bad); }
.cell .t { font-size:9px; color:var(--muted); text-align:center;
           font-variant-numeric:tabular-nums; }
.legend { margin:10px 0 0; color:var(--muted); font-size:12px; }
.sw { display:inline-block; width:10px; height:10px; border-radius:2px; margin:0 4px 0 12px; }
table { border-collapse:collapse; width:100%; background:#fff; font-size:12px; }
th,td { border:1px solid var(--line); padding:5px 8px; text-align:left; vertical-align:top; }
th { background:#f6f7f9; position:sticky; top:0; }
td.n { font-variant-numeric:tabular-nums; white-space:nowrap; }
dialog { border:none; border-radius:8px; padding:0; max-width:96vw; max-height:96vh; }
dialog img { max-width:96vw; max-height:88vh; display:block; }
dialog .cap { padding:8px 12px; font-size:13px; }
details summary { cursor:pointer; font-weight:600; margin-bottom:10px; }
svg.trace { width:100%; height:130px; background:#fff; border:1px solid var(--line); border-radius:8px; }
"""

JS = """
document.addEventListener('click', e => {
  if (e.target.tagName === 'IMG' && e.target.closest('.card, .cell')) {
    const d = document.getElementById('lightbox');
    d.querySelector('img').src = e.target.dataset.full || e.target.src;
    d.querySelector('.cap').textContent = e.target.alt;
    d.showModal();
  }
});
document.addEventListener('keydown', e => {
  const d = document.getElementById('lightbox');
  if (e.key === 'Escape' && d.open) d.close();
});
"""


def _tag_class(reason: str) -> str:
    if "scene_change" in reason or reason == "whole_frame_change":
        return "cut"
    if reason in ("localised_change", "perceptual_change", "edge_density_change",
                  "accumulated_drift"):
        return "local"
    if reason == "pre_erasure":
        return "erase"
    if reason in ("safety_sample", "first_frame"):
        return "safety"
    return ""


def _fmt_ts(seconds: float) -> str:
    m, s = divmod(float(seconds), 60)
    h, m = divmod(int(m), 60)
    return f"{h:d}:{m:02d}:{s:05.2f}" if h else f"{m:d}:{s:05.2f}"


def _transcript_at(segments, t: float, window: float = 6.0) -> str:
    if not segments:
        return ""
    parts = [s["text"] for s in segments
             if s["start"] <= t + window and s["start"] + s["duration"] >= t - window]
    return " ".join(parts)[:260]


def _score_svg(trace: list, kept_times: list, duration: float) -> str:
    """Detector signal over time with kept candidates marked underneath."""
    if not trace or duration <= 0:
        return ""
    w, h, pad = 1000, 130, 6
    key = "changed_area"
    vals = [max(0.0, float(p.get(key, 0.0))) for p in trace]
    top = max(vals) or 1.0
    pts = []
    for p, v in zip(trace, vals):
        x = pad + (float(p["t"]) / duration) * (w - 2 * pad)
        y = h - 26 - (v / top) * (h - 44)
        pts.append(f"{x:.1f},{y:.1f}")
    marks = "".join(
        f'<line x1="{pad + (t / duration) * (w - 2 * pad):.1f}" y1="{h - 22}" '
        f'x2="{pad + (t / duration) * (w - 2 * pad):.1f}" y2="{h - 6}" '
        f'stroke="#2563eb" stroke-width="1.6"/>'
        for t in kept_times
    )
    return (
        f'<svg class="trace" viewBox="0 0 {w} {h}" preserveAspectRatio="none">'
        f'<polyline fill="none" stroke="#b45309" stroke-width="1" points="{" ".join(pts)}"/>'
        f'<line x1="{pad}" y1="{h - 24}" x2="{w - pad}" y2="{h - 24}" stroke="#e3e5ea"/>'
        f'{marks}</svg>'
        f'<p class="legend">Orange: per-sample changed-area signal (peak '
        f'{top:.4f}). Blue ticks: retained candidates. A tall peak with no tick '
        f'under it is a candidate the thresholds rejected.</p>'
    )


def build_contact_sheet(out_dir: Path, *, asset, frames: list, rejected: list,
                        filmstrip: list, transcript_segments: list, run_meta: dict,
                        trace: list, diagnostic: bool) -> Path:
    kept_times = [f["timestamp"] for f in frames]
    duration = float(asset.duration or 0.0)

    cards = []
    for i, f in enumerate(frames, 1):
        tags = "".join(
            f'<span class="tag {_tag_class(r)}">{html.escape(r)}</span>' for r in f["reason"])
        scores = json.dumps(f.get("metrics", {}), sort_keys=True)[:400]
        sel = json.dumps(f.get("selection", {}), sort_keys=True)[:300]
        tx = _transcript_at(transcript_segments, f["timestamp"])
        tx_html = f'<div class="tx">{html.escape(tx)}</div>' if tx else ""
        cards.append(f"""
        <div class="card">
          <a href="{html.escape(f['file'])}" target="_blank" rel="noopener">
            <img src="{html.escape(f['file'])}" loading="lazy"
                 alt="{html.escape(f['id'])} at {_fmt_ts(f['timestamp'])}"></a>
          <div class="meta">
            <span class="ts">{_fmt_ts(f['timestamp'])}</span>
            <span class="num">#{i} · {html.escape(f['id'])}</span>
            <div class="tags">{tags}</div>
            <div class="scores">{html.escape(scores)}
{html.escape(sel)}</div>
            {tx_html}
          </div>
        </div>""")

    cells = []
    for cell in filmstrip:
        covered = cell.get("covered", False)
        cls = "cell hit" if covered else "cell gap"
        dist = cell.get("distance", 1.0)
        title = (f"{_fmt_ts(cell['t'])} — nearest candidate {cell.get('nearest', '?')} "
                 f"at perceptual distance {dist:.3f}")
        cells.append(f"""
        <div class="{cls}" title="{html.escape(title)}">
          <img src="{html.escape(cell['file'])}" loading="lazy"
               alt="{html.escape(title)}">
          <div class="bar"></div><div class="t">{_fmt_ts(cell['t'])}</div>
        </div>""")

    rows = []
    for r in rejected:
        rows.append(
            f'<tr><td class="n">{_fmt_ts(r["timestamp"])}</td>'
            f'<td>{html.escape(r["reason"])}</td>'
            f'<td>{html.escape(r.get("origin", ""))}</td>'
            f'<td>{html.escape(json.dumps(r.get("metrics", {}), sort_keys=True)[:300])}</td></tr>')

    summary_items = [
        ("Duration", f"{duration:,.0f}s"),
        ("Source frames", f"{run_meta.get('source_frame_count', 0):,}"),
        ("Candidates kept", f"{len(frames)}"),
        ("Before dedup", f"{run_meta.get('candidates_before_dedup', 0)}"),
        ("Dropped as duplicate", f"{run_meta.get('duplicates_dropped', 0)}"),
        ("Scene cuts", f"{run_meta.get('scene_cuts', 0)}"),
        ("Within-scene events", f"{run_meta.get('within_scene_events', 0)}"),
        ("Reduction", f"1 : {run_meta.get('reduction_ratio', 0):,.0f}"),
        ("Processing", f"{run_meta.get('total_seconds', 0):.1f}s"),
    ]
    summary = "".join(f"<div><span>{html.escape(k)}</span><b>{html.escape(v)}</b></div>"
                      for k, v in summary_items)

    rejected_section = ""
    if diagnostic:
        rejected_section = f"""
    <h2>Rejected candidates ({len(rejected)})</h2>
    <p class="sub">Changes the detector saw and discarded. If an important visual
    state is missing from the candidate list, look for it here first: appearing
    in this table means a threshold rejected it (a cheap fix), while being
    absent from both lists means no signal fired at all (a harder one).</p>
    <table><thead><tr><th>Time</th><th>Reason</th><th>Origin</th><th>Metrics</th></tr></thead>
    <tbody>{''.join(rows) or '<tr><td colspan="4">Nothing was rejected.</td></tr>'}</tbody></table>"""

    doc = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Candidate frames — {html.escape(asset.title or asset.video_id)}</title>
<style>{CSS}</style></head><body>
<h1>{html.escape(asset.title or asset.video_id)}</h1>
<p class="sub">{html.escape(asset.video_id)} · {html.escape(asset.source)} ·
{asset.width}x{asset.height} · generated by the visual-extraction spike</p>
<div class="summary">{summary}</div>

<h2>Candidate frames ({len(frames)}) — chronological</h2>
<div class="grid">{''.join(cards)}</div>

<h2>Coverage filmstrip — where the gaps are</h2>
<p class="sub">A uniform sample every {run_meta.get('filmstrip_interval_s', 5)}s across the whole
video. A cell is green when some retained candidate <em>looks like</em> it
(perceptual distance &le; {run_meta.get('coverage', {}).get('phash_threshold', 0.16)}), not merely
when one sits nearby in time — so red means this moment&rsquo;s content is not
represented anywhere in the candidate set. Hover a cell for its nearest
candidate and distance. Covered:
<strong>{run_meta.get('coverage', {}).get('cells_covered', 0)} /
{run_meta.get('coverage', {}).get('filmstrip_cells', 0)}</strong>
({run_meta.get('coverage', {}).get('coverage_fraction', 0) * 100:.0f}%).</p>
<div class="film">{''.join(cells)}</div>
<p class="legend"><span class="sw" style="background:#15803d"></span>represented in the candidate set
<span class="sw" style="background:#b91c1c"></span>not represented — check these</p>

<h2>Detector signal over time</h2>
{_score_svg(trace, kept_times, duration)}
{rejected_section}

<dialog id="lightbox"><img src="" alt=""><div class="cap"></div></dialog>
<script>{JS}</script>
</body></html>"""

    path = out_dir / "contact_sheet.html"
    path.write_text(doc, encoding="utf-8")
    return path
