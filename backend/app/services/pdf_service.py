"""HTML-to-PDF conversion service using WeasyPrint."""

import logging

logger = logging.getLogger(__name__)

MAX_HTML_SIZE = 500_000

_FONT_REPLACEMENT = (
    '"Segoe UI", Arial, sans-serif',
    '"Liberation Sans", "DejaVu Sans", Arial, sans-serif',
)

# Quote styles shift the running header and footer for browsers that print them as
# fixed blocks. The renderer places both itself, so the same shift would push them
# off the sheet. Kept here because saved documents carry their own styles.
_RUNNING_BLOCKS_CSS = """
.document-header, .document-footer {
    top: auto !important; right: auto !important; bottom: auto !important; left: auto !important;
}
"""


def generate_pdf_from_html(html_content: str) -> bytes:
    """Convert an HTML string to PDF bytes.

    Replaces Windows-specific fonts with Linux-compatible alternatives
    before rendering.

    Quote HTML is user-supplied: with no allowed protocol the renderer fetches
    nothing at all, otherwise a crafted document turns PDF generation into an
    SSRF / local-file-read primitive.
    """
    if len(html_content) > MAX_HTML_SIZE:
        raise ValueError(f"HTML content exceeds {MAX_HTML_SIZE} bytes")

    # lazy: heavy native dep, keeps module importable without it
    from weasyprint import CSS, HTML
    from weasyprint.urls import URLFetcher

    safe_html = html_content.replace(_FONT_REPLACEMENT[0], _FONT_REPLACEMENT[1])
    fetch_nothing = URLFetcher(allowed_protocols=(), allow_redirects=False)
    return HTML(string=safe_html, url_fetcher=fetch_nothing).write_pdf(
        stylesheets=[CSS(string=_RUNNING_BLOCKS_CSS)]
    )
