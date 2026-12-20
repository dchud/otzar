"""A work issued in parts: the volumes of it the catalog has, and which
it lacks."""

from dataclasses import dataclass
from itertools import pairwise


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

    def __str__(self):
        runs = (
            f"{first}" if first == last else f"{first}–{last}"
            for first, last in self.runs
        )
        return ", ".join([*runs, *self.others])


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
    """One volume the catalog has: its number, what to call it, and its
    record, which a volume entered by hand can be without."""

    number: str
    name: str
    record: object


@dataclass
class SetVolumes:
    """What a set's page lays out."""

    numbered: list
    unnumbered: list
    missing: Missing

    @property
    def count(self):
        return len(self.numbered) + len(self.unnumbered)


def _volume(number, record, series):
    """A record titled as its set is goes by the title of its part, which
    says which volume it is."""
    if record is None:
        return Volume(number, "", None)
    names = [record.title, record.volume_part_title]
    if record.title == series.title and record.volume_part_title:
        names = names[1:]
    return Volume(number, " : ".join(filter(None, names)), record)


def volumes(series):
    """The volumes of *series*, those whose number is known in order."""
    held = series.volumes.filter(held=True).select_related("record")
    return SetVolumes(
        numbered=[
            _volume(place.volume_number, place.record, series)
            for place in held
        ],
        unnumbered=[
            _volume(record.volume_part_number, record, series)
            for record in series.unnumbered()
        ],
        missing=missing(series),
    )
