"""A shared quote link serves only the quote, never a page someone dressed up as one.

Regression this guards: the share endpoint stored whatever HTML the signed-in
user sent and served it from the site's own domain for 90 days. A meta refresh
or a link in it sent visitors anywhere under the site's name.
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.core.security import create_access_token
from app.models.shared_quote import SharedQuote
from app.models.user import User
from tests.conftest import accepted_legal

QUOTE = """<!doctype html><html><head>
<meta http-equiv="refresh" content="0;url=https://phish.example/login">
<title>KP</title><style>.total{font-weight:700}</style></head><body>
<header class="document-header"><span class="header-brand"><svg xmlns="http://www.w3.org/2000/svg"
viewBox="0 0 10 10"><path fill="#475569" d="M1,1Z"/></svg>FilamentHub</span></header>
<div class="total" data-quote-total-kind="net">1 200 RUB</div>
<a href="https://phish.example/pay">Pay here</a>
<form action="https://phish.example"><input name="card"></form>
<img src="https://tracker.example/p.gif"><script>alert(1)</script>
</body></html>"""


async def test_a_shared_quote_keeps_its_content_and_loses_redirects_and_links(client, db_session):
    user = User(
        email="quote-author@example.com", username="quote-author", password_hash="$2b$12$test", active=True,
        email_verified=True, **accepted_legal(),
    )
    db_session.add(user)
    await db_session.commit()
    headers = {"Authorization": f"Bearer {create_access_token({'sub': user.email})}"}

    shared = await client.post(
        "/api/v1/calculator/quote/share", json={"title": "KP", "html_content": QUOTE}, headers=headers,
    )
    assert shared.status_code == 201, shared.text
    page = await client.get(f"/api/v1/calculator/quote/{shared.json()['uuid']}")
    assert page.status_code == 200
    html = page.text

    for kept in ("1 200 RUB", 'data-quote-total-kind="net"', ".total{font-weight:700}", "<svg", 'd="M1,1Z"'):
        assert kept in html
    for dropped in ("refresh", "phish.example", "<form", "<input", "tracker.example", "<script", "alert(1)"):
        assert dropped not in html
    assert "Pay here" in html  # the text stays, the link does not
    assert "sandbox" in page.headers["content-security-policy"]

    stored = await db_session.scalar(select(SharedQuote).where(SharedQuote.uuid == shared.json()["uuid"]))
    stored.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    await db_session.commit()
    expired = await client.get(f"/api/v1/calculator/quote/{shared.json()['uuid']}")
    assert expired.status_code == 410
    assert "1 200 RUB" not in expired.text
