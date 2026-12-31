"""AI Content Studio - EP002 plan (How Did Moses Really Part the Sea?).

Built from the owner's approved Google Doc (READY FOR PRODUCTION): the timed scene plan, the shared asset rules,
the evidence boundary and the thumbnail concepts. The narration is never edited here: beats only point at paragraph
indices of the approved text. No paid call is made by this module; it builds the storyboard and the estimate.

Rules applied (EDITORIAL_RULES 1-25, docs/content-studio/RENDER_STANDARDS.md):
- No depiction of Moses or any prophet (no face, body or silhouette). Crowds are distant and anonymous.
- Hypothetical or reconstructed content carries a label and is never presented as archival evidence.
- Paid motion only for storytelling-critical moments (wind, water, ship wake) named in the Doc.
- One on-screen label or key fact at a time, one reference per screen, references otherwise go to the description.
- Stills get FFmpeg camera moves; a paid animation is never held frozen to fill its beat.
"""
from __future__ import annotations

NEG = (' Photoreal cinematic documentary still, vertical 9:16, warm desert-coast light, muted palette. '
       'No text, no letters, no logos, no people\'s faces, no prophets or holy figures, no identifiable humans.')

# beat -> paragraph indices (the same indices apply to EN and ID). type: image | animation (paid) | photo (none here)
BEATS = [
    {'beat': 1, 'paras': [0], 'type': 'image', 'motion': 'slow aerial push-in',
     'scene': 'Hook: a coastal aerial view, a distant anonymous crowd at the shore, waves and wind, tension rising.',
     'prompt': 'Aerial view of an ancient Near Eastern coastline at dawn, a distant anonymous crowd on the sand, waves and '
               'low dramatic clouds, a long chariot dust trail far behind, cinematic scale.' + NEG,
     'label': None, 'card': None},
    {'beat': 2, 'paras': [1, 2], 'type': 'image', 'motion': 'slow pan right',
     'scene': 'Tension: distant pursuit on the far shore, dark storm light over water.',
     'prompt': 'Storm light over a wide shallow sea, distant dust of a pursuing force on the far shore, dramatic low sky.' + NEG,
     'label': None, 'card': None},
    {'beat': 3, 'paras': [3, 4], 'type': 'animation', 'motion': 'water walls moving',
     'scene': 'Scripture: moving water walls and a dry path. Staff as a symbolic object. No identifiable prophet.',
     'prompt': 'Slow motion: two great walls of sea water rising on either side of a dry sandy path, spray and wind moving '
               'across the surface, no human figure in frame.' + NEG,
     'label': None, 'card': {'en': "Quran, Ash-Shu'ara 26:63", 'id': "QS Asy-Syu'ara 26:63"}},
    {'beat': 4, 'paras': [5, 6], 'type': 'image', 'motion': 'slow pull-out',
     'scene': 'Exodus east wind across a shallow lagoon, a dry strip of exposed ground.',
     'prompt': 'Wide shallow lagoon at dusk under a strong east wind, bands of exposed wet ground appearing between the '
               'water, grass bending in the wind, no people.' + NEG,
     'label': None, 'card': {'en': 'Exodus 14:21–22', 'id': 'Keluaran 14:21–22'}},
    {'beat': 5, 'paras': [7, 8], 'type': 'image', 'motion': 'slow push-in',
     'scene': 'Wind setdown: a simple top-down schematic of wind pushing water and exposing a path. Labelled as simulation.',
     'prompt': 'Clean top-down schematic illustration of a shallow delta lagoon: arrows showing wind pushing water away, '
               'a pale strip of exposed ground, minimal flat graphic style on a dark background.' + NEG,
     'label': {'en': 'Simulation', 'id': 'Simulasi'}, 'card': {'en': 'Wind setdown, computer model', 'id': 'Wind setdown, model komputer'}},
    {'beat': 6, 'paras': [9], 'type': 'image', 'motion': 'slow pan left',
     'scene': 'Transition: a question about another possibility. Ancient Egyptian harbour at sunrise.',
     'prompt': 'Ancient Egyptian harbour on the Nile at sunrise, wooden hulls on the water, tall reed masts, warm light.' + NEG,
     'label': None, 'card': None},
    {'beat': 7, 'paras': [10, 11], 'type': 'image', 'motion': 'slow push-in',
     'scene': 'Khufu boat: close-ups of wooden hull, rope and joinery. The boat is real but no rights-cleared photo is '
              'available here, so the image is a labelled reconstruction and is not presented as the boat itself.',
     'prompt': 'Close-up reconstruction of ancient Egyptian wooden boat planks and rope lashing, warm workshop light, '
               'shallow depth of field, no inscriptions.' + NEG,
     'label': {'en': 'Illustrative reconstruction', 'id': 'Rekonstruksi ilustratif'},
     'card': {'en': "KHUFU'S BOAT — 4,500 YEARS AGO", 'id': 'KAPAL KHUFU — 4.500 TAHUN'}},
    {'beat': 8, 'paras': [12], 'type': 'image', 'motion': 'slow pan right',
     'scene': 'Technology for crossing water thousands of years ago: a shipwright workshop reconstruction.',
     'prompt': 'Ancient Egyptian shipwright workshop beside a river, half-built wooden hull on timber supports, tools on a bench.' + NEG,
     'label': {'en': 'Illustrative reconstruction', 'id': 'Rekonstruksi ilustratif'}, 'card': None},
    {'beat': 9, 'paras': [13, 14], 'type': 'animation', 'motion': 'ship wake moving',
     'scene': 'Ship analogy, storytelling-critical motion: a ship moves forward and water parts to both sides, the wake '
              'trails behind. Clearly hypothetical.',
     'prompt': 'Slow motion: a wooden ancient vessel moving forward across open water, bow wave splitting to both sides, '
               'a clean wake trailing behind, soft wind on the surface, no people in frame.' + NEG,
     'label': {'en': 'Hypothetical comparison', 'id': 'Perbandingan hipotetis'}, 'card': None},
    {'beat': 10, 'paras': [15, 16], 'type': 'image', 'motion': 'aerial pull-out',
     'scene': 'Aerial view of water displaced on both sides of a hull: the analogy, kept clearly hypothetical.',
     'prompt': 'Aerial view of a wooden vessel on calm water with displaced water pushed to both sides, bright sky, '
               'no people.' + NEG,
     'label': {'en': 'Hypothetical comparison', 'id': 'Perbandingan hipotetis'}, 'card': None},
    {'beat': 11, 'paras': [17], 'type': 'image', 'motion': 'slow push-in',
     'scene': 'Dry path detail: moving ship wake contrasted with dry ground, Quran 20:77 reference on its own.',
     'prompt': 'Split scene: moving water wake on one side, dry cracked ground on the other, dusk light, no people.' + NEG,
     'label': None, 'card': {'en': 'Quran, Taha 20:77', 'id': 'QS Taha 20:77'}},
    {'beat': 12, 'paras': [18, 19], 'type': 'image', 'motion': 'slow pull-out',
     'scene': 'Closing alternatives: a dramatic sea corridor and wind, subtle continuous motion.',
     'prompt': 'Dramatic sea corridor at sunset, wind over the water, a narrow dry path between two calm sea walls, no people.' + NEG,
     'label': None, 'card': None},
    {'beat': 13, 'paras': [20], 'type': 'image', 'motion': 'slow push-in with CTA hold',
     'scene': 'Closing: the final sea and ship comparison shot holds for the 3 s CTA after the spoken question.',
     'prompt': 'Final comparison still: a wooden ancient vessel on a calm sea corridor at golden hour, wind on the water, '
               'no people.' + NEG,
     'label': None, 'card': None},
]

