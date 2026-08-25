# Technical findings

Spike run 2026-08-25. Library versions: `yt-dlp 2026.8.19`,
`youtube-transcript-api 1.2.4`, `PySceneDetect 0.7.1`, `OpenCV 5.0.0`,
`ffmpeg 6.1.1`, Python 3.11.

---

## 0. What could not be validated here — read this first

**The sandbox this spike was built in blocks YouTube at the network egress
policy.** Every connection to `youtube.com`, `googlevideo.com` and `ytimg.com`
is refused with a 403 at the proxy's CONNECT, and so is every other public video
host that was tried (archive.org, Wikimedia, blender.org). This is an
organisation policy denial, not a bug, and it was not worked around.

The consequence is precise, and it bounds what this spike proves:

| Component | Validated? | How |
|---|---|---|
| Visual candidate discovery | **Yes**, end to end | 5-video corpus, exact ground truth |
| Frame selection, dedup, contact sheet | **Yes**, end to end | same |
| Timestamp accuracy | **Yes** | ffmpeg `showinfo` PTS, sub-frame |
| URL parsing, error classification | **Yes** | unit tests, 11 real yt-dlp messages |
| Adapter failure paths | **Yes**, against a real network failure | the blocked proxy exercised them |
| **yt-dlp actually downloading a video** | **No** | YouTube unreachable |
| **Caption retrieval against real YouTube** | **No** | YouTube unreachable |
| **Thresholds against real YouTube footage** | **No** | no real video obtainable |

Retrieval code is written against the current documented APIs and its error
handling is tested, but **the first thing to do on a machine with normal network
access is**:

```bash
python analyse.py "https://www.youtube.com/watch?v=<a real public video>" --diagnostic
```

That single command exercises everything marked "No" above. Until it has been
run, treat sections 1 and 2 as designed-and-reviewed rather than measured.

---

## 1. Video retrieval

**Approach: yt-dlp as a Python library, behind a one-method interface.**

```python
video_source = YoutubeVideoSource(url, config)
asset = video_source.acquire_for_analysis(dest_dir)   # -> a local file
```

`src/youtube/video_source.py` is the only file in the codebase that imports
`yt_dlp` or knows what a player client is. Everything downstream receives a
`VideoAsset` — a path plus metadata. The library API is used rather than the CLI
because it raises typed exceptions (`ExtractorError` carries `expected` and
`video_id`) instead of requiring stderr to be parsed.

**Configuration chosen** (`config.yaml`, `video:`):

| Setting | Value | Why |
|---|---|---|
| format | `bv*[height<=720]+ba/b[height<=720]` then 480, then 360 | Capping height is not only about disk. When a PO token is missing, YouTube tends to strip URLs from the *high*-quality entries first, so a capped request is **more** likely to succeed. yt-dlp's own docs also warn against `worst`, which picks worst-in-all-respects. |
| `player_client` | `[tv, mweb]` | Per the yt-dlp PO Token guide, `tv` currently requires **no** PO token, and both clients still serve classic HTTPS formats rather than SABR-only ones. |
| `formats` | `missing_pot` | Keeps PO-token-gated formats in the list instead of erroring outright, so a low-res format that still has a URL can be selected. |
| rate limiting | 4 MB/s, 1 s between extraction requests | The 429 counter is per IP and is driven mainly by *metadata* requests, not the media download. |
| cookies | **none** | Not needed for public video, and they carry real cost: yt-dlp forwards them as a raw `Cookie` header with scoping lost, and a mismatch between the cookie's IP and the request IP raises suspicion rather than lowering it. |

**Download once, seek locally.** Streaming or `--download-sections` was
considered and rejected: the frame-selection stage needs unconstrained random
access at timestamps that are not known until detection has run, so a
sections-based approach would mean repeated network round trips, each re-paying
extraction cost and anti-bot exposure. `--download-sections` also does not work
against SABR formats. One capped-resolution copy up front is simpler and
strictly more robust.

**Higher-quality stills later** are possible (a second `--download-sections`
call at chosen timestamps against a better format) but were *not* adopted: that
path is more PO-token-exposed than the low-res one, and issues one network
request per detected event. Downloading a single 720p copy gives frames that are
already good enough to read slide text and code, at one request per video.

### Resolution strategy

Analysis and output resolution are decoupled, which is what makes this cheap:

