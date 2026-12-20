"""Template context every page needs."""

from django.conf import settings

from otzar.build_info import GITHUB_URL
from otzar.staff import is_staff_session

# The user guide, where MkDocs publishes it: `site_url` in mkdocs.yml.
HELP_URL = "https://dchud.github.io/otzar/user-guide/"

# The main navigation's sections, by the URL names that belong to each.
# Browse is matched by path instead, since every page under /browse/ is
# part of it.
_SECTIONS = {
    "home": "search",
    "catalog_search": "search",
    "isbn_scan": "add",
    "title_page_scan": "add",
    "manual_entry": "add",
    "confirm_candidate": "add",
    "ingest": "queue",
    "review_queue": "queue",
    "confirm_scan": "queue",
}


def nav_section(request):
    """The main navigation section the page belongs to, or None.

    A record page belongs to none of them: it is reached from search,
    from a browse list and from the queue alike.
    """
    if request.path.startswith("/browse/"):
        return "browse"
    match = getattr(request, "resolver_match", None)
    if match is None:
        return None
    return _SECTIONS.get(match.url_name)


def site_chrome(request):
    """Repository and help links, build identity, the current section, and whether
    to show what only staff may do.

    ``build_info`` is None when the running tree carries no git
    metadata, and the footer then shows no build line.
    """
    return {
        "github_url": GITHUB_URL,
        "help_url": HELP_URL,
        "build_info": settings.BUILD_INFO,
        "nav_section": nav_section(request),
        "staff_session": is_staff_session(request),
    }
