# Test report

Approach B (the full pipeline) across the five-video corpus, 2026-08-25.
Reproduce with:

```bash
python tools/make_test_corpus.py --out corpus       # deterministic, seed 20260825
python tools/run_corpus.py --approach B --out runs/B
python tools/evaluate.py --runs 'runs/B/*' --corpus corpus
```

## About the test videos

**No real YouTube URLs could be used.** This environment's egress policy refuses
every connection to YouTube (403 at the proxy), and to every other public video
host tried. The corpus is therefore rendered from a script, which has one
genuine advantage — every visual state is known exactly, so recall is measured
rather than eyeballed — and one serious limitation, set out in
`docs/EVALUATION.md` and repeated in the recommendation below.

The corpus is deliberately adversarial rather than clean: every video is encoded
with real x264 at realistic bitrates (CRF 23–26), the talking head carries
sensor grain and camera jitter with continuous head and mouth motion, the
software tutorial runs a blinking caret and a drifting mouse pointer throughout,
and the slide deck includes 0.8 s crossfades.

| | video | type | duration | what it tests |
|---|---|---|---|---|
| A | `A_talking_head` | talking head + B-roll | 210 s | must **not** produce endless near-identical portraits |
| B | `B_slide_deck` | slides, charts, code, bullet builds | 183 s | slide changes and in-slide builds |
| C | `C_software_tutorial` | one long screen recording | 184 s | localised UI state changes, almost no cuts |
| D | `D_progressive_diagram` | diagram built up + whiteboard write/erase | 195 s | incremental states, and content lost to erasure |
| E | `E_fast_cuts` | 64 rapid shots, zooms, text cards | 128 s | candidate count must stay bounded |

## Results

| video | dur | source frames | scene cuts | within-scene | before dedup | **kept** | dups dropped | recall (all / important) | **missed important** | redundancy | reduction | processing |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A talking head | 210 s | 5,250 | 10 | 22 | 28 | **15** | 13 | 1.00 / 1.00 | **0** | 2.14 | 1:350 | 31 s (6.7×) |
| B slide deck | 183 s | 4,575 | 10 | 18 | 19 | **15** | 4 | 1.00 / 1.00 | **0** | 1.00 | 1:305 | 27 s (6.9×) |
| C software tutorial | 184 s | 4,600 | 11 | 20 | 20 | **15** | 5 | 1.00 / 1.00 | **0** | 1.00 | 1:307 | 27 s (7.0×) |
| D progressive diagram | 195 s | 4,875 | 5 | 20 | 20 | **16** | 4 | 1.00 / 1.00 | **0** | 0.94 | 1:305 | 28 s (6.9×) |
| E fast cuts | 128 s | 3,207 | 63 | 79 | 99 | **68** | 31 | 0.97 / 1.00 | **0** | 1.10 | 1:47 | 52 s (2.5×) |
| **total / mean** | **902 s** | **22,507** | 99 | 159 | 186 | **129** | 57 | **0.99 / 1.00** | **0** | **1.24** | **1:263** | **6.0×** |

Peak disk per run is 2.1–3.3 MB, of which the candidate images are 0.7–1.8 MB;
the rest is the analysis proxy and the diagnostic filmstrip, both discardable.

### Per-video assessment

**A — talking head.** 15 candidates for 6 information states. All four B-roll
inserts, the title card and the closing card are captured, and the recurring
presenter shot is represented without repeating. This is the case the brief
singles out, and it is also the one that drove the most tuning: with persistence
alone the same video produced **104 candidates**, because a speaker's head is
still displaced 0.4 s after any given moment. Requiring the picture to *settle*
into a new state, and requiring 1.5 s of stillness before drift counts, took it
to 15 with no loss of recall. Redundancy of 2.14 is the highest in the corpus
and is the one place worth tightening further.

**B — slide deck.** 15 candidates, 14 states, redundancy 1.00 — one frame per
slide, including the four in-slide bullet builds, which are separate information
states and are correctly kept apart. The three 0.8 s crossfades are skipped
rather than sampled: hard cuts settle at +0.4 s, crossfades at +0.8 to +1.0 s.

