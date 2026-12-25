"""A work issued in parts: the volumes of it the catalog has, and which
it lacks."""

from dataclasses import dataclass
from itertools import pairwise

from django.db.models import Q


@dataclass
class Missing:
    """The volumes of a set that are not held: runs of numbers, as
    (first, last), and the ones called something else."""

    runs: list
    others: list

    @property
    def count(self):
        return len(self.others) + sum(
            last - first + 1 for first, last in self.runs
        )

    @property
    def parts(self):
        """Each run and each other volume, as the line names it."""
        runs = (
            f"{first}" if first == last else f"{first}–{last}"
            for first, last in self.runs
        )
        return [*runs, *self.others]

    def __str__(self):
        return ", ".join(self.parts)


def missing(series):
    """What *series* lacks: each volume entered as not held, any number
    between two others with nothing entered for it, and the rest of the
    volumes it is known to have. A set numbered past its total is
    counted some other way, and its total says nothing of which.

    The runs are worked out from their ends, since a set can have a
    volume 1 and a volume numbered by its year.
    """
    entered, held, others = set(), set(), []
    for volume in series.volumes.all():
        if volume.volume_number.isdecimal():
            entered.add(int(volume.volume_number))
            if volume.held:
                held.add(int(volume.volume_number))
        elif not volume.held:
            others.append(volume.volume_number)
    runs = []
    if entered:
        first, last = min(entered), max(entered)
        if series.total_volumes and last <= series.total_volumes:
            first, last = min(first, 1), series.total_volumes
        ends = [first - 1, *sorted(held), last + 1]
        runs = [
            (before + 1, after - 1)
            for before, after in pairwise(ends)
            if after - before > 1
        ]
    return Missing(runs, others)


@dataclass
class Volume:
    """One volume the catalog has: its number, what to call it, its
    record, which a volume entered by hand can be without, and whether
    the collection holds a copy, which one with a record can lack."""

    number: str
    name: str
    record: object
    held: bool = True


@dataclass
class SetVolumes:
    """What a set's page lays out."""

    numbered: list
    unnumbered: list
    missing: Missing

    @property
    def count(self):
        return len(self.numbered) + len(self.unnumbered)


def _volume(number, record, series, held=True):
    """A record titled as its set is goes by the title of its part, which
    says which volume it is."""
    if record is None:
        return Volume(number, "", None, held)
    names = [record.title, record.volume_part_title]
    if record.title == series.title and record.volume_part_title:
        names = names[1:]
    return Volume(number, " : ".join(filter(None, names)), record, held)


def volumes(series):
    """The volumes of *series*, those whose number is known in order.

    A place with a record is listed whether or not its copy is held, so
    that the record is on its set's page. One not held is among the
    missing as well.
    """
    places = series.volumes.filter(
        Q(held=True) | Q(record__isnull=False)
    ).select_related("record")
    return SetVolumes(
        numbered=[
            _volume(place.volume_number, place.record, series, place.held)
            for place in places
        ],
        unnumbered=[
            _volume(record.volume_part_number, record, series)
            for record in series.unnumbered()
        ],
        missing=missing(series),
    )
