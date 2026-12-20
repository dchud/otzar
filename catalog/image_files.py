"""Stored images go when the rows that name them do.

Deleting a row leaves its file in storage, and nothing else names it
from then on. A record takes its cover and its photographs with it,
whether it is deleted from its page or in the admin.
"""

from functools import partial

from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver

from catalog.models import RecordCover, TitlePageImage


@receiver(post_delete, sender=RecordCover)
@receiver(post_delete, sender=TitlePageImage)
def delete_image_file(sender, instance, **kwargs):
    """Delete the file once the deletion is committed, so that one that
    is undone keeps it. A file that cannot be deleted is logged: the row
    is gone by then, and the page has nothing to say about it."""
    image = instance.image
    if image:
        transaction.on_commit(
            partial(image.storage.delete, image.name), robust=True
        )
