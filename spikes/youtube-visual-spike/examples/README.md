# Example output

One complete run, committed so the deliverable can be reviewed without
installing anything or rendering the corpus.

**Open `B_slide_deck/contact_sheet.html` in a browser.**

It is the slide-deck test video (183 s, 14 information states) under approach B:
15 candidate frames from 4,575 source frames, redundancy 1.00, no important
visual state missed. The page shows the candidates in order with the reasons and
detector scores behind each, a coverage filmstrip that marks any moment whose
content is not represented in the candidate set, the raw detector signal over
time, and the rejected candidates with the reason each lost.

Regenerate it, and the other four videos, with:

```bash
python tools/make_test_corpus.py --out corpus
python tools/run_corpus.py --approach B --out runs/B
```
