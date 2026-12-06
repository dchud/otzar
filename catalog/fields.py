"""Text fields that store every value in one Unicode form.

A letter with a mark can arrive as one character or as a base letter
followed by combining marks: ḳ as U+1E33, or as k and U+0323. Records
converted from MARC-8 usually carry the second; what a person types
usually produces the first. The two look alike on the page but compare
unequal, so an author imported from a catalog and the same name typed
into a form would be stored as two authors, and a font that draws the
composed letter well may place a separately encoded mark less well.

These fields put every value into NFC, the composed form, wherever it
comes from: a form, a MARC import, the admin. They do it in to_python,
which Django calls to prepare a value for saving and to prepare the
right-hand side of an exact lookup, so ``Author.objects.get_or_create(
name=...)`` finds the stored author whichever form it is given.
pre_save writes the normalized value back to the instance as well, so
what the instance holds after a save is what the database holds.

NFC leaves a Hebrew letter and its points as separate characters, in a
fixed order: Unicode composes no Hebrew letter with its points.
"""

import unicodedata

from django.db import models


class NFCMixin:
    def to_python(self, value):
        value = super().to_python(value)
        if isinstance(value, str):
            return unicodedata.normalize("NFC", value)
        return value

    def pre_save(self, model_instance, add):
        value = self.to_python(super().pre_save(model_instance, add))
        setattr(model_instance, self.attname, value)
        return value


class NFCCharField(NFCMixin, models.CharField):
    """A CharField whose values are stored and compared in NFC."""


class NFCTextField(NFCMixin, models.TextField):
    """A TextField whose values are stored and compared in NFC."""