```
source (<=720p)  ──►  480x270 CFR proxy  ──►  all detection
       │
       └─────────────────────────────────►  settle window decoded at full
                                            resolution; the frame that is
                                            scored is the frame that is saved
```

Detection runs on a 480-wide proxy because change detection does not need
resolution to establish *that* something changed. The saved images come from a
full-resolution decode of a short window around each event, so there is no
second seek that could land on a different frame than the one that was scored.

Measured on the corpus, the proxy decodes at roughly **1,700 frames/second**
(1,830 frames in 1.1 s), so decoding is not the bottleneck; the per-frame metrics
are.

---

## 2. Transcript retrieval

**Approach: `youtube-transcript-api` first, yt-dlp `json3` subtitles as an
independent fallback.**

The current API is instance-based (the old static `get_transcript()` is gone):

```python
api = YouTubeTranscriptApi()
listing = api.list(video_id)
transcript = listing.find_manually_created_transcript(["en", "en-US", "en-GB"])
fetched = transcript.fetch()          # FetchedTranscript
for s in fetched.snippets:            # .text, .start, .duration
    ...
```

Selection order: manual English → generated English → any language, manual
preferred, translated to English when the track allows it. Which path answered
is recorded in `transcript.json` as `caption_type` and `retrieved_via`, because
"we got captions" and "we got *machine* captions in the wrong language and
translated them" are different facts.

**Two paths, because the failure modes are uncorrelated.** The realistic
failures are IP/bot blocking and an undocumented-API change; `youtube-transcript-api`
and yt-dlp make completely different requests, so one failing does not predict
the other failing. yt-dlp additionally has a much larger maintainer base
shipping anti-bot fixes faster.

**A caveat worth carrying into the product:** `FetchedTranscriptSnippet.duration`
is *on-screen display time*, not speech duration, and snippets can overlap. Do
not treat `start + duration` as a reliable end-of-speech boundary.

**No captions is a normal outcome, not an error.** It is recorded in
`transcript.json` with a reason, and the visual pipeline runs regardless. No
local ASR was built: YouTube already generates captions for the overwhelming
majority of public videos, so Whisper would mostly duplicate work already done,
at real cost, for a small minority of videos. Revisit only if the real-world
"no transcript" rate turns out to be high.

**Note:** `youtube_transcript_api` now ships a `PoTokenRequired` exception, so
the PO-token surface has reached captions too, not just media.

---

## 3. Visual detection — what was tested

### 3.1 PySceneDetect alone is not enough, and this is measurable

Ten PySceneDetect configurations were run against the corpus. Score is
*ground-truth transitions hit* / *total*, with false positives alongside:

| Configuration | A talking head | B slides | C tutorial | D progressive | E fast cuts |
|---|---|---|---|---|---|
| `AdaptiveDetector` defaults | **10/10** (0 fp) | 7/13 | 1/14 | 0/16 | **63/63** (0 fp) |
| `AdaptiveDetector` `luma_only` | 10/10 | 1/13 | 1/14 | 0/16 | 63/63 |
| `AdaptiveDetector` lum+edges | 10/10 | 7/13 | 5/14 | 1/16 | 62/63 |
| `AdaptiveDetector` lum+edges, `min_content_val=5` | 10/10 | 9/13 | 11/14 | 5/16 | 63/63 |
| `AdaptiveDetector` all+edges, `min_content_val=8` | 10/10 | 13/13 | 5/14 | 1/16 | 63/63 (**56 fp**) |
| `ContentDetector` default (t=27) | 8/10 | 1/13 | 1/14 | 0/16 | 63/63 |
| `ContentDetector` lum+edges (t=8) | 10/10 | 10/13 | 8/14 | 2/16 | 63/63 |
| `HashDetector` default (t=0.395) | 10/10 | 3/13 | 1/14 | 3/16 | 63/63 |
| `HashDetector` t=0.15 | 10/10 | 7/13 | 10/14 | 8/16 | 63/63 |
| `HistogramDetector` default | 10/10 | 4/13 | 4/14 | 1/16 | 63/63 |

Read that table twice. **Every configuration is perfect on hard cuts** — 10/10
and 63/63, with no false positives — and **every configuration fails badly on
slides, software tutorials and progressive diagrams.** The one config that
reaches 13/13 on slides does so with 56 false positives, which is not a usable
operating point.

That is not a tuning failure. Every detector PySceneDetect ships reduces the
frame to a single whole-frame statistic, and a small localised change is
invisible to such a statistic by construction:

> A 200×100 dialog on a 1280×720 screen is 2.2% of the frame. Even at a
> high-contrast delta of ~100/255, the frame-wide mean absolute difference moves
> by about **2.2 units** — against `ContentDetector`'s default threshold of
> **27**. Lowering the threshold to catch it lands squarely in the range where
> compression noise lives.

This is measured, not argued: `tests/test_spike.py::test_localised_change_is_detected_where_whole_frame_metrics_fail`
asserts both halves — that the whole-frame delta stays under 8, and that the
change is still detected.

**Two incidental findings worth keeping:**

- **`delta_hue` is the dominant noise source on this content.** With default
  weights, hue is numerically unstable near zero saturation — and slides and IDE
  themes are almost entirely desaturated. Measured on the slide deck: `delta_hue`
  median 1.4, p99 **35.6**, while a real slide change moved `delta_lum` by only
  6.1. Weighting hue and saturation to zero roughly doubles the hit rate.
- **The edge channel ships weighted `0.0`** — `ContentDetector.Components(delta_hue=1.0,
  delta_sat=1.0, delta_lum=1.0, delta_edges=0.0)` — so out of the box the
  detector never uses the signal that discriminates text and diagrams best. At a
  real slide change `delta_edges` was **28.8** against `delta_lum` 6.1.

Chosen configuration: `AdaptiveDetector`, weights `(0, 0, 1, 1)`,
`min_content_val=5.0`, `min_scene_len=0.8s`. It is used **only for Category A**;
the rest is handled below.

### 3.2 The within-scene detector

Four signals, none of which touch the transcript:

**Localised change.** Aggregate spatially *before* thresholding, not after. Noise
is small-magnitude and spread across the whole frame; a real edit is
large-magnitude and concentrated. So: grayscale, 5×5 blur, absolute difference,
threshold at a per-pixel tolerance of 18, **morphological opening** to erode
cursor-sized specks, then a 16×9 tile grid and a connected-component test on the
mask. A change counts when a component covers ≥0.25% of the frame with an extent
(area ÷ bounding box) ≥0.2 — solid, not scattered.

That yields a three-way classification which does most of the work:

| Pattern | Meaning | Action |
|---|---|---|
| few tiles hot, high magnitude | a localised content change | **keep** |
| most tiles hot | whole frame replaced — a cut | **keep** |
| most tiles warm, none hot | exposure / white-balance drift | **suppress** |

**Accumulated drift.** Change measured against the **last emitted frame**, not
the previous sample. This is the only way to catch slow accretion: a whiteboard
filling one stroke at a time produces per-sample deltas below any sane threshold,
while the cumulative difference from the last thing captured grows steadily.

**Pre-erasure capture.** A ≥35% relative drop in ink coverage means content is
about to be lost forever, so the frame *before* the drop is captured. Without
this, a whiteboard that is written, discussed and wiped leaves no record of what
was on it.

**Safety sampling.** One frame if nothing has fired for 45 s — a coverage floor
against badly tuned thresholds, and the thing that makes a red run in the
coverage filmstrip mean something.

**Persistence *and* settling — two different questions.** A candidate must
answer yes to both:

| question | test | rejects |
|---|---|---|
| has the change stuck? | `before → now` must still differ | a blinking caret, a mouse pointer passing through |
| has it settled? | `moment of change → now` must **not** differ | a speaker's head and mouth, which never stop moving |

Persistence alone is not enough, and this was measured the hard way. A talking
head passes the persistence test on nearly every sample — the head *is* still
displaced 0.4 s later — so with persistence alone the talking-head video
produced **104 candidates for 6 information states**, which is precisely the
"endless almost identical pictures of the speaker" failure the brief warns
about. Adding the settling test took it to 48. A slide change, a new diagram
element or an opened dialog reaches a new state and holds it; continuous motion
never does.

**Drift needs a hold, not just a settle.** Reversible motion and genuine
accretion both drift away from the last kept frame — but only accretion pauses.
Requiring the picture to have been continuously still for 1.5 s before a drift
candidate can fire took the talking head from 48 candidates to **15**, with no
loss of recall anywhere: a speaker never holds still that long, while a
whiteboard pauses between strokes and a slide is static indefinitely.

### 3.3 Frame selection