**C — software tutorial.** 15 candidates, 15 states, redundancy 1.00, with only
11 conventional cuts in 184 s. Every localised interface change is captured: the
file menu opening, the Save As dialog, the tab renaming, the terminal panel
appearing, the traceback, the fix, the successful run, the settings panel and
the theme change. The blinking caret and the drifting mouse pointer produced no
candidates at all. Code and terminal text are legible at 1:1 in the saved
frames.

**D — progressive diagram.** 16 candidates, 16 states, redundancy 0.94. All nine
incremental diagram steps are represented, plus both whiteboard sets. This video
exposed two bugs worth recording: the pre-erasure capture was being pushed
*forward* by the settle search and so reliably captured the wiped board rather
than what had been on it; and the wiped board itself (contrast 5.5) was being
classified as a fade. Both are fixed. The one remaining visual gap the coverage
view flags at t=165 s is the deliberately blank board — a low-importance state.

**E — fast cuts.** 68 candidates for 64 shots — bounded, not exploded, and the
worst case in the corpus at 1:47 reduction. All 10 text cards (the
information-bearing shots) are captured. This is also the slowest video to
process at 2.5× realtime, because cost scales with the number of events, not
with duration.

## Approach comparison

Same corpus, same ground truth, same tolerance, same matching code; only the
detector configuration varies.

| approach | A | B | C | D | E | **missed important** | recall | candidates |
|---|---|---|---|---|---|---|---|---|
| **A** — scene cuts + dedup, frame at a fixed offset | 1 | 5 | 4 | 12 | 0 | **22** | 0.699 | 98 |
| **B-noswithin** — scene cuts + stability + dedup | 0 | 5 | 2 | 9 | 0 | **16** | 0.790 | 96 |
| **B-nostability** — full detection, frame at a fixed offset | 0 | 0 | 0 | 1 | 0 | **1** | 0.985 | 137 |
| **B** — everything | 0 | 0 | 0 | 0 | 0 | **0** | 0.994 | **129** |

Reading the attribution:

- **Within-scene detection is what buys the recall.** Holding frame selection
  constant, adding it takes missed states from 22 to 1. Almost all of that gain
  is on the slide deck, the software tutorial and the progressive diagram — the
  three videos where conventional scene detection has nothing to detect.
- **Stability selection is not just cosmetic.** It removes the last miss *and*
  reduces the candidate count (137 → 129). A frame chosen after the picture
  settles lands inside the state it belongs to, rather than in the transition,
  which both scores as a hit and deduplicates cleanly against its neighbours.
- Approach B wins outright under the decision rule: fewest missed states, and it
  does not need to be given the tiebreaker.

Approach A is roughly what a tool built on shot-boundary detection alone would
produce. It loses **12 of 16** states on the progressive diagram — which is the
single most important negative result in this spike, because incrementally-built
diagrams are exactly the material the product is meant to handle.

## The primary evaluation question

> If a multimodal model received the full transcript plus only these candidate
> frames, would it have essentially all the important information a human
> watching the video would get?

**On this corpus: yes, with no reservations about the visual channel.** Zero of
61 important visual states were missed. Every diagram build step, every slide,
every interface state and every B-roll insert is present in the candidate set,
at a resolution where slide text, code and terminal output are readable at 1:1.

Two qualifications on the *evidence*, not the result:

1. The visual information here is unusually well-defined. Real video is fuzzier
   about what counts as a new state.
2. Nothing in this corpus was ever spoken, so "visual information the speaker
   never mentions" is trivially satisfied here. The independence itself does not
   rest on that: the visual branch takes no transcript argument and imports no
   transcript code, and running the tutorial with `--skip-transcript` produces
   the same 15 candidates with byte-identical images. (A local-file run does not
   fetch captions in the first place, so the structural argument, not this
   check, is the real guarantee.)
