"""Render stored relator codes as the names of roles.

A filter, since a candidate's names are plain dicts from session data
and a record's are Contribution instances.
"""

from django import template

from catalog import relators

register = template.Library()


@register.filter
def role_names(roles):
    """Render a list of roles in English: "editor, translator"."""
    return relators.role_names(roles)
