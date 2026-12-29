"""Public Wiki ranking, pagination and visibility."""

from datetime import datetime, timezone

import pytest

from app.models.wiki_article import WikiArticle, WikiArticleStatus
from app.models.wiki_category import WikiCategory
from app.models.wiki_space import WikiSpace

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def wiki_articles(db_session):
    db_session.add_all(
        [
            WikiSpace(id=1, key="guides", order=0, allows_community_authors=False),
            WikiSpace(id=2, key="knowledge", order=10, allows_community_authors=True),
            WikiCategory(id=1, name="Materials", slug="materials", description="Materials", order=0),
        ]
    )
    await db_session.flush()

    def article(
        article_id,
        *,
        views=1,
        day=1,
        order=0,
        space_id=2,
        language="ru",
        status=WikiArticleStatus.PUBLISHED,
    ):
        return WikiArticle(
            id=article_id,
            category_id=1,
            space_id=space_id,
            language=language,
            title=f"PLA article {article_id}",
            slug=f"pla-article-{article_id}",
            content_key=f"pla-article-{article_id}",
            summary="Summary",
            content="Article",
            views=views,
            order=order,
            status=status,
            created_at=datetime(2026, 12, day, tzinfo=timezone.utc),
        )

    db_session.add_all(
        [
            *(article(article_id) for article_id in range(1, 13)),
            article(13, views=100, order=1),
            article(14, views=100, day=2, order=1),
            article(15, views=10, day=3, order=1),
            article(16, views=1000, day=4, status=WikiArticleStatus.DRAFT),
            article(17, views=1000, day=4, language="en"),
            article(18, views=1000, day=4, space_id=1),
        ]
    )
    await db_session.commit()


async def test_wiki_ranking_sorts_before_pagination(client, wiki_articles):
    filters = {"space": "knowledge", "language": "ru", "page_size": 2}
    for sort, expected in [(None, [1, 2]), ("popular", [13, 14]), ("recent", [15, 14])]:
        params = {**filters, "sort": sort} if sort else filters
        response = await client.get("/api/v1/wiki/articles", params=params)
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["total"] == 15
        assert [article["id"] for article in payload["items"]] == expected

    response = await client.get(
        "/api/v1/wiki/articles",
        params={**filters, "sort": "popular", "page": 2},
    )
    assert response.status_code == 200, response.text
    assert [article["id"] for article in response.json()["items"]] == [15, 1]

    invalid_sort = await client.get("/api/v1/wiki/articles", params={"sort": "title"})
    assert invalid_sort.status_code == 422

    private = await client.get(
        "/api/v1/wiki/articles", params={"sort": "popular", "published_only": "false"}
    )
    assert private.status_code == 403


async def test_wiki_search_has_stable_page_boundaries(client, wiki_articles):
    results = []
    for page in [1, 2, 3]:
        response = await client.get(
            "/api/v1/wiki/search",
            params={
                "q": "PLA",
                "space": "knowledge",
                "language": "ru",
                "page": page,
                "page_size": 7,
            },
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["page"] == page
        assert payload["total"] == 15
        assert payload["total_pages"] == 3
        results.append([article["id"] for article in payload["items"]])

    assert results == [[15, 14, 1, 2, 3, 4, 5], list(range(6, 13)), [13]]
