# YouTube transcript + visual frame extraction — technical spike

A local prototype that takes a public YouTube URL and produces two
**independent** outputs:

1. a complete timestamped transcript, and
2. a compact set of visually significant candidate frames, discovered
   **without reading the transcript at all**.

This is a spike, not a product. There is no web interface, no AI summarisation,
no database and no deployment. The question it exists to answer is:

> If a multimodal model received the full transcript plus only these candidate
> frames, would it have essentially all the important information a human
> watching the video would get?

**Answer, on the test corpus: yes — zero of 61 important visual states missed,
at 129 candidate frames from 22,507 source frames.** The conclusion, including
what has *not* been demonstrated, is in
[`docs/RECOMMENDATION.md`](docs/RECOMMENDATION.md).

- [`docs/RECOMMENDATION.md`](docs/RECOMMENDATION.md) — the verdict and what to do next
- [`docs/FINDINGS.md`](docs/FINDINGS.md) — technical findings, thresholds, failure modes, risks
- [`docs/TEST_REPORT.md`](docs/TEST_REPORT.md) — per-video results and the approach comparison
- [`docs/EVALUATION.md`](docs/EVALUATION.md) — methodology, and what synthetic ground truth does not prove

> **Note:** this environment blocks YouTube at the network egress policy, so the
> visual pipeline is validated end to end while the retrieval half has never
> been executed. That is the first thing to close — see the recommendation.

## Install

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
# ffmpeg and ffprobe must be on PATH (validated against 6.1.1)
```

## Run

```bash
python analyse.py "https://www.youtube.com/watch?v=VIDEO_ID"
python analyse.py --local path/to/video.mp4 --diagnostic
python analyse.py --local video.mp4 --set within_scene.tile_hot_delta=30
```

Output:

```
output/
    transcript.json     timestamped segments + caption metadata (or a recorded reason there are none)
    frames.json         every retained frame with the reasons and scores behind it
    rejected.json       what was considered and dropped, and why
    frames/             the candidate images
    frames/filmstrip/   a uniform sample of the whole video, for the coverage view
    contact_sheet.html  ← open this
    work/               proxy video, detector score traces
```

`contact_sheet.html` is the point of the whole thing. It shows the candidates in
order, a coverage filmstrip that makes **gaps** visible, the raw detector signal
over time, and (with `--diagnostic`) the rejected candidates and why they lost.

## How it works

```
                         YouTube URL
                              |
                  VideoSource.acquire_for_analysis()
                              |
              +---------------+----------------+
              |                                |
      transcript branch                  visual branch
      captions, may fail                 never sees the transcript
              |                                |
              |                     downscaled analysis proxy
              |                                |
              |          +---------------------+--------------------+
              |          |                     |                    |
              |    scene cuts          within-scene change     safety sampling
              |    (PySceneDetect)     (tiles + components,     (coverage floor)
              |                         drift, pre-erasure)
              |          |                     |                    |
              |          +---------------------+--------------------+
              |                                |
              |                     settle-window frame selection
              |                                |
              |                       perceptual dedup
              |                                |
              +---------------+----------------+
                              |
              transcript.json · frames.json · contact_sheet.html
                              |
                    FUTURE: multimodal relevance filtering
```

The visual branch takes no transcript argument and imports no transcript code.
`--skip-transcript` runs it with the transcript branch switched off entirely, and
`--local` runs the whole thing with no network at all.

## Layout

```
analyse.py                        CLI
config.yaml                       every tunable threshold, with the reasoning
src/errors.py                     the explicit failure modes
src/youtube/url.py                URL/ID parsing
src/youtube/video_source.py       the ONLY file that imports yt_dlp
src/youtube/transcript_source.py  captions, with a second independent fallback
src/visual/decode.py              ffmpeg framing; exact per-frame timestamps
src/visual/metrics.py             cheap local image metrics
src/visual/scene_detection.py     PySceneDetect wrapper (Category A)
src/visual/visual_change_detection.py  within-scene change (Categories B and C)
src/visual/frame_selection.py     settle window, fade skip, sharpness
src/visual/deduplication.py       near-duplicate suppression
src/output/                       transcript.json, frames.json, contact sheet
src/pipeline.py                   orchestration
tools/make_test_corpus.py         renders the test corpus + its ground truth
tools/run_corpus.py               runs one configuration across the corpus
tools/evaluate.py                 scores a run against ground truth
tests/test_spike.py               checks for the claims the spike rests on
```

Everything YouTube-specific — player clients, PO tokens, format selectors — is
confined to `src/youtube/`. If YouTube changes how access works, that directory
changes and the visual pipeline does not.

## Reproducing the evaluation

```bash
python tools/make_test_corpus.py --out corpus     # ~4 min, deterministic
python tools/run_corpus.py --approach B --out runs/B
python tools/evaluate.py --runs 'runs/B/*' --corpus corpus
python tests/test_spike.py
```

The corpus is synthetic, so every visual state is known by construction and
recall is measurable exactly rather than by eye. What that does and does not
prove is set out honestly in [`docs/EVALUATION.md`](docs/EVALUATION.md) — it is
a necessary gate, not a sufficient one.
