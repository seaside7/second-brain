Written for: the owner, reviewing the EP003 production plan before Gate 1 approval.

# EP003 shot-level plan and budget (Gate 1 sent, nothing generated)

Status (2027-01-01): four Gate 1 cards sent to Telegram (jobs #9 to #12). Nothing has been generated, no paid call has been made, and nothing is uploaded or published. Each card is approved or declined separately. Run long-form first, because a Short can reuse a long-form visual only after that visual exists.

Scripts: the four Docs are READY FOR PRODUCTION and match `episodes/EP003/production-approval.json` (narration hashes recorded there).

## 1. Units (8 videos = 4 units x EN and ID)

| Unit (code) | Format | Paragraphs (EN = ID) | Shots | Stills | Animations | Planned reuse from long-form |
|---|---|---|---|---|---|---|
| EP003-LF | 16:9, about 9 to 10 min | 82 | 26 | 22 | 4 | none (source of reuse) |
| EP003-S01 | 9:16 Short | 17 | 7 | 6 | 1 | 3 shots (sh3, sh5, sh6) |
| EP003-S02 | 9:16 Short | 17 | 7 | 6 | 1 | 2 shots (sh3, sh5) |
| EP003-S03 | 9:16 Short | 16 | 7 | 6 | 1 | 2 shots (sh2, sh6) |

Every shot maps to exact paragraph numbers in the Doc. Coverage is complete and in order (`check_plan` passes for all four units). The semantic check requires each shot's subject and action to share content words with the narration it covers. Each shot carries an on-screen label where it shows a reconstruction, schematic, hypothetical scene or artist's illustration, so no depiction of the artifact reads as a photograph.

Files: `episodes/EP003-LF/plan.json`, `episodes/EP003-S01/plan.json`, `episodes/EP003-S02/plan.json`, `episodes/EP003-S03/plan.json`.

## 2. Budget (recorded account prices, Google TTS)

Rates: Higgsfield image Rp165 and 5 s animation Rp3,300 (recorded account charges, discount already included, not discounted again). Narration: Google Chirp 3 HD at $30 per million characters, counted gross (the free monthly tier is not assumed). USD/IDR 16,500.

| Unit | Worst case (Rp) | Unit cap (Rp) |
|---|---|---|
| EP003-LF | 24,821 | 24,830 |
| EP003-S01 | 6,455 | 6,460 |
| EP003-S02 | 6,324 | 6,330 |
| EP003-S03 | 6,291 | 6,300 |
| **Series worst case** | **43,891** | |
| Retake reserve (not spendable without separate approval) | 3,630 | |
| **Series worst case plus reserve** | **47,521** | **cap 80,000 (within)** |

The worst case assumes every planned reuse fails and every image is generated new. Planned reuse therefore lowers the expected cost but does not raise the cap. Each unit's job cap equals its own worst case, so no unit can exceed its share.

QA costs: the render, subtitle, visual and narrative checks are local and cost nothing. The only paid check is the reuse relevance judge (one text call per planned reuse, 7 in total). It is priced conservatively at about $0.01 per call, which is Rp165 each. The line is included in the worst case and is not called before approval.

Thumbnails: one image (concept A, the recommended one, for the long-form). Shorts have no custom thumbnail. Concepts B and C are not generated unless you ask, because the Doc requires owner selection before paid generation.

## 3. Shared visuals and double counting

- One visual per shot, shared by EN and ID. Visuals are generated once per shot. Narration is generated once per paragraph and language.
- Shorts reuse long-form visuals only when the offline framing check passes (a 9:16 window cut from a 16:9 source, with the subject inside it). The subject box is declared in the plan and should be confirmed by eye at Gate 2.
- A reuse also needs a relevance score of at least 80 from the judge. If framing fails, the judge does not run. If relevance is below 80, the shot is generated new, and that new image is already inside the worst case. Reuse is never forced.
- Assets are stored under the series (`EP003`) catalog, with provenance, so later units read the same record.
- Cached paid calls are keyed by provider, model and request body. A retry or resume does not pay twice.

Expected planned-reuse case: 33 stills instead of 40, and 7 judge calls. At the conservative judge price the judge cost cancels the saving in the worst-case numbers. The real judge is a short text call, so its actual cost should be far lower than the estimate.

## 4. Decisions and limits (read before approving)

1. Library reuse is off for EP003. The earlier keyword search found no Antikythera matches, and the library judge would be an unbudgeted paid call.
2. Higgsfield rates come from the recorded account charges in config, not from a live quote, so Gate 1 makes no network call.
3. Framing uses the subject box declared in the plan, not a measured box. Confirm at Gate 2 that the cropped Short still shows the mechanism.
4. The semantic check is lexical: it requires shared content words between the narration and the shot description. It catches placeholder and unrelated shots but not subtle mismatches. Meaning is checked by the owner at Gate 2. No paid vision check is included.
5. The engine changes are in `episode_engine.py`, `production.py`, `render.py`, `visual_qa.py`, `episode_shots.py` and `asset_catalog.py`. Tests: 192 passed across the content-studio suite.

## 5. Order and next steps

1. Approve EP003-LF in Telegram. Approval only moves the job to GENERATING_ASSETS. Generation starts when the unit is run: `python .agent/skills/content-studio/scripts/studio.py episode run EP003-LF`. That generates, renders both languages and sends Gate 2 previews. Shorts cannot reuse long-form visuals until these exist.
2. Approve and run EP003-S01, S02 and S03 in any order after that, each generating within its own cap.
3. Nothing is uploaded or published. Any upload needs a separate explicit approval.

## 2027-01-01 pricing correction (supersedes the rates above)

- Higgsfield rates now observed on the live dashboard with no 50% discount: Muse Image 2.0 $0.02 per image (Rp330); Muse Video 2.0 $0.40 per 5 s animation (Rp6,600). The Rp165 and Rp3,300 figures above are historical (EP001/EP002) and are not used for EP003.
- Google Chirp 3 HD: Rp0 inside the first 1,000,000 characters per calendar month. The estimate counts characters already recorded this month.
- Paid animations: 8 in total, including the two already generated (EP003-LF lf01, lf10). Planned: lf22, lf25, lf26, and one in each Short (S01, S02, S03 sh1). The plan had 7 before lf25 was added.
- Worst case (engine, nothing sent beyond Gate 1 cards): EP003-LF Rp40,260; S01 Rp9,075; S02 Rp8,910; S03 Rp8,910. Total Rp67,155, plus retake reserve Rp7,260 = Rp74,415 of the Rp80,000 hard cap.
- Spent before the correction: Rp19,470 (LF, 19 stills and 2 animations), included in the LF figure above.
- Per-unit job caps are set to these totals. Gate 1 cards were re-sent; production resumes only after approval.
