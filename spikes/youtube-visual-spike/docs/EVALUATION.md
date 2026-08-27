# Evaluation methodology

## The question

> If a multimodal model received the full transcript plus only these candidate
> frames, would it have essentially all the important information a human
> watching the video would get?

That question is recall-shaped. Missing an important diagram is much worse than
keeping two similar screenshots, so **precision is reported but never optimised
toward**, and every decision rule below breaks ties in favour of recall.

## Ground truth

Each test video is rendered from a script, so every visual state is known by
construction and written out as a machine-readable timeline alongside the video.
No human annotation is involved, and the same ground truth can be replayed
against every future threshold change at zero cost.

A ground-truth entry is a distinct **information state**, not a shot:

```json
{
  "state_id": "A_speaker",
  "label": "Presenter to camera",
  "importance": "low",
  "occurrences": [[6.0, 46.0], [58.0, 88.0], [98.0, 128.0]],
  "note": "recurs 5x; one candidate covering any occurrence is sufficient"
}
```

The `state_id` is what recall counts. A talking-head shot that returns five
times is **one** state with five occurrences, so covering it once is complete
coverage and covering it forty times is redundancy — which is exactly the
distinction the brief cares about.

`importance` separates states that carry information a viewer would lose
(`high`) from filler (`low`). The headline number counts only `high`.

## Metrics

Let `G` be the ground-truth states, `G_high ⊆ G` those marked important, and `C`
the retained candidate timestamps. A candidate `t` **matches** state `i` when it
falls inside any occurrence window of that state, padded by a tolerance `τ`:

```
match(t, i)  ⇔  ∃ (start, end) ∈ occurrences(i) :  start − τ ≤ t ≤ end + τ
```

For states on screen for less than 3 seconds the window collapses to `±τ` around
the midpoint, so a brief state cannot be trivially matched by a distant frame.

**τ = 0.25 s**, and this is deliberately tight. The ground truth is exact by
construction, and every saved frame carries its true presentation timestamp, so a
candidate should be credited to the state that is *actually on screen* at that
moment. Matching is against the whole interval a state is on screen — not its
onset — which already accommodates the pipeline shifting a frame up to ~2.5 s
later while it waits for the picture to settle.

A wide tolerance would be the dangerous kind of generous here: with ±2 s, a
single frame near a boundary is credited to *both* the state before it and the
state after it, which inflates recall in exactly the direction this evaluation
must not flatter. Use ~2 s only for human-annotated ground truth, where the
annotated boundaries are themselves imprecise.

| Metric | Definition |
|---|---|
| `recall_all` | `|{i ∈ G : ∃t, match(t,i)}| / |G|` |
| `recall_high` | the same over `G_high` |
| **`missed_high`** | `|G_high|` − covered — **the headline number**, reported as a count *and* a list of what was missed |
| `redundancy` | matched candidates ÷ covered states (1.0 = no redundancy) |
| `unmatched` | candidates matching no state — reported, not penalised |
| `compression_ratio` | source frames ÷ candidates kept |

A count alone hides severity, so `missed_high` always ships with the labels of
the states that were missed. One missed pricing table is not one missed
transition frame.

## Comparing two configurations

Hold the corpus, the ground truth, the tolerance and the matching code constant;
vary only the detector configuration (`tools/run_corpus.py` exists to make that
the only difference). Then decide lexicographically:

1. **Fewer `missed_high`, summed across the corpus, wins outright** — regardless
   of candidate count.
2. If tied, **higher `recall_all`** wins; treat a one-state swing as a tie at
   this sample size.
3. Only if recall is genuinely tied, prefer **fewer candidates** (cheaper for the
   downstream model, faster to review).
4. Regardless of the aggregate: a regression in `missed_high` on **any single
   video** is a blocker, because averaging over five videos hides one going badly
   wrong.

## Finding false negatives

You cannot see what is not there, so the contact sheet builds three views
specifically to make absence visible:

- **Coverage filmstrip** — a uniform sample of the entire video with a marker
  above every position that has a candidate nearby. A red run is a stretch with
  no candidate, which turns "did we miss anything in 30 minutes?" into "go and
  check these two gaps."
- **Rejected candidates** (`--diagnostic`) — every change that was considered and
  dropped, with the reason. This separates *the detector never fired here* (a
  blind spot needing a new signal) from *it fired and a threshold rejected it* (a
  cheap fix).
- **Signal-over-time plot** — the raw per-sample change signal with the retained
  candidates ticked underneath. A tall peak with no tick under it is a threshold
  problem; a flat stretch over content you know changed is a metric problem.

## What synthetic ground truth does and does not prove

This matters more than any number in the test report, so it is stated plainly.

**It does prove:** the detector's mechanics work. It fires on discrete changes,
on gradual accretion and on localised changes; it is not blind to slow fades; no
minimum-gap parameter silently swallows valid states; deduplication keeps
progressive diagram steps apart; and it does not fire on compression noise,
exposure drift, a moving cursor or a blinking caret. Those are real properties,
measured exactly, and they are re-checkable in seconds after any threshold
change. The corpus is deliberately adversarial about it: every video is encoded
with real x264 at realistic bitrates, several carry added sensor grain, the
talking head has camera jitter and continuous facial motion, and the software
tutorial runs a blinking caret and a drifting mouse pointer throughout.

**It does not prove** that the thresholds are right for real YouTube video.
Real footage brings variable frame rates, webcam picture-in-picture overlays,
camera pans and zooms, browser chrome, notification pop-ups, hand-held shake,
aggressive VBR compression, and a fuzziness about what counts as "new
information" that scripted content is engineered to avoid. A detector can score
perfect recall on synthetic content and still miss real states.

So: **synthetic recall is a necessary gate, not a sufficient one.** It should be
run on every change. It cannot be the basis for a ship decision on its own. The
outstanding work is a human-annotated pass over a handful of real videos — which
this environment could not perform, because its egress policy blocks YouTube
(see `docs/FINDINGS.md`, "What could not be validated here").

## Annotating real videos, when that becomes possible

The protocol the synthetic corpus stands in for:

1. Fix a set of about five real videos spanning the content types the product
   will see, and freeze it as the regression benchmark.
2. Two annotators independently scrub each video and log every visual state that
   carries **new, non-redundant** information: a timestamp range, a one-line
   description, and `high`/`low`. Granularity guidance: a diagram built over 30
   seconds is 2–4 checkpoints, not every stroke; a slide with a laser pointer
   moving over it is one state; a scrolling document is one state per screenful.
   The test: *if a viewer paused there, screenshotted, and threw away the rest,
   would they have lost something?*
3. Merge by **union plus adjudication**, not intersection. When in doubt,
   include — an over-generous ground truth is safe under a recall-weighted
   metric, whereas a state missing from ground truth silently hides a real
   failure. Expect roughly 1.5–2× video runtime per annotator.
4. Run `tools/evaluate.py` against the merged file. It needs no changes: the
   ground-truth schema is the same one the corpus generator emits.