The frame at the detected change is usually the worst available. Each event opens
a window from +0.25 s to +2.5 s, skips any fade, finds the first run of ≥0.4 s of
mutually stable frames, and takes the sharpest frame in that run (variance of
Laplacian, compared only within the window — the metric is scene-dependent and
meaningless across scenes).

Measured effect: hard cuts settle at **+0.4 s**, 0.8 s crossfades at **+0.8 to
+1.0 s** — the fade is skipped rather than sampled.

> **A bug worth recording, because the diagnostic view is what caught it.**
> Fade detection first tested mean luminance against absolute bounds. White slides
> sit at mean luma **239.1** against a `fade_luma_high` of 239, so *every frame of
> every slide* was classified as a fade-to-white, and frame selection silently
> fell back to its no-stable-run path. A fade is a **collapse in contrast**, not
> an extreme mean. Testing contrast relative to the settled part of the window
> handles fades to black, fades to white and cross-dissolves alike, and does not
> misfire on white slides or dark editor themes.

### 3.4 Deduplication

A candidate is a duplicate when the difference between it and an already-kept
frame **would not itself have counted as a change**. Deduplication reuses the
detector's own comparison and thresholds rather than carrying a second set.

That is not just tidiness. The original design used separate dedup thresholds
(hash distance ≤ 5/64 *and* changed area ≤ 1.2%) and the two definitions
drifted apart: a genuine diagram step measuring 0.0098 changed area was silently
dropped as a duplicate because it fell under the 0.012 dedup threshold, while
the detector had correctly called it a change. One definition of "new visual
information" cannot disagree with itself.

The asymmetry the brief demands still holds, and is asserted in
`tests/test_spike.py::test_dedup_keeps_progressive_diagram_steps`: a repeated
shot of the same slide collapses, while "diagram with two boxes" and "diagram
with six boxes" stay separate.

---

### 3.5 Result of the comparison

Same corpus, same ground truth, same matching code; only the configuration
varies. Full detail in `docs/TEST_REPORT.md`.

| approach | missed important states | recall | candidates |
|---|---|---|---|
| scene cuts + dedup (roughly what a conventional tool does) | **22 / 61** | 0.699 | 98 |
| + stability selection | **16 / 61** | 0.790 | 96 |
| + within-scene detection, fixed-offset frame | **1 / 61** | 0.985 | 137 |
| **everything (approach B)** | **0 / 61** | 0.994 | **129** |

Within-scene detection is what buys the recall (22 → 1). Stability selection
removes the last miss *and* reduces the candidate count, because a frame chosen
after the picture settles lands inside the state it belongs to rather than in
the transition, so it both scores as a hit and deduplicates cleanly.

---

## 4. Thresholds selected

All in `config.yaml`, all overridable from the command line
(`--set within_scene.tile_hot_delta=30`). Nothing in `src/` hard-codes a
detection constant.

| Parameter | Value | Note |
|---|---|---|
| `proxy.width` / `proxy.fps` | 480 / 10 | one shared CFR proxy; both detectors see identical pixels |
| `within_scene.compare_stride` | 2 | comparisons at 5 Hz |
| `pixel_delta_tolerance` | 18 | below this a pixel change is noise |
| `blur_kernel` / `morph_open_kernel` | 5 / 3 | blur kills compression noise; opening kills cursor specks |
| `tile_grid` | 16×9 | 144 tiles of 30×30 px on the proxy |
| `tile_hot_delta` | 22 | per-tile mean delta that makes a tile "hot" |
| `global_drift_tile_fraction` | 0.40 | above this, it is a cut, not a local change |
| `min_component_area_fraction` | 0.0025 | ~0.25% of frame |
| `min_component_extent` | 0.20 | rejects scattered speckle |
| `persistence_samples` | 2 | 0.4 s |
| `min_evidence_area` | 0.0008 | hash/edge signals need pixel corroboration |
| `component_merge_kernel` | 9×3 | merges glyphs into text blocks |
| `drift.changed_area_fraction` | 0.020 | vs the last emitted frame |
| `drift.hold_s` | 1.5 | the picture must hold still this long first |
| `erasure.ink_drop_fraction` | 0.35 | relative drop |
| `safety_sampling.max_gap_s` | 45 | coverage floor |
| `frame_selection.settle_min_s` / `max` | 0.25 / 2.5 | never the transition frame itself |
| `dedup` | reuses `within_scene` | one definition of "changed", not two |

