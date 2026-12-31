# Content Studio rendering standards

Applies to every episode, in English and Indonesian, starting with EP002. Adopted 2026-12-31 after the EP001 review. These are permanent rules: the pipeline enforces them and the QA gate measures them on the rendered file.

Target: a cinematic documentary, not a slideshow or a narrated presentation.

## 1. Motion and continuity (EDITORIAL_RULES 21, 22)

- No frozen frames. Any static hold longer than 1.0 s fails QA. The closing fade is not a hold.
- Still images get a slow camera move: push-in, pull-out, pan left-to-right, pan right-to-left, or a gentle upward drift. Zoom is capped at 1.10x and the move rotates between beats, so neighbouring beats never repeat one motion.
- An animation that ends before its narration beat is not held. It plays at up to 1.25x slowdown, then a slow camera move continues on its last frame.
- Free FFmpeg motion comes first. Paid Higgsfield animation is used only where a moving shot is needed that FFmpeg cannot make. Reuse of an existing image still requires a relevance score of at least 80% (EDITORIAL_RULES 14).
- Transitions are 0.4 s crossfades between beats. A crossfade starts exactly on the narration boundary, so the picture changes on the word, not before or after it. No dip to black between beats.
- No excessive zoom, shake, or repeated motion.

## 2. Text and layout (EDITORIAL_RULES 23, 24)

- One burned-in subtitle layer, at most two lines, 24 characters per line at most, font size 60, inside the Shorts safe area (bottom margin 520 px). Each subtitle is shown between 0.8 s and 7 s.
- YouTube's own CC is viewer-controlled. The SRT file is kept for accessibility and is checked for timing. QA does not assume CC is off.
- One text element at a time. A reconstruction label (where required by EDITORIAL_RULES 11) may sit above one short key fact in the same two-line block. Nothing else is stacked on screen.
- Key facts are short. Example: a label of "SAQQARA BIRD — 2,000 YEARS AGO" above the object. The narration explains the detail. Full scientific references go in the video description, and important factual qualifications stay in the narration.
- No information cards with several lines of body text. Title cards show a title only.
- Nothing inside the YouTube interface zones: the bottom 380 px (title, buttons), the right 120 px (action column), and the top 160 px (Shorts header). The single text element sits at y 200 under the top UI.
- The call to action (EDITORIAL_RULES 8) is shown about 3 s after the closing question, in the centre band, and is removed before the end.

## 3. Quality gate (EDITORIAL_RULES 25)

Measured on the rendered file by `visual_qa.py`. A failure blocks Gate 2 until fixed.

| Check | Measure | Pass |
|---|---|---|
| Frozen frames | freezedetect holds | no hold over 1.0 s (closing fade excluded) |
| Transitions | per-frame luma dips to near-black between beats | none longer than 0.15 s (opening and closing fades excluded) |
| Brightness and subject visibility | median luma; share of blown-out and dark frames | median 35 to 215, blown-out under 5%, dark under 35% |
| Subtitles | lines per event, line length, event duration, overlaps | at most 2 lines, timing 0.8 to 7 s, no overlap |
| Text overlap and safe areas | overlay boxes in time and space | no overlap; nothing in YouTube UI zones or off the frame |
| Scene and narration sync | beat start times against narration paragraph starts | within half a frame |
| Animation continuity | the freeze and dip checks above | pass |
| Mobile playback | contact sheets with a simulated Shorts UI, captions shown and hidden | inspected by eye before Gate 2 |

Contact sheets are written to `D:/ContentStudio/<EP>/final/qa/` for the visual inspection that precedes the Telegram approval: one sheet of the plain frames and one with the simulated YouTube UI.

Technical QA is unchanged: 1080x1920, H.264/AAC, 180 s or less, -14 LUFS (plus or minus 2), true peak at or below -0.5 dBFS, opening intelligibility (rule 13).

## 4. Regression tests

`tests/test_content_render_standards.py` covers the subtitle rules, the crossfade arithmetic, the camera moves, the overlay block, each QA measure, and two real FFmpeg renders: a short animation followed by a camera move must not freeze, and the detector must still flag the old frozen clone.

## 5. Applying the standards

- The pipeline applies these standards automatically. There is no per-episode switch.
- Any change to these standards is a Change Request in `docs/requirements/content-studio.md`, and the EDITORIAL_RULES and this file are updated together.
- Published episodes are never re-rendered or re-uploaded to apply new standards. A revision is a new owner-approved version, handled by the revision path.
