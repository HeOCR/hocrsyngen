# Handwriting variation experiment

These helpers work on in-memory stroke coordinates, style measurements and ink boxes. Install the existing metrics extra for NumPy. This experiment does not change the CLI or packaged generator.

- `corners.py` traces undirected edges into strokes, stopping at branches. It interpolates at fixed arc length so dense sampling alone cannot create extra corners. Closed strokes wrap around the seam. Normalize body height to 44 before scoring. The score is the fraction of eligible points with a turn of at least 45 degrees over arms of length five.
- `spacing.py` accepts right-to-left boxes in reading order. Each record contains the character, its index excluding spaces, a word-start flag and the four ink bounds. Gaps across missing indices are skipped. Pen diameter, gaps and baseline deviation use the median body height as their unit. A line with insufficient body letters returns `None`.
- `style.py` keeps a letter profile together and a line profile together. Pass their respective dispersions in the scale dictionary, one selected trait and a direction of +1 or −1. Apply the same family transform to each donor group. The repeat function combines the observed log-width, log-height and lean offsets with local motion, keeping the stroke connectivity.
- `repeat.py` compares a repeat to its own prototype and competing prototypes in the same hand. Supply symmetric mean distances between centered midlines at body height 30, capped at eight. The margin is more permissive inside a word. This is a geometric heuristic. It does not recognize text or guarantee readability.

Use `python -m pytest tests/test_handwriting_variation.py` for the invented examples. No writer data, font assets, fitted profiles or generated samples are needed.
