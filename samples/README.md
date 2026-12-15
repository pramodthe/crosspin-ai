# Sample drawing sets

**Everything here is made up.** The projects ("12 Example Street, Sampleton" and
"7 Sample Lane, Exampleville"), the practices, the engineers, the sizes and the
errors are invented for the Crosspin AI demo and its tests. No real
project, client or consultant drawing is in this folder.

## Files

| Path | What it is |
|---|---|
| `generate.py` | Draws every PDF and writes the answer keys and expected lists. Run `uv run --project apps/api python samples/generate.py` from the repository root. |
| `set-a/set-a-rev-a-architectural.pdf` | A-101 floor plan (1:100), A-201 elevations (1:100), A-501 window and door schedule (NTS) |
| `set-a/set-a-rev-a-structural.pdf` | S-101 structural plan (1:100), S-501 lintel schedule (NTS) |
| `set-a/set-a-rev-b-architectural.pdf` | A-101 rev B and A-501 rev B: window W3 widened from 1200 to 1800 |
| `set-a/practice-qa-checklist.md` | A made-up practice QA checklist (company document for the demo) |
| `set-a/answer-key.yaml` | The planted errors (format in `spec/design.md` section 15) |
| `set-a/expected/<SHEET>.yaml` | Hand-checked lists for the reader tests: title fields, gridlines, tags, references, schedule rows |
| `set-b/...` | The held-out set: a different house, different tags and positions, other header names and drafting habits, its own answer key and revision B |

`near_mm` in the answer keys is in the sheet's world frame as the reader builds
it: the automatic view's origin is the page's top-left corner, so
`world_mm = page_pt x 25.4 / 72 x scale`. Schedule sheets are NTS and have no
world frame; their errors are matched by element name (spec review L6).

## Planted errors

Set A (contract section 7): D4 has no schedule row (e1); the W5 and D5 rows have
no tag (e2, e9); 5/A-301 points to a sheet not in the set (e3); W2 is scheduled
900 but dimensioned 1500 (e4); D2 is scheduled 820 but dimensioned 870 (e6); W6
on A-201 has no row (e7); A-201 has no revision (e5); S-101's title block has no
scale (e8; its view title still says 1:100, so the sheet keeps a true size); in
revision B, W3 becomes 1800 while lintel L3 on S-501 is still for a 1200 opening
(e10). Company checklist: A-501 has no date (c1); A-101's notes have no
waterproofing note (c2).

Set B (held out): D24 has no row (b1); the W15 row has no tag (b2); 4/A-350 is
unresolved (b3); W13 is scheduled 1500 but dimensioned 1800 (b4); S-510 has no
title (b5); D22 is scheduled 870 but dimensioned 820 (b6); in revision B, W12
becomes 2100 while L12 is for 1500 (b7). Set B is held out from tuning the
reader, but it was drawn by the same team that wrote the reader, so it is not an
independent test.

## Drafting conventions the reader supports

Draft the real AutoCAD sets this way and they are read the same way as these
samples. Anything else still displays on the canvas; the features that depend on
it are switched off for that sheet with a warning.

### Export

