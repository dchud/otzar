"""Other spellings that are listed, where `catalog.sounds` has no rule.

A group in the list (`catalog.models.SpellingGroup`) names spellings of
one word. It covers more than the ones it names: the rule joins to each
of them whatever sounds the same, so Mitzvos also stands for Mitsvos and
Mizvos.

A word in two groups is searched by both. The groups themselves stay
apart: with Moshe in one group with Moyshe and in another with Moses, a
search for Moshe finds all three, and one for Moses does not find
Moyshe.
"""

from collections import defaultdict

from catalog import sounds
from catalog.models import SpellingGroup


def listed():
    """The words on the list in the groups that are on, each with the
    others it is searched by."""
    others = defaultdict(dict)
    groups = SpellingGroup.objects.filter(is_on=True)
    for text in groups.values_list("spellings", flat=True):
        group = dict.fromkeys(
            filter(None, map(sounds.place, text.splitlines()))
        )
        for word in group:
            others[word].update((each, None) for each in group if each != word)
    return others