# Thumbnail concepts from the Doc (text is the owner's; generation only after selection).
THUMBNAILS = {
    'A': {'text': {'en': 'MOSES PARTED THE SEA?', 'id': 'MUSA MEMBELAH LAUT?'}, 'recommended': True,
          'visual': 'Divided sea scene with a dramatic wind-blown horizon, a single bold focal point in the lower half, no prophet.'},
    'B': {'text': {'en': 'DID MOSES USE A SHIP?', 'id': 'KAPAL NABI MUSA?'}, 'recommended': False,
          'visual': 'Striking ancient Egyptian wooden boat in the foreground with the divided-sea scene behind it. A question, not a claim.'},
}

# Narrated scenes that must carry the evidence boundary on screen or in narration (Doc: evidence notes).
EVIDENCE_BOUNDARY = {
    'en': 'The Khufu boat shows ancient shipbuilding capability, not that Moses used a vessel. The wind setdown model '
          'does not establish how the event occurred.',
    'id': 'Perahu Khufu menunjukkan kemampuan membuat kapal kuno, bukan bukti bahwa Musa menggunakan kapal. Model wind '
          'setdown tidak membuktikan bagaimana peristiwa itu terjadi.',
}

REFERENCES = [
    "Quran, Ash-Shu'ara 26:63 — https://quran.com/ash-shuara/63?translations=20",
    'Quran, Taha 20:77 — https://quran.com/taha/77?translations=20',
    'Old Testament, Exodus 14:21–22 — https://www.biblegateway.com/passage/?search=Exodus+14%3A21-22&version=NABRE%3BESV',
    'Drews & Han (2010), Dynamics of Wind Setdown at Suez and the Eastern Nile Delta, PLOS ONE, DOI 10.1371/journal.pone.0012481 — https://journals.plos.org/plosone/article?id=10.1371%2Fjournal.pone.0012481',
    'UCAR/NCAR, computer modelling of wind-driven exposure of land (not confirmation of the biblical event) — https://news.ucar.edu/2663/parting-waters-computer-modeling-applies-physics-red-sea-escape-route',
    "Grand Egyptian Museum, Khufu's Boats Museum — https://gem.eg/en/collection/khufus-boats-museum/",
]


def paragraph_count(script: dict) -> int:
    n = {len(script['languages'][lang]['narration']) for lang in ('en', 'id')}
    if len(n) != 1:
        raise ValueError('English and Indonesian narration have different paragraph counts')
    return n.pop()


def check_coverage(script: dict) -> list[str]:
    """Every narration paragraph belongs to exactly one visual beat, in order. Returns problems (empty = fine)."""
    n = paragraph_count(script)
    seen = [p for b in BEATS for p in b['paras']]
    problems = []
    if seen != list(range(n)):
        problems.append(f'beats cover paragraphs {seen}, expected 0..{n - 1} in order')
    for b in BEATS:
        if b['type'] == 'animation' and b['beat'] not in (3, 9):
            problems.append(f'beat {b["beat"]}: paid animation not in the Doc allowance (wind/water/ship only)')
    return problems


def word_check(script: dict) -> dict:
    """Narration is the approved text: the plan references it by index and never rewrites it."""
    return {lang: sum(len(p.split()) for p in script['languages'][lang]['narration']) for lang in ('en', 'id')}