## 5. Processing performance

Single core, no GPU, no AI. Mean over the five-video corpus (902 s of 720p
video, 22,507 source frames):

| stage | mean | note |
|---|---|---|
| proxy build | 5.5 s | one ffmpeg pass, 480×270 @10 fps |
| scene detection | 2.5 s | PySceneDetect over the proxy |
| within-scene detection | 5.9 s | 5 Hz comparisons, ~900 samples |
| frame selection + dedup | 15.5 s | one short full-resolution decode per event |
| **total** | **29.4 s** | **≈ 6× realtime** |

Proxy decode itself runs at ~1,700 frames/s, so decoding is not the bottleneck;
frame selection is, and it scales with the **number of events** rather than with
duration. That is why the fast-cut video is the outlier at 2.5× realtime against
7× for everything else. Peak disk per run is 2–3 MB, of which the candidate
images are 0.7–1.8 MB and the rest is discardable.

Extrapolating to a 30-minute lecture: on the order of 4–5 minutes of processing
and roughly 100–200 candidate frames — but that is an extrapolation from 3-minute
videos, not a measurement.

---

## 6. Timestamp accuracy

Every saved frame carries the **real** presentation timestamp of the frame that
was saved, not the timestamp that was requested. The settle window is decoded
with `-copyts` and the `showinfo` filter, and the per-frame `pts_time` values are
parsed out of ffmpeg's own output.

Measured seek accuracy on the corpus (25 fps source, one frame = 0.04 s):

| requested | landed on | error |
|---|---|---|
| 12.00 | 12.00 | 0.00 |
| 42.00 | 42.00 | 0.00 |
| 100.50 | 100.52 | 0.02 |
| 170.25 | 170.28 | 0.03 |

Sub-frame in every case: ffmpeg snaps to the nearest real frame at or after the
request, and that frame's true time is what gets recorded.

> One ffmpeg detail that cost real debugging time: with `-copyts`, `-t` **must**
> be an input option (before `-i`). As an output option it is measured against
> the already-advanced original timestamps and silently yields **zero frames**.

---

## 7. Known failure cases and error handling

Every failure maps to one typed error carrying a remedy, and no `yt_dlp` or
`youtube_transcript_api` exception escapes the adapter boundary.

| Condition | Error | Remedy given to the operator |
|---|---|---|
| Not a YouTube URL, playlist/channel URL | `InvalidYouTubeUrl` | pass a watch/youtu.be/shorts/embed URL or a bare ID |
| Removed, private, members-only, region-blocked, not yet live | `VideoUnavailable` | permanent; nothing to retry |
| Bot check, 429, PO-token gate, SABR-only formats | `YouTubeAccessChallenge` | **do not retry** — backoff makes blocks worse; update yt-dlp, try `player_client: [tv, mweb]`, then a PO token provider |
| Network, proxy, DNS, TLS failure | `VideoRetrievalFailed` | transient; retry with backoff |
| No usable format | `UnsupportedFormat` | relax the height cap; check `yt-dlp -F` |
| Captions absent or disabled | `TranscriptUnavailable` | **not fatal** — the visual pipeline runs anyway |
| Caption IP block / PO-token gate | `TranscriptAccessChallenge` | retry from a residential IP or configure a proxy |
| Truncated or unreadable file | `VideoDecodeFailed` | check with `ffprobe`; usually a partial download |
| Ctrl-C | `ProcessingInterrupted` | partial output is kept; re-run |
| ffmpeg/ffprobe missing | `DependencyMissing` | install it |

**A distinction that matters more than it looks:** a broken proxy also reports
"403 Forbidden". Classifying that as a YouTube access challenge would tell the
operator to stop retrying and go set up a PO token provider, when in fact their
network is down and retrying is exactly right. Network patterns are therefore
matched **first**, and this is asserted in the tests. The sandbox's blocked
egress exercised this path for real.

---

## 8. YouTube access risks

Ranked by how likely they are to break this in production.

