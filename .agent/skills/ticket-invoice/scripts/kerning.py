"""Minimal GPOS pair-kerning reader (fontTools) so ReportLab text matches
browser (Chrome/Skia) rendering of the same font."""
from __future__ import annotations

from functools import lru_cache

from fontTools.ttLib import TTFont as FTFont


class Kerner:
    def __init__(self, path: str):
        f = FTFont(path, lazy=True)
        self.upm = f['head'].unitsPerEm
        self.cmap = f.getBestCmap()
        self.adv = {g: a for g, (a, _) in f['hmtx'].metrics.items()}
        self.subtables = []
        gpos = f['GPOS'].table
        lookups = set()
        for fr in gpos.FeatureList.FeatureRecord:
            if fr.FeatureTag == 'kern':
                lookups.update(fr.Feature.LookupListIndex)
        for li in sorted(lookups):
            lk = gpos.LookupList.Lookup[li]
            for st in lk.SubTable:
                if lk.LookupType == 9:
                    st = st.ExtSubTable
                if hasattr(st, 'PairSet') or hasattr(st, 'Class1Record'):
                    self.subtables.append(st)
        # Tabular figures (CSS font-variant-numeric: tabular-nums): glyph -> tnum glyph
        self.tnum = {}
        gsub = f['GSUB'].table
        for fr in gsub.FeatureList.FeatureRecord:
            if fr.FeatureTag != 'tnum':
                continue
            for li in fr.Feature.LookupListIndex:
                lk = gsub.LookupList.Lookup[li]
                for st in lk.SubTable:
                    if lk.LookupType == 7:
                        st = st.ExtSubTable
                    if hasattr(st, 'mapping'):
                        self.tnum.update(st.mapping)

    def advance(self, ch: str, size: float, tnum: bool = False) -> float:
        g = self.cmap.get(ord(ch))
        if tnum and g in self.tnum:
            g = self.tnum[g]
        return self.adv.get(g, 0) * size / self.upm

    @lru_cache(maxsize=None)
    def pair(self, a: str, b: str) -> int:
        ga, gb = self.cmap.get(ord(a)), self.cmap.get(ord(b))
        if ga is None or gb is None:
            return 0
        for st in self.subtables:
            cov = st.Coverage.glyphs
            if ga not in cov:
                continue
            if st.Format == 1:
                ps = st.PairSet[cov.index(ga)]
                for rec in ps.PairValueRecord:
                    if rec.SecondGlyph == gb:
                        v = rec.Value1
                        return getattr(v, 'XAdvance', 0) or 0 if v else 0
            elif st.Format == 2:
                c1 = st.ClassDef1.classDefs.get(ga, 0)
                c2 = st.ClassDef2.classDefs.get(gb, 0)
                v = st.Class1Record[c1].Class2Record[c2].Value1
                x = getattr(v, 'XAdvance', 0) or 0 if v else 0
                if x:
                    return x
        return 0

    def positions(self, text: str, size: float, tracking: float = 0.0, tnum: bool = False):
        """x offset of each char (and total width) with kerning + letter-spacing.

        With tnum, a digit/period sits centred in its tabular advance (the
        proportional outline is drawn), and pairs involving them are not kerned.
        """
        xs, x = [], 0.0
        for i, ch in enumerate(text):
            adv = self.advance(ch, size, tnum)
            shift = (adv - self.advance(ch, size)) / 2 if tnum else 0.0
            xs.append(x + shift)
            x += adv + tracking
            if i + 1 < len(text):
                nxt = text[i + 1]
                if not (tnum and (self._is_tab(ch) or self._is_tab(nxt))):
                    x += self.pair(ch, nxt) * size / self.upm
        return xs, x

    def _is_tab(self, ch: str) -> bool:
        return self.cmap.get(ord(ch)) in self.tnum