- One sheet per PDF page, A1 landscape (841 x 594 mm) is what was tested; other sizes work.
- Export with **layer information** (AutoCAD "DWG To PDF" with "Include layer
  information") so the layers panel can toggle them.
- Text must stay **text**: use TrueType fonts (Arial, Helvetica). SHX fonts and
  exploded text become lines and cannot be read.
- Do not merge or flatten the drawing into an image. A page with no text and no
  vectors is marked "not supported: scanned or image-only".

### Layers

Name layers by discipline: `A-GRID A-WALL A-GLAZ A-DOOR A-ANNO A-DIMS A-TTLB
A-NOTE` and `S-GRID S-BEAM S-COLS S-ANNO S-DIMS S-TTLB`. A layer name containing
`GRID` raises the confidence of gridlines; other names are only listed.

### Title block

- Ruled boxes (lines around each cell), usually bottom right.
- One **label** per cell, as its own text: `DRAWING NO` (or `DWG NO.`, `SHEET NO`),
  `DRAWING TITLE` (or `TITLE`), `REV` (or `REVISION`), `SCALE`, `DATE`, `PROJECT`,
  `DRAWN` (or `DRAWN BY`). `LABEL: value` in one text also works.
- The **value** goes in the same cell, below the label or to its right.
- Sheet numbers look like `A-101` or `S-501`. Revisions are a letter or a short
  code (`A`, `B`, `P2`, `C01`).
- Scale: `1:100` (`1:100 @ A1` is fine). `NTS` or `AS SHOWN` means not to scale.
  If the title block has no scale, a view title such as `FLOOR PLAN 1:100` is
  used when every view title on the sheet agrees.
- A missing sheet number, title, revision or scale marks the sheet "needs
  confirmation" and the user types it.

### Grids

- Gridlines are long straight lines (at least about 55 mm on paper), any
  linetype; dashed lines exported as many short pieces are joined.
- Each has a **bubble**: a circle 6 to 30 mm across (10 mm in the samples) holding
  one short label (`1`, `12`, `A`, `B2`), with the line starting at the bubble's
  edge (a gap of up to about 20 mm is allowed). Bubbles at both ends are fine.
- Use **the same labels** on architectural and structural plans; overlay matches
  intersections by label, e.g. `B/2` (letter grid first).

### Tags

- A tag is **one text object** that is exactly the mark: `W3`, `D4` on
  architectural sheets; `L3`, `B1`, `C2`, `F1` on structural sheets.
- Put it in a small closed shape (rectangle, hexagon or circle) next to the
  element; the shape raises confidence.
- Marks inside notes ("W4 TO HAVE OBSCURE GLASS") are not read as tags.

### Schedules

- A **ruled table**: horizontal and vertical lines around every cell (separate
  lines are fine; this is how CAD exports tables).
- A header row with a mark column: `MARK`, `NO.`, `REF`, `ID`, `TAG`.
- Other headers are mapped to standard names: `WIDTH`/`W` -> `width_mm`,
  `HEIGHT`/`H` -> `height_mm`, `TYPE`, `SIZE`/`SECTION`/`MEMBER` -> `size`,
  `SPAN` -> `span_mm`, `OPENING`/`OPENING WIDTH` -> `opening_width_mm`,
  `LOCATION`/`POSITION`/`OVER` -> `location`. Unknown headers are kept under a
  lower-case name.
- A title such as `WINDOW SCHEDULE`, `DOOR SCHEDULE` or `LINTEL SCHEDULE` just above
  the table (or in its first row) says what the rows are.
- Sizes in millimetres, numbers only (`1200`, `1,200` and `1200 mm` all read as 1200).
- For lintels, the `LOCATION` cell names the window or door it sits over (`W3`).
  This is the link the cross-discipline check follows.
- A table titled `DRAWING LIST` / `SHEET LIST`, or with sheet numbers in the
  mark column and a `TITLE` column, is read as the sheet list.

### Dimensions

- Numeric text in millimetres (`1200`), parallel to its dimension line and
  within about two and a half text heights of it.
- A terminator on **both sides** of the text: oblique ticks (architectural
  style), filled arrowheads or dots. Without them, extension lines crossing the
  dimension line are used.
- Chained dimensions on one continuous line are read piece by piece.
- Dimension every window and door opening on the plans; a tag is tied to the
  smallest dimension that spans it within 3 m, so put the dimension next to the
  opening (spans over 6 m count as overall dimensions).
- The text must match the drawn length within 2 percent at the sheet's scale,
  or the sheet warns that its scale may be wrong.

### References

- Detail and section bubbles: the detail number directly above the sheet
  number (`5` over `A-301`), usually in a circle split by a line.
- Inline text `5/A-301`, or a note saying `REFER TO A-501` / `SEE A-501`.
- Sheet numbers in references need the hyphen (`A-301`).

### Notes

A heading containing `NOTES` (`GENERAL NOTES`) with left-aligned numbered lines
below it is read as one notes block. Other loose text becomes short labels.

### Revisions

A new revision is a page with the **same sheet number** and a **later revision**
in the title block (`A` -> `B`). The same or an earlier revision is held as a
conflict until the user confirms it.

## Known limits on real AutoCAD exports

- Not yet checked on a real AutoCAD export (only on these generated PDFs).
- SHX fonts, exploded text and text-as-geometry give no text: no title block,
  tags or schedules on that sheet.
- Dimensions whose text AutoCAD writes as separate characters, or with
  overridden text such as `1200 (VERIFY)`, are not read as dimensions.
- Extension lines of an outer dimension chain crossing an inner one are ignored
  only when the inner one has its own ticks or arrows.
- Unruled schedules (text in columns with no lines) and schedules inside blocks
  exported as images are not read.
- Grids drawn without bubbles, or with labels in a shape other than a circle,
  are not found; overlay then needs two picked point pairs.
- Views at different scales on one sheet are not found automatically; the user
  marks each view and its scale.
