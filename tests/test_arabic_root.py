"""Arabic root identification (Phase 1).

Run with:  python -m unittest tests.test_arabic_root -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

_SKILL = Path(__file__).resolve().parent.parent / '.agent' / 'skills' / 'arabic-root' / 'scripts'
if str(_SKILL) not in sys.path:
    sys.path.insert(0, str(_SKILL))

from arabic_root import identify_roots  # noqa: E402

# Original Phase 1 test table: (input, expected 3 HP as displayed).
# قَالُوا is not here: fatha on C1 leaves و and ي open (Arramooz lists قيل for قال),
# so it is tested as ambiguous below rather than forced to ق و ل.
CASES = [
    ('يُقِيمُونَ', 'ق و م'),
    ('كُنْتُمْ', 'ك و ن'),
    ('أَنْزَلَ', 'ن ز ل'),
    ('تَعْلَمُونَ', 'ع ل م'),
    ('رُزِقُوا', 'ر ز ق'),
    ('يَكْذِبُونَ', 'ك ذ ب'),
    ('أَخْرَجَ', 'خ ر ج'),
]

# Regression cases for Ajwaf (hollow) verbs, including I'lal Hadhf forms.
AJWAF_REGRESSION = [
    ('كُنَّا', 'ك و ن'),
    ('كُنَّ', 'ك و ن'),
    ('قُلْنَا', 'ق و ل'),
    ('قُلْتُمْ', 'ق و ل'),
    ('قُلْ', 'ق و ل'),
    ('بِعْنَا', 'ب ي ع'),
    ('بِعْتُمْ', 'ب ي ع'),
    ('أَقِمْ', 'ق و م'),
    ('أَقِيمُوا', 'ق و م'),
    ('يُقِيمُونَ', 'ق و م'),
]


# Mudhari (present tense) forms.
MUDHARI = [
    ('يَقُولُ', 'ق و ل'),
    ('يَقُولُونَ', 'ق و ل'),
    ('يَبِيعُ', 'ب ي ع'),
    ('يَبِيعُونَ', 'ب ي ع'),
    ('يَكُونُ', 'ك و ن'),
]


def _roots(result: dict) -> list[str]:
    return [c['root_spaced'] for c in result['roots']]


def _validated(result: dict) -> list[str]:
    return [c['root_spaced'] for c in result['roots'] if c['morph_validated']]


def _bare(word: str) -> str:
    return ''.join(ch for ch in word if not '\u064B' <= ch <= '\u065F')


class RequiredCases(unittest.TestCase):
    def test_original_table(self):
        for word, expected in CASES:
            with self.subTest(word=word):
                result = identify_roots(word)
                self.assertEqual(result['status'], 'ok', result)
                self.assertEqual(_roots(result), [expected])
                self.assertTrue(result['roots'][0]['morph_validated'])


class MudhariRegression(unittest.TestCase):
    def test_mudhari_forms(self):
        for word, expected in MUDHARI:
            with self.subTest(word=word):
                result = identify_roots(word)
                self.assertEqual(result['status'], 'ok', result)
                self.assertEqual(_roots(result), [expected], result)
                self.assertTrue(result['roots'][0]['morph_validated'])


class AjwafRegression(unittest.TestCase):
    def test_ajwaf_cases(self):
        for word, expected in AJWAF_REGRESSION:
            with self.subTest(word=word):
                result = identify_roots(word)
                self.assertEqual(result['status'], 'ok', result)
                self.assertEqual(_roots(result), [expected], result)
                self.assertTrue(result['roots'][0]['morph_validated'])

    def test_hollow_past_with_person_suffix(self):
        # Hollow stem with alif, past 3fs and 3pl (no Qalsadi analysis for the first).
        for word in ('كَانَتْ', 'كَانُوا', 'كُنْتَ'):
            with self.subTest(word=word):
                result = identify_roots(word)
                self.assertEqual(_roots(result), ['ك و ن'], result)


class ExistenceVersusValidation(unittest.TestCase):
    def test_wrong_qalsadi_root_is_not_returned(self):
        # Qalsadi proposes كنن for كُنَّا. The root exists in Arramooz, but the word
        # does not contain its letters in order, so it must not be returned.
        result = identify_roots('كُنَّا')
        self.assertNotIn('ك ن ن', _roots(result), result)

    def test_root_exists_flag_is_reported(self):
        result = identify_roots('كُنَّا')
        for c in result['roots']:
            self.assertTrue(c['root_exists'])
            self.assertTrue(c['morph_validated'])

    def test_form_iv_rejects_root_without_form_iv_lemma(self):
        # قيم exists in Arramooz (form II lemma) but has no Form IV lemma, so أَقِمْ is قوم only.
        result = identify_roots('أَقِمْ')
        self.assertEqual(_validated(result), ['ق و م'], result)


class Ambiguity(unittest.TestCase):
    def test_fatha_hollow_past_is_ambiguous_not_narrowed(self):
        # Shape alone cannot choose و or ي for a fatha C1. Qalsadi prefers ق و ل, but its
        # choice is only a flag (analyzer_supported), so both roots stay in the result.
        for word in ('قَالُوا', 'قَالَ'):
            with self.subTest(word=word):
                result = identify_roots(word)
                self.assertEqual(result['status'], 'ambiguous', result)
                self.assertEqual(_roots(result), ['ق و ل', 'ق ي ل'], result)
                supported = {c['root_spaced']: c['analyzer_supported'] for c in result['roots']}
                self.assertTrue(supported['ق و ل'])
                self.assertFalse(supported['ق ي ل'])

    def test_unvocalized_present_is_ambiguous(self):
        # Without harakat, يقيمون can be Form IV (قوم) or Form I of a ي-root (قيم).
        result = identify_roots('يقيمون')
        self.assertEqual(result['status'], 'ambiguous', result)
        self.assertIn('ق و م', _roots(result))
        self.assertIn('ق ي م', _roots(result))

    def test_unvocalized_hollow_past_keeps_both_middle_letters(self):
        # Without harakat the vowel on C1 is unknown, so و and ي both stay open.
        result = identify_roots('قلتم')
        self.assertEqual(result['status'], 'ambiguous', result)
        self.assertIn('ق و ل', _roots(result))
        self.assertIn('ق ي ل', _roots(result))

    def test_strong_root_not_forced_into_ambiguity(self):
        # وَعَدَ is وعد only: عدد fails the letter-order check, so it is not a candidate.
        result = identify_roots('وَعَدَ')
        self.assertEqual(result['status'], 'ok', result)
        self.assertEqual(_roots(result), ['و ع د'], result)


class UnvocalizedRobustness(unittest.TestCase):
    def test_without_harakat_contains_expected_root(self):
        for word, expected in CASES + AJWAF_REGRESSION:
            bare = _bare(word)
            with self.subTest(word=bare):
                result = identify_roots(bare)
                self.assertIn(expected, _roots(result), result)


class Guards(unittest.TestCase):
    def test_non_arabic_rejected(self):
        with self.assertRaises(ValueError):
            identify_roots('hello')
        with self.assertRaises(ValueError):
            identify_roots('   ')

    def test_no_fabricated_root(self):
        result = identify_roots('ضقغخ')
        self.assertEqual(result['status'], 'not_found', result)
        self.assertEqual(result['roots'], [])


if __name__ == '__main__':
    unittest.main()