1. **yt-dlp breakage is routine, not exceptional.** YouTube blocks specific
   player clients on a timescale of days; `android_vr` was a default client until
   it started returning 403 around 2026-08-17 and was removed from the defaults
   in the 2026.08.19 release. The mitigation is operational: track the **nightly**
   channel (the project's own recommendation for regular users), and treat
   "yt-dlp is out of date" as the first hypothesis for any new failure.
2. **PO tokens are spreading.** Most clients now need one for media (GVS), and
   `youtube_transcript_api` has grown a `PoTokenRequired` exception, so captions
   are affected too. The mitigation used here — `player_client: [tv, mweb]` plus
   `formats=missing_pot` — is a current-best-guess, not a contract. If it stops
   working, the documented next step is a PO token provider plugin
   (`bgutil-ytdlp-pot-provider`), which needs a separate Node/Deno service.
3. **SABR.** Some clients are served only via YouTube's server-driven streaming
   protocol, which yt-dlp historically could not fetch at all. A native SABR
   downloader was still an **open pull request** at the time of research.
   Avoiding SABR-only clients is the workaround, which is the other reason for
   the `tv, mweb` choice.
4. **Datacentre IPs are blocked far more aggressively than residential ones.**
   Both libraries warn about this. Anything deployed to a cloud provider should
   assume it will need residential proxies, and that is a recurring cost the
   product plan has to carry.
5. **Rate limiting is per IP and driven by metadata requests**, not by bytes
   downloaded — so batch processing many videos is riskier than processing one
   long one.

**The architectural response is containment, not prediction.** All of the above
lives in `src/youtube/`. The visual pipeline takes a local file and does not care
where it came from, which is why `--local` runs the entire analysis with no
network at all. If YouTube access has to be replaced wholesale — a different
extractor, a licensed API, user-supplied files — one directory changes.

---

## 9. Implementation discoveries worth carrying forward

1. **Spatial aggregation before thresholding is the whole trick.** Every
   whole-frame metric — mean delta, histogram correlation, perceptual hash —
   dilutes a localised change into the 98% of the frame that did not change.
   Tiles plus connected components with an extent test cost about the same and
   see it.
2. **Measure drift against the last *kept* frame, not the previous sample.**
   Without it, gradual accretion is invisible: every individual delta is below
   threshold while the cumulative change is large. This single rule is what makes
   whiteboards and progressive diagrams work.
3. **Capture before erasure.** A symmetric difference metric cannot tell content
   being added from content being wiped; ink coverage can, and the frame before a
   wipe is often the only record of what was there.
4. **`and`, not `or`, in deduplication.** Requiring *both* a low hash distance
   and a low changed area is what preserves progressive diagram steps.
5. **Fades are contrast collapses, not luminance extremes.** Testing mean luma
   directly misfires on exactly the content this product targets.
6. **Decode the settle window at output resolution and save the frame you
   scored.** It removes an entire class of bug in which the saved image is not
   the frame that was evaluated.
7. **Check the library's real defaults.** Published summaries of PySceneDetect's
   defaults disagreed with 0.7.1's actual signatures (`HashDetector` threshold is
   0.395, not 0.35; `HistogramDetector` 0.05, not 0.20). Introspecting the
   installed package took a minute and prevented mis-tuned baselines.
8. **Perceptual hashing is meaningless on a near-uniform frame.** Every
   low-frequency DCT coefficient sits at ~0, so noise decides each bit. Measured
   on a *static* blank whiteboard, consecutive pHash distances averaged **0.165**
   and crossed the 0.125 threshold on **12 of 14 frame pairs**; on static
   content-bearing frames the same measurement gives **0.009**. Untreated, this
   produced seven candidates of an empty whiteboard. Hash and edge signals now
   only count when the pixels corroborate them.
9. **A line of text is not one blob.** A single handwritten line fragments into
   **28 connected components** — one per glyph — so a largest-component test sees
   a letter and rejects it, and no single tile gets "hot" either because the ink
   is spread thinly. A short horizontal dilation applied *after* the speckle-
   removing opening merges glyphs into text blocks (28 components → 4) without
   resurrecting noise. Any change metric built for solid UI elements will
   under-report text unless it does something equivalent.
10. **A transition to a sparser slide reads as an erasure.** Ink coverage drops
    just as it does when a whiteboard is wiped, so the pre-erasure branch fired
    and — because the merge step had collapsed the two events into one — the
    pipeline captured the *outgoing* slide and lost the incoming one entirely.
    Pre-erasure events point backwards in time and every other event points
    forwards, so they must never be merged with each other.
11. **The frame-selection direction has to follow the event's intent.** A
    pre-erasure capture pushed through a forward-looking settle search reliably
    lands on the wiped board — the exact content the event exists to avoid
    losing. Events that mean "the state before this" need a backward search.
