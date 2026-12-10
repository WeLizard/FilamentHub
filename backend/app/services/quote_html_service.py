"""Make a stored quote document safe to serve from the site's own domain.

A shared quote is HTML the quoting user's browser built, so the server cannot
trust it: anyone signed in could store a page that redirects visitors (meta
refresh), links them to a phishing site or shows a form, all under the site's
address. The quote builders only emit text, tables, CSS and the inline logo,
so everything else is dropped rather than filtered.
"""

import nh3

_QUOTE_TAGS = {
    "b", "body", "br", "div", "em", "footer", "g", "h1", "h2", "h3", "h4", "head", "header", "html", "i", "li",
    "ol", "p", "path", "section", "small", "span", "strong", "style", "svg", "table", "tbody", "td", "tfoot", "th",
    "thead", "title", "tr", "ul",
}
_QUOTE_ATTRIBUTES = {
    "*": {"class", "lang"},
    "svg": {"xmlns", "viewBox", "fill"},
    "path": {"d", "fill"},
}


def sanitize_quote_html(html: str) -> str:
    """Return the quote as a standalone page holding only its text, layout and logo."""
    body = nh3.clean(
        html,
        tags=_QUOTE_TAGS,
        clean_content_tags={"iframe", "noscript", "object", "script", "template", "textarea"},
        attributes=_QUOTE_ATTRIBUTES,
        generic_attribute_prefixes={"data-"},
        url_schemes=set(),
        strip_comments=True,
    )
    return f'<!doctype html>\n<html><head><meta charset="utf-8"></head><body>{body}</body></html>'
