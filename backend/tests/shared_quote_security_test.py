"""Regression guards for shared-quote security.

Оба вектора уже закрыты в коде; тесты фиксируют инварианты, чтобы защиту
нельзя было снять незаметно:
- браузер: публичный HTML отдаётся со script-blocking CSP;
- сервер: PDF-рендер (weasyprint) не тянет внешние/локальные ресурсы (SSRF/LFI).
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.calculator import get_shared_quote
from app.models.shared_quote import SharedQuote
from app.models.user import User


@pytest.mark.asyncio
async def test_shared_quote_served_with_script_blocking_csp(
    db_session: AsyncSession, auth_user: User
):
    """get_shared_quote должен отдавать CSP без script-src (→ default-src 'none') + nosniff."""
    quote = SharedQuote(
        user_id=auth_user.id,
        title="Q",
        html_content="<script>alert(1)</script><p>hi</p>",
    )
    db_session.add(quote)
    await db_session.commit()
    await db_session.refresh(quote)

    resp = await get_shared_quote(quote.uuid, db_session)

    csp = resp.headers["Content-Security-Policy"]
    assert "default-src 'none'" in csp
    # никакого script-src (даже 'self'/'unsafe-inline') — иначе скрипты снова исполнятся
    assert "script-src" not in csp
    assert resp.headers["X-Content-Type-Options"] == "nosniff"


async def test_downloaded_quote_pdf_preserves_cyrillic_and_currency(auth_client):
    import io

    from pypdf import PdfReader

    response = await auth_client.post(
        "/api/v1/calculator/quote/pdf",
        json={"title": "КП-42", "html_content": "<p>Корпус датчика</p><p>650 ₽</p>"},
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    document = PdfReader(io.BytesIO(response.content))
    text = " ".join(document.pages[0].extract_text().split())
    assert "Корпус датчика" in text
    assert "650 ₽" in text


def test_quote_pdf_fetches_neither_addresses_nor_files(tmp_path):
    """A real render, not a stand-in: the guard has to survive library updates."""
    import io
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from pypdf import PdfReader

    from app.services.pdf_service import generate_pdf_from_html

    asked: list[str] = []

    class Internal(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_args):
            pass

    secret = tmp_path / "secret.txt"
    secret.write_text("server secret")
    server = HTTPServer(("127.0.0.1", 0), Internal)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        address = f"http://127.0.0.1:{server.server_port}"
        pdf = generate_pdf_from_html(
            f"<link rel='stylesheet' href='{address}/style.css'>"
            f"<link rel='attachment' href='{secret.as_uri()}'>"
            f"<style>@import '{address}/import.css';"
            f"body {{ background: url({address}/background.png) }}</style>"
            f"<img src='{address}/image.png'><p>Quote 42</p>"
        )
    finally:
        server.shutdown()
        server.server_close()

    document = PdfReader(io.BytesIO(pdf))
    assert "Quote 42" in document.pages[0].extract_text()
    assert asked == []
    assert not document.attachments


def test_quote_pdf_keeps_the_running_footer_on_the_sheet():
    """The footer says the quote is not an offer; the browser-only shift once cut it off."""
    import io

    from pypdf import PdfReader

    from app.services.pdf_service import generate_pdf_from_html

    pdf = generate_pdf_from_html(
        "<style>@page { size: A4; margin: 16mm 12mm 20mm;"
        " @bottom-center { content: element(quoteFooter); vertical-align: top; width: 100%; } }"
        " .document-footer { position: fixed; bottom: -15mm; left: 0; right: 0; height: 12mm; }"
        " .document-footer { position: running(quoteFooter); width: 100%; height: auto;"
        " padding: 2mm 0 0; font-size: 9px; }</style>"
        "<p>Quote 42</p><footer class='document-footer'><p>Not an offer</p></footer>"
    )

    heights: list[float] = []
    PdfReader(io.BytesIO(pdf)).pages[0].extract_text(
        visitor_text=lambda text, cm, tm, *_: heights.append(tm[5] * cm[3] + cm[5])
        if "Not an offer" in text
        else None
    )
    # Points from the bottom edge; the shift alone is 15 mm, about 42 points.
    assert heights and 25 < heights[0] < 57
