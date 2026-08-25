# Recommendation

## PROCEED WITH RESERVATIONS

The approach works. The specific problem that needs resolving before the MVP is
built is that **the YouTube retrieval half has never been executed**.

---

## What the spike demonstrated

The hard part — discovering visually significant frames without help from the
transcript — works well, and works across genuinely different content:

- **Zero of 61 important visual states missed** across five video types, at 129
  candidate frames from 22,507 source frames (1:263).
- **Redundancy 1.24** — close to one frame per distinct state, with the talking
  head producing 15 candidates rather than the 104 an earlier iteration did.
- **The three hard categories all work**: in-slide bullet builds, localised
  interface changes in a screen recording with almost no cuts, and
  incrementally-built diagrams including content that gets erased.
- **Frames are legible** — code, terminal output and slide text read at 1:1.
- **Timestamps are exact**, taken from ffmpeg's own PTS output rather than from
  the value that was requested.
- **6× realtime** on one core, with no AI in the loop at any point.

It also produced a clear negative result that justifies the whole exercise:
approach A — shot-boundary detection plus deduplication, roughly what a
conventional tool does — misses **22 of 61** important states, including **12 of
16** on the progressive diagram. Building the product on scene detection alone
would have failed on exactly the material it is meant to handle, and the failure
would have been invisible without ground truth to measure against.

## The reservations

**1. YouTube retrieval is unexecuted, and it is the load-bearing dependency.**
This environment blocks YouTube at the network egress policy, so `yt-dlp` has
never downloaded a video here and `youtube-transcript-api` has never fetched a
caption. The code is written against current documented APIs and its failure
classification is unit-tested against real error strings, but *designed and
reviewed* is not *working*. Resolve this first, and before writing any MVP code:

```bash
python analyse.py "https://www.youtube.com/watch?v=<a real public video>" --diagnostic
```

**2. Thresholds are tuned on synthetic footage.** Every threshold was calibrated
against rendered video. That corpus is deliberately adversarial about
compression noise, grain, camera jitter, cursors and carets, and it proves the
mechanics — but real video brings variable frame rates, webcam overlays, camera
pans, browser chrome and pop-ups, and a genuine fuzziness about what counts as
"new information". **Perfect synthetic recall is a necessary gate, not a
sufficient one.** Expect to re-tune. Budget for the human-annotated pass over
~5 real videos described in `docs/EVALUATION.md`; the evaluation harness needs
no changes to consume it.

**3. YouTube access is a standing operational cost, not a one-off task.**
Player clients get blocked on a timescale of days; PO token requirements are
spreading and have now reached captions; SABR support was still an open pull
request. None of this is solvable, only survivable: track yt-dlp nightly, expect
to need a PO token provider, and assume residential proxies will be required if
this is deployed to a cloud provider. The MVP plan needs a line item for it.

**4. Fast-cut content is the weak case.** 1:47 reduction and 2.5× realtime,
against 1:305 and 7× for everything else. It does not fail, but a 30-minute
fast-edited video would produce a large candidate set and take proportionally
longer. Worth measuring on real footage before promising throughput.

**5. Talking-head redundancy is the one quality gap.** 2.14 candidates per state
is the worst in the corpus. Not harmful — a few extra portraits are cheap for
the downstream filter — but it is where further tuning would pay.

## What I would do next, in order

1. Run the one command above against a handful of real public videos. Confirm
   retrieval and captions work end to end, and record what actually breaks.
2. Annotate ~5 real videos per `docs/EVALUATION.md` and re-run the evaluation.
   Re-tune thresholds against real footage; `config.yaml` and `--set` exist so
   this needs no code changes.
3. Only then start the MVP, and design the video-source boundary in it exactly
   as it is here — one directory, swappable, with the failure modes typed.

## Why not simply PROCEED

Because the criterion is *demonstrated*, not *expected to work*. The visual half
is demonstrated well enough to build on. The retrieval half is not demonstrated
at all in this environment, and it is the half most exposed to an adversary who
changes the rules without notice. That is a one-command gap to close — but it
should be closed before the MVP is scoped, not during it.
