"""Catalog candidates for tests: built by hand, or parsed from MARC.

``sources.marc.parse_record`` makes each author and publisher as a dict
with every key present, so a fixture has to as well.
"""

from xml.sax.saxutils import escape

import mrrc


def named(name, romanized="", *roles):
    """One of a candidate's ``authors``."""
    return {"name": name, "name_romanized": romanized, "roles": list(roles)}


def published_by(name, place=""):
    """One of a candidate's ``publishers``."""
    return {"name": name, "place": place}


def marc_record(*fields):
    """A MARC record of data fields, each a pair such as
    ("100", "$aHalevi, Judah,$eauthor.") or, with its two indicators,
    ("264 1", "$aBoston :$bBeacon Press")."""
    datafields = "".join(
        f'<datafield tag="{tag[:3]}" ind1="{tag[3:4] or " "}"'
        f' ind2="{tag[4:5] or " "}">'
        + "".join(
            f'<subfield code="{part[0]}">{escape(part[1:])}</subfield>'
            for part in content.split("$")[1:]
        )
        + "</datafield>"
        for tag, content in fields
    )
    return mrrc.xml_to_record(
        '<record xmlns="http://www.loc.gov/MARC21/slim">'
        "<leader>00000nam a2200000 i 4500</leader>"
        f"{datafields}</record>"
    )
