# Content Studio - Permanent Editorial & Production Rules

_Owner rules (2026-12-31). Apply automatically to every episode, both channels (Ancient Unveiled EN, Tabir Peradaban ID).
The pipeline loads this file; QA checks marked [QA] are enforced in code (`render.qa` / `production*.py`)._

## Thumbnails
1. Dedicated thumbnail per episode, designed for curiosity, click-through rate and mobile readability. Never a random scene reused as the thumbnail.
2. Include the historical figure's name when they are central to the story.
3. Short, provocative but non-misleading text (aim <= 4 words, max 2 lines), strong contrast, cinematic composition, focal subject large on a phone screen.
4. Propose three thumbnail concepts (model, prompt idea, text, layout, cost) to the owner before any paid generation; generate only the approved concept(s).
5. Typography is composited locally (FFmpeg), never generated inside the AI image, so text stays crisp and exactly as approved.
6. EP001 text: EN "SOLOMON'S FLYING MACHINE?" | ID "PESAWAT NABI SULAIMAN?"

## Storytelling
7. Keep curiosity through the whole story, but never present speculation, interpretation or hypothesis as established fact; label speculation as speculation.
8. End with a compelling question, then a call to action that invites comments (about 3 s on screen, attractive typography, subtle animation, inside the Shorts safe area). [QA: CTA present]
9. Approved narration is never rewritten without the owner's explicit text; owner-provided revisions become a new approved script version.

## AI disclosure and labels
10. No repetitive "AI illustration" overlay on ordinary cinematic scenes.
11. Keep on-screen identification where a simulated image could be mistaken for evidence (e.g. "Illustrative reconstruction" for scenes depicting a described event or artifact). Real photos carry their credit/licence; never label a real photo as AI and never present AI imagery as a real artifact.
12. Enable YouTube's altered/synthetic content disclosure (`containsSyntheticMedia: true`) on upload. [QA: manifest flag]

## Audio
13. Narration must be clearly audible from the first second: voice stem normalised, music + SFX on a ducked bus, no SFX over the opening line. [QA: opening_intelligibility >= 15 dB in the first 3 s, first word <= 1 s]

## Cost and reuse
14. Reuse an existing image only when its relevance score is at least 80% (subject, period, location, composition, style) and repetition limits allow; never force reuse. Register every new image in the library.
15. For revisions, regenerate only the affected assets or narration segments; reuse everything else; report incremental revision costs separately.
16. Every paid call is estimated, budget-reserved and approved at the right gate before it runs.

## Publishing
17. Always obtain the owner's final approval before publishing. Publishing stays disabled until explicitly enabled. [QA: Gate 2 approval required]

## YouTube uploads
18. Upload only after the owner approves the final package; uploads are private, not made for kids, synthetic-content
    disclosure on, never scheduled. Verify channel id before every write; never upload to a channel other than the
    episode language's channel (EN -> Ancient Unveiled, ID -> Tabir Peradaban).
19. Set the custom thumbnail only after processing; if YouTube refuses (eligibility), report it, never work around it.
20. Public publishing requires a separate explicit owner approval.

## Storytelling and evidence (owner, 2026-12-31, EP002 revision)
26. Build curiosity progressively: each section should raise the next question, not repeat the last point.
27. Present the relevant evidence and its limits early, or where the story needs accurate context, not as a dismissive aside. Do not undermine the story with repetitive or dismissive phrasing (for example "an ordinary ship cannot account for that").
28. Keep three layers clearly distinct in narration and visuals: historical evidence, religious accounts (attributed to their source), and hypothetical interpretations (labelled as hypotheses). Never present speculation as established fact, and never misrepresent evidence.
29. Encourage viewers to think independently: pose questions, do not hand down verdicts.
30. End with an engaging closing question and a comment call to action (rule 8). The CTA is not narrated.
31. Revisions change only the affected narration paragraphs and their timing. Reuse every other visual, sound and paragraph. Update the Google Doc to match the revised videos in both languages.

## Rendering (docs/content-studio/RENDER_STANDARDS.md)
21. Cinematic motion only: no frozen frames, slow camera moves on every still (push, pull, pan, drift), an animation that ends early continues with a camera move on its last frame. Free FFmpeg motion before paid animation. [QA: frozen_frames, transitions_no_dip]
22. Natural transitions: 0.4 s crossfades between beats, starting on the narration boundary; no dip to black; no excessive zoom, shake or repeated motion. [QA: transitions_no_dip, scene_sync]
23. One burned-in subtitle layer, at most two lines of 24 characters, inside the Shorts safe area. Accurate SRT kept for accessibility. [QA: subtitles]
24. One text element at a time (one brief label or key fact, e.g. "SAQQARA BIRD — 2,000 YEARS AGO"); no dense information cards; the artifact shown clearly; references in the video description; qualifications stay in the narration. Nothing inside YouTube's interface zones. [QA: layout_no_overlap, mobile contact sheets]
25. Visual inspection of the contact sheets (plain and with the simulated YouTube UI) before Gate 2 approval. These rules apply automatically to EP002 onward, in English and Indonesian. [QA: all visual checks]

## Standing QA checklist (every final video)
- 1080x1920, H.264/AAC, <= 180 s, -14 LUFS (+/- 2), true peak <= -0.5 dBFS
- Opening intelligibility (rule 13)
- Closing question present, CTA shown ~3 s inside the safe area (rule 8)
- No blanket AI overlay; reconstruction labels and photo credits where required (rules 10-11)
- Captions match the approved script version; SRT exported
- Thumbnail follows rules 1-6
- Manifest lists sources, licences, costs and `containsSyntheticMedia: true`
- Visual QA (rule 25): no frozen frames over 1 s, no dips to black between beats, brightness in range, subtitles at most two lines and correctly timed, no overlapping or UI-hidden text, beats in sync with the narration; contact sheets inspected
