"""Wiki API endpoints."""

import hashlib
import logging
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy import String, cast, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.dependencies import (
    get_current_active_user,
    get_current_active_user_optional,
    get_current_admin_user,
)
from app.core.errors import (
    ERR_ACCESS_DENIED,
    ERR_ALREADY_FEEDBACK,
    ERR_ALREADY_HELPFUL,
    ERR_ARTICLE_NOT_FOUND,
    ERR_ARTICLE_NOT_PUBLISHED,
    ERR_ARTICLE_SLUG_EXISTS,
    ERR_CATEGORY_NAME_EXISTS,
    ERR_CATEGORY_NOT_FOUND,
    ERR_CATEGORY_SLUG_EXISTS,
    ERR_CATEGORY_SLUG_OR_NAME_EXISTS,
    ERR_HELPFUL_MARK_NOT_FOUND,
    ERR_WIKI_CONTENT_KEY_EXISTS,
    ERR_WIKI_USE_FEEDBACK,
    raise_error,
)
from app.core.limiter import limiter
from app.core.utils import like_pattern
from app.db.session import get_db
from app.models.user import User, UserRole
from app.models.wiki_article import WikiArticle, WikiArticleStatus, WikiGuideProgress
from app.models.wiki_category import WikiCategory
from app.models.wiki_feedback import WikiArticleFeedback, WikiFeedbackType
from app.models.wiki_space import WikiSpace
from app.schemas.wiki import (
    WikiArticleCreate,
    WikiArticleListResponse,
    WikiArticleResponse,
    WikiArticleSummary,
    WikiArticleTranslationResponse,
    WikiArticleUpdate,
    WikiCategoryCreate,
    WikiCategoryListResponse,
    WikiCategoryResponse,
    WikiCategoryUpdate,
    WikiFeedbackCreate,
    WikiFeedbackResponse,
    WikiFeedbackStats,
    WikiGuideProgressResponse,
    WikiGuideProgressUpdate,
)
from app.services.wiki_revision_service import (
    create_article_with_revision,
    is_wiki_editor,
    publish_editorial_snapshot,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/wiki", tags=["wiki"])


@router.get("/progress", response_model=WikiGuideProgressResponse)
async def get_guide_progress(
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> WikiGuideProgressResponse:
    """Return all completed guide identities for the signed-in account."""

    guide_ids = (
        await db.execute(
            select(WikiGuideProgress.guide_id)
            .where(WikiGuideProgress.user_id == current_user.id)
            .order_by(WikiGuideProgress.completed_at.asc())
        )
    ).scalars().all()
    return WikiGuideProgressResponse(guide_ids=list(guide_ids))


@router.put("/progress", response_model=WikiGuideProgressResponse)
async def merge_guide_progress(
    data: WikiGuideProgressUpdate,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> WikiGuideProgressResponse:
    """Idempotently merge browser completion markers into the account."""

    existing = set(
        (
            await db.execute(
                select(WikiGuideProgress.guide_id).where(
                    WikiGuideProgress.user_id == current_user.id,
                    WikiGuideProgress.guide_id.in_(data.guide_ids),
                )
            )
        ).scalars().all()
    )
    for guide_id in data.guide_ids:
        if guide_id not in existing:
            db.add(WikiGuideProgress(user_id=current_user.id, guide_id=guide_id))
    await db.commit()

    merged = (
        await db.execute(
            select(WikiGuideProgress.guide_id)
            .where(WikiGuideProgress.user_id == current_user.id)
            .order_by(WikiGuideProgress.completed_at.asc())
        )
    ).scalars().all()
    return WikiGuideProgressResponse(guide_ids=list(merged))


# ============================================================================
# Wiki Categories
# ============================================================================

@router.get("/categories", response_model=WikiCategoryListResponse)
async def list_categories(
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    space: str | None = Query(None, pattern="^(guides|knowledge)$"),
    language: str | None = Query(None, pattern="^(ru|en|zh)$"),
    page: int = Query(1, ge=1, description="Page number"),
    page_size: int = Query(50, ge=1, le=100, description="Items per page"),
) -> WikiCategoryListResponse:
    """
    Получить список всех категорий Wiki.

    Возвращает категории отсортированные по полю order.
    """
    # Подсчет общего количества
    count_result = await db.execute(select(func.count(WikiCategory.id)))
    total = count_result.scalar_one()

    article_match = (
        (WikiArticle.category_id == WikiCategory.id)
        & (WikiArticle.status == WikiArticleStatus.PUBLISHED)
    )
    if space:
        space_id = (
            select(WikiSpace.id).where(WikiSpace.key == space).scalar_subquery()
        )
        article_match &= WikiArticle.space_id == space_id
    if language:
        article_match &= WikiArticle.language == language

    # Получение категорий с подсчетом опубликованных статей нужного пространства.
    # Пустые категории сохраняются в ответе, чтобы редактор новой статьи мог
    # использовать уже настроенную таксономию.
    query = (
        select(
            WikiCategory,
            func.count(WikiArticle.id).label("articles_count")
        )
        .outerjoin(WikiArticle, article_match)
        .group_by(WikiCategory.id)
        .order_by(WikiCategory.order.asc(), WikiCategory.name.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )

    result = await db.execute(query)
    rows = result.all()

    # Формируем ответ
    categories = []
    for category, articles_count in rows:
        category_dict = {
            "id": category.id,
            "name": category.name,
            "slug": category.slug,
            "description": category.description,
            "icon": category.icon,
            "order": category.order,
            "created_at": category.created_at,
            "updated_at": category.updated_at,
            "articles_count": articles_count or 0,
        }
        categories.append(WikiCategoryResponse(**category_dict))

    return WikiCategoryListResponse(
        items=categories,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=(total + page_size - 1) // page_size,
    )


@router.get("/categories/{category_slug}", response_model=WikiCategoryResponse)
async def get_category(
    category_slug: str,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> WikiCategoryResponse:
    """Получить категорию по slug."""
    # Получаем категорию с подсчетом опубликованных статей
    query = (
        select(
            WikiCategory,
            func.count(WikiArticle.id).label("articles_count")
        )
        .outerjoin(WikiArticle, (WikiArticle.category_id == WikiCategory.id) & (WikiArticle.status == WikiArticleStatus.PUBLISHED))
        .where(WikiCategory.slug == category_slug)
        .group_by(WikiCategory.id)
    )

    result = await db.execute(query)
    row = result.first()

    if not row:
        raise_error(404, ERR_CATEGORY_NOT_FOUND)

    category, articles_count = row

    return WikiCategoryResponse(
        id=category.id,
        name=category.name,
        slug=category.slug,
        description=category.description,
        icon=category.icon,
        order=category.order,
        created_at=category.created_at,
        updated_at=category.updated_at,
        articles_count=articles_count or 0,
    )


@router.post("/categories", response_model=WikiCategoryResponse)
async def create_category(
    data: WikiCategoryCreate,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    _current_user: Annotated[User, Depends(get_current_admin_user)],
) -> WikiCategoryResponse:
    """Создать новую категорию (только для администраторов)."""
    # Проверка уникальности slug
    existing = await db.execute(
        select(WikiCategory).where(
            (WikiCategory.slug == data.slug) | (WikiCategory.name == data.name)
        )
    )
    if existing.scalar_one_or_none():
        raise_error(400, ERR_CATEGORY_SLUG_OR_NAME_EXISTS)

    # Создание категории
    category = WikiCategory(**data.model_dump())
    db.add(category)
    await db.commit()
    await db.refresh(category)

    return WikiCategoryResponse(
        id=category.id,
        name=category.name,
        slug=category.slug,
        description=category.description,
        icon=category.icon,
        order=category.order,
        created_at=category.created_at,
        updated_at=category.updated_at,
        articles_count=0,
    )


@router.patch("/categories/{category_id}", response_model=WikiCategoryResponse)
async def update_category(
    category_id: int,
    data: WikiCategoryUpdate,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    _current_user: Annotated[User, Depends(get_current_admin_user)],
) -> WikiCategoryResponse:
    """Обновить категорию (только для администраторов)."""
    result = await db.execute(select(WikiCategory).where(WikiCategory.id == category_id))
    category = result.scalar_one_or_none()

    if not category:
        raise_error(404, ERR_CATEGORY_NOT_FOUND)

    # Обновление полей
    update_data = data.model_dump(exclude_unset=True)

    # Проверка уникальности slug если он изменяется
    if "slug" in update_data and update_data["slug"] != category.slug:
        existing = await db.execute(
            select(WikiCategory).where(WikiCategory.slug == update_data["slug"])
        )
        if existing.scalar_one_or_none():
            raise_error(400, ERR_CATEGORY_SLUG_EXISTS)

    # Проверка уникальности name если он изменяется
    if "name" in update_data and update_data["name"] != category.name:
        existing = await db.execute(
            select(WikiCategory).where(WikiCategory.name == update_data["name"])
        )
        if existing.scalar_one_or_none():
            raise_error(400, ERR_CATEGORY_NAME_EXISTS)

    for field, value in update_data.items():
        setattr(category, field, value)

    await db.commit()
    await db.refresh(category)

    # Получаем количество статей
    count_result = await db.execute(
        select(func.count(WikiArticle.id)).where(
            (WikiArticle.category_id == category.id) & (WikiArticle.status == WikiArticleStatus.PUBLISHED)
        )
    )
    articles_count = count_result.scalar_one()

    return WikiCategoryResponse(
        id=category.id,
        name=category.name,
        slug=category.slug,
        description=category.description,
        icon=category.icon,
        order=category.order,
        created_at=category.created_at,
        updated_at=category.updated_at,
        articles_count=articles_count,
    )


@router.delete("/categories/{category_id}")
async def delete_category(
    category_id: int,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    _current_user: Annotated[User, Depends(get_current_admin_user)],
) -> dict:
    """Удалить категорию (только для администраторов)."""
    result = await db.execute(select(WikiCategory).where(WikiCategory.id == category_id))
    category = result.scalar_one_or_none()

    if not category:
        raise_error(404, ERR_CATEGORY_NOT_FOUND)

    await db.delete(category)
    await db.commit()

    return {"message": "Category deleted successfully"}


# ============================================================================
# Wiki Articles
# ============================================================================

@router.get("/articles", response_model=WikiArticleListResponse)
async def list_articles(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    category_slug: str | None = Query(None, description="Filter by category slug"),
    search: str | None = Query(None, description="Search in title, summary, and tags"),
    published_only: bool = Query(True, description="Show only published articles"),
    space: str | None = Query(None, pattern="^(guides|knowledge)$"),
    language: str | None = Query(None, pattern="^(ru|en|zh)$"),
    page: int = Query(1, ge=1, description="Page number"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page"),
    sort: Literal["popular", "recent"] | None = Query(
        None, description="Sort by views or creation date, respectively"
    ),
) -> WikiArticleListResponse:
    """
    Получить список статей с фильтрацией и поиском.

    - **category_slug**: фильтр по категории
    - **search**: поиск по заголовку, краткому описанию и тегам
    - **published_only**: показывать только опубликованные статьи
    """
    if not published_only:
        current_user = await get_current_active_user_optional(request, db)
        if current_user is None or not is_wiki_editor(current_user):
            raise_error(403, ERR_ACCESS_DENIED)

    # Базовый запрос
    query = select(WikiArticle).options(selectinload(WikiArticle.space))

    if space:
        query = query.join(WikiSpace).where(WikiSpace.key == space)
    if language:
        query = query.where(WikiArticle.language == language)

    # Фильтр по категории
    if category_slug:
        category_result = await db.execute(
            select(WikiCategory.id).where(WikiCategory.slug == category_slug)
        )
        category_id = category_result.scalar_one_or_none()
        if not category_id:
            raise_error(404, ERR_CATEGORY_NOT_FOUND)
        query = query.where(WikiArticle.category_id == category_id)

    # Фильтр по публикации
    if published_only:
        query = query.where(WikiArticle.status == WikiArticleStatus.PUBLISHED)

    # Поиск
    if search:
        search_pattern = like_pattern(search)
        # tags это JSON поле, поэтому используем cast для поиска
        query = query.where(
            or_(
                WikiArticle.title.ilike(search_pattern),
                WikiArticle.summary.ilike(search_pattern),
                cast(WikiArticle.tags, String).ilike(search_pattern),
            )
        )

    # Подсчет total
    count_query = select(func.count()).select_from(query.subquery())
    count_result = await db.execute(count_query)
    total = count_result.scalar_one()

    if sort == "popular":
        order_by = (WikiArticle.views.desc(),)
    elif sort == "recent":
        order_by = (WikiArticle.created_at.desc(),)
    else:
        order_by = (WikiArticle.order.asc(), WikiArticle.created_at.desc())

    query = query.order_by(*order_by, WikiArticle.id.asc())
    query = query.offset((page - 1) * page_size).limit(page_size)

    result = await db.execute(query)
    articles = result.scalars().all()

    # Конвертируем статьи в Summary, добавляя published поле из status
    items = []
    for article in articles:
        article_dict = {
            "id": article.id,
            "category_id": article.category_id,
            "space_key": article.space.key,
            "language": article.language,
            "provenance": article.provenance,
            "title": article.title,
            "slug": article.slug,
            "content_key": article.content_key,
            "summary": article.summary,
            "tags": article.tags,
            "author": article.author,
            "published": article.status == WikiArticleStatus.PUBLISHED,
            "views": article.views,
            "order": article.order,
            "created_at": article.created_at,
            "updated_at": article.updated_at,
        }
        items.append(WikiArticleSummary(**article_dict))

    return WikiArticleListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=(total + page_size - 1) // page_size,
    )


@router.get("/articles/{article_slug}", response_model=WikiArticleResponse)
async def get_article(
    article_slug: str,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> WikiArticleResponse:
    """
    Получить статью по slug.

    Админы могут получить любую статью (включая черновики).
    """
    result = await db.execute(
        select(WikiArticle)
        .options(selectinload(WikiArticle.space))
        .where(WikiArticle.slug == article_slug)
    )
    article = result.scalar_one_or_none()

    if not article:
        raise_error(404, ERR_ARTICLE_NOT_FOUND)

    # Проверяем, является ли пользователь админом
    is_admin = False
    try:
        user = await get_current_active_user_optional(request, db)
        if user and user.role == UserRole.ADMIN:
            is_admin = True
    except Exception:
        # Invalid/expired token on a public article — treat as anonymous, but record for diagnosis
        logger.debug("Optional user resolution failed on wiki view", exc_info=True)

    if article.status != WikiArticleStatus.PUBLISHED and not is_admin:
        raise_error(404, ERR_ARTICLE_NOT_PUBLISHED)

    # Получаем имя категории
    category_result = await db.execute(
        select(WikiCategory.name).where(WikiCategory.id == article.category_id)
    )
    category_name = category_result.scalar_one_or_none()

    # The language editions of the material, so the page can name its real
    # translations (hreflang) instead of guessing that every language exists.
    editions_result = await db.execute(
        select(WikiArticle.language, WikiArticle.slug)
        .where(
            WikiArticle.content_key == article.content_key,
            WikiArticle.status == WikiArticleStatus.PUBLISHED,
        )
        .order_by(WikiArticle.language)
    )
    translations = [
        WikiArticleTranslationResponse(
            content_key=article.content_key,
            language=language,
            slug=edition_slug,
        )
        for language, edition_slug in editions_result.all()
    ]

    article_dict = {
        "id": article.id,
        "category_id": article.category_id,
        "space_key": article.space.key,
        "language": article.language,
        "provenance": article.provenance,
        "title": article.title,
        "slug": article.slug,
        "content_key": article.content_key,
        "summary": article.summary,
        "content": article.content,
        "tags": article.tags,
        "author": article.author,
        "published": article.status == WikiArticleStatus.PUBLISHED,
        "views": article.views,
        "order": article.order,
        "created_at": article.created_at,
        "updated_at": article.updated_at,
        "category_name": category_name,
        "translations": translations,
    }

    return WikiArticleResponse(**article_dict)


@router.get(
    "/articles/{article_slug}/translation/{language}",
    response_model=WikiArticleTranslationResponse,
)
async def get_article_translation(
    article_slug: str,
    language: str,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> WikiArticleTranslationResponse:
    """Resolve the published edition of one material in another language."""

    if language not in {"ru", "en", "zh"}:
        raise_error(404, ERR_ARTICLE_NOT_FOUND)
    source_key = (
        await db.execute(
            select(WikiArticle.content_key).where(
                WikiArticle.slug == article_slug,
                WikiArticle.status == WikiArticleStatus.PUBLISHED,
            )
        )
    ).scalar_one_or_none()
    if source_key is None:
        raise_error(404, ERR_ARTICLE_NOT_FOUND)
    translation = (
        await db.execute(
            select(WikiArticle).where(
                WikiArticle.content_key == source_key,
                WikiArticle.language == language,
                WikiArticle.status == WikiArticleStatus.PUBLISHED,
            )
        )
    ).scalar_one_or_none()
    if translation is None:
        raise_error(404, ERR_ARTICLE_NOT_FOUND)
    return WikiArticleTranslationResponse(
        content_key=translation.content_key,
        language=translation.language,
        slug=translation.slug,
    )


@router.post(
    "/articles/{article_slug}/view",
    status_code=status.HTTP_204_NO_CONTENT,
)
@limiter.limit("120/hour")
async def record_article_view(
    article_slug: str,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> Response:
    """Count an explicit client view without mutating the article GET request."""

    result = await db.execute(
        update(WikiArticle)
        .where(
            WikiArticle.slug == article_slug,
            WikiArticle.status == WikiArticleStatus.PUBLISHED,
        )
        .values(views=WikiArticle.views + 1)
    )
    if result.rowcount == 0:
        raise_error(404, ERR_ARTICLE_NOT_FOUND)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/articles", response_model=WikiArticleResponse)
async def create_article(
    data: WikiArticleCreate,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    _current_user: Annotated[User, Depends(get_current_admin_user)],
) -> WikiArticleResponse:
    """Создать новую статью (только для администраторов)."""
    # Проверка существования категории
    category_result = await db.execute(
        select(WikiCategory).where(WikiCategory.id == data.category_id)
    )
    category = category_result.scalar_one_or_none()
    if not category:
        raise_error(404, ERR_CATEGORY_NOT_FOUND)

    # Проверка уникальности slug
    existing = await db.execute(
        select(WikiArticle).where(WikiArticle.slug == data.slug)
    )
    if existing.scalar_one_or_none():
        raise_error(400, ERR_ARTICLE_SLUG_EXISTS)

    revision = await create_article_with_revision(
        db,
        user=_current_user,
        category_id=data.category_id,
        space_key="knowledge",
        language="ru",
        title=data.title,
        slug=data.slug,
        content_key=data.content_key,
        summary=data.summary,
        content=data.content,
        tags=data.tags,
        edit_summary="Created from the Wiki administration interface",
        publish=data.published,
        display_author=data.author,
        order=data.order,
    )
    await db.commit()
    article = revision.article
    await db.refresh(article)

    return WikiArticleResponse(
        id=article.id,
        category_id=article.category_id,
        space_key=article.space.key,
        language=article.language,
        provenance=article.provenance,
        title=article.title,
        slug=article.slug,
        content_key=article.content_key,
        summary=article.summary,
        content=article.content,
        tags=article.tags,
        author=article.author,
        published=article.status == WikiArticleStatus.PUBLISHED,
        views=article.views,
        order=article.order,
        created_at=article.created_at,
        updated_at=article.updated_at,
        category_name=category.name,
    )


@router.patch("/articles/{article_id}", response_model=WikiArticleResponse)
async def update_article(
    article_id: int,
    data: WikiArticleUpdate,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    _current_user: Annotated[User, Depends(get_current_admin_user)],
) -> WikiArticleResponse:
    """Обновить статью (только для администраторов)."""
    result = await db.execute(
        select(WikiArticle)
        .options(selectinload(WikiArticle.space))
        .where(WikiArticle.id == article_id)
    )
    article = result.scalar_one_or_none()

    if not article:
        raise_error(404, ERR_ARTICLE_NOT_FOUND)

    # Обновление полей
    update_data = data.model_dump(exclude_unset=True)

    # Проверка существования новой категории
    if "category_id" in update_data:
        category_result = await db.execute(
            select(WikiCategory).where(WikiCategory.id == update_data["category_id"])
        )
        if not category_result.scalar_one_or_none():
            raise_error(404, ERR_CATEGORY_NOT_FOUND)

    # Проверка уникальности slug если он изменяется
    if "slug" in update_data and update_data["slug"] != article.slug:
        existing = await db.execute(
            select(WikiArticle).where(WikiArticle.slug == update_data["slug"])
        )
        if existing.scalar_one_or_none():
            raise_error(400, ERR_ARTICLE_SLUG_EXISTS)

    if "content_key" in update_data and update_data["content_key"] != article.content_key:
        existing = await db.execute(
            select(WikiArticle.id).where(
                WikiArticle.content_key == update_data["content_key"],
                WikiArticle.language == article.language,
                WikiArticle.id != article.id,
            )
        )
        if existing.scalar_one_or_none() is not None:
            raise_error(409, ERR_WIKI_CONTENT_KEY_EXISTS)

    content_fields = {"title", "summary", "content", "tags", "published"}
    if content_fields.intersection(update_data):
        await publish_editorial_snapshot(
            db,
            article=article,
            actor_id=_current_user.id,
            title=update_data.pop("title", article.title),
            summary=update_data.pop("summary", article.summary),
            content=update_data.pop("content", article.content),
            tags=update_data.pop("tags", article.tags),
            publish=update_data.pop("published", article.published),
            edit_summary="Updated from the Wiki administration interface",
        )

    # Metadata is not revision content, but remains part of the article identity.
    for field, value in update_data.items():
        setattr(article, field, value)

    # Обновляем updated_by_id
    article.updated_by_id = _current_user.id

    await db.commit()
    await db.refresh(article)

    # Получаем имя категории
    category_result = await db.execute(
        select(WikiCategory.name).where(WikiCategory.id == article.category_id)
    )
    category_name = category_result.scalar_one_or_none()

    return WikiArticleResponse(
        id=article.id,
        category_id=article.category_id,
        space_key=article.space.key,
        language=article.language,
        provenance=article.provenance,
        title=article.title,
        slug=article.slug,
        content_key=article.content_key,
        summary=article.summary,
        content=article.content,
        tags=article.tags,
        author=article.author,
        published=article.status == WikiArticleStatus.PUBLISHED,
        views=article.views,
        order=article.order,
        created_at=article.created_at,
        updated_at=article.updated_at,
        category_name=category_name,
    )


@router.delete("/articles/{article_id}")
async def delete_article(
    article_id: int,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    _current_user: Annotated[User, Depends(get_current_admin_user)],
) -> dict:
    """Удалить статью (только для администраторов)."""
    result = await db.execute(select(WikiArticle).where(WikiArticle.id == article_id))
    article = result.scalar_one_or_none()

    if not article:
        raise_error(404, ERR_ARTICLE_NOT_FOUND)

    await db.delete(article)
    await db.commit()

    return {"message": "Article deleted successfully"}


# ============================================================================
# Search
# ============================================================================

@router.get("/search", response_model=WikiArticleListResponse)
async def search_articles(
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    q: str = Query(..., min_length=2, description="Search query"),
    space: str | None = Query(None, pattern="^(guides|knowledge)$"),
    language: str | None = Query(None, pattern="^(ru|en|zh)$"),
    page: int = Query(1, ge=1, description="Page number"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page"),
) -> WikiArticleListResponse:
    """
    Полнотекстовый поиск по статьям.

    Ищет в заголовке, summary, content и тегах.
    """
    search_pattern = like_pattern(q)

    # tags это JSON поле, поэтому используем cast для поиска
    query = select(WikiArticle).options(selectinload(WikiArticle.space)).where(
        WikiArticle.status == WikiArticleStatus.PUBLISHED,
        or_(
            WikiArticle.title.ilike(search_pattern),
            WikiArticle.summary.ilike(search_pattern),
            WikiArticle.content.ilike(search_pattern),
            cast(WikiArticle.tags, String).ilike(search_pattern),
        )
    )
    if space:
        query = query.join(WikiSpace).where(WikiSpace.key == space)
    if language:
        query = query.where(WikiArticle.language == language)

    # Подсчет total
    count_query = select(func.count()).select_from(query.subquery())
    count_result = await db.execute(count_query)
    total = count_result.scalar_one()

    query = (
        query
        .order_by(WikiArticle.created_at.desc(), WikiArticle.id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )

    result = await db.execute(query)
    articles = result.scalars().all()

    # Конвертируем статьи в Summary, добавляя published поле из status
    items = []
    for article in articles:
        article_dict = {
            "id": article.id,
            "category_id": article.category_id,
            "space_key": article.space.key,
            "language": article.language,
            "provenance": article.provenance,
            "title": article.title,
            "slug": article.slug,
            "content_key": article.content_key,
            "summary": article.summary,
            "tags": article.tags,
            "author": article.author,
            "published": article.status == WikiArticleStatus.PUBLISHED,
            "views": article.views,
            "order": article.order,
            "created_at": article.created_at,
            "updated_at": article.updated_at,
        }
        items.append(WikiArticleSummary(**article_dict))

    return WikiArticleListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=(total + page_size - 1) // page_size,
    )


# ============================================================================
# Wiki Feedback (Helpful marks and comments)
# ============================================================================

def _get_anonymous_id(request: Request) -> str:
    """Generate anonymous ID from IP and User-Agent for rate limiting."""
    ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent", "")
    raw = f"{ip}:{user_agent}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


@router.get("/articles/{article_slug}/feedback/stats", response_model=WikiFeedbackStats)
async def get_article_feedback_stats(
    article_slug: str,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    current_user: Annotated[Optional[User], Depends(get_current_active_user_optional)] = None,
) -> WikiFeedbackStats:
    """
    Получить статистику обратной связи для статьи.

    Возвращает количество лайков, отзывов и информацию о том,
    отметил ли текущий пользователь статью как полезную.
    """
    # Проверяем что статья существует
    result = await db.execute(
        select(WikiArticle.id).where(
            WikiArticle.slug == article_slug,
            WikiArticle.status == WikiArticleStatus.PUBLISHED,
        )
    )
    article_id = result.scalar_one_or_none()
    if not article_id:
        raise_error(404, ERR_ARTICLE_NOT_FOUND)

    # Считаем helpful marks
    helpful_result = await db.execute(
        select(func.count(WikiArticleFeedback.id)).where(
            WikiArticleFeedback.article_id == article_id,
            WikiArticleFeedback.feedback_type == WikiFeedbackType.HELPFUL,
        )
    )
    helpful_count = helpful_result.scalar_one()

    # Считаем feedback comments
    feedback_result = await db.execute(
        select(func.count(WikiArticleFeedback.id)).where(
            WikiArticleFeedback.article_id == article_id,
            WikiArticleFeedback.feedback_type == WikiFeedbackType.FEEDBACK,
        )
    )
    feedback_count = feedback_result.scalar_one()

    # Проверяем, отметил ли текущий пользователь как полезное
    user_marked_helpful = False
    if current_user:
        user_helpful_result = await db.execute(
            select(WikiArticleFeedback.id).where(
                WikiArticleFeedback.article_id == article_id,
                WikiArticleFeedback.user_id == current_user.id,
                WikiArticleFeedback.feedback_type == WikiFeedbackType.HELPFUL,
            )
        )
        user_marked_helpful = user_helpful_result.scalar_one_or_none() is not None
    else:
        # Для анонимов проверяем по anonymous_id
        anonymous_id = _get_anonymous_id(request)
        anon_helpful_result = await db.execute(
            select(WikiArticleFeedback.id).where(
                WikiArticleFeedback.article_id == article_id,
                WikiArticleFeedback.anonymous_id == anonymous_id,
                WikiArticleFeedback.feedback_type == WikiFeedbackType.HELPFUL,
            )
        )
        user_marked_helpful = anon_helpful_result.scalar_one_or_none() is not None

    return WikiFeedbackStats(
        helpful_count=helpful_count,
        feedback_count=feedback_count,
        user_marked_helpful=user_marked_helpful,
    )


@router.post("/articles/{article_slug}/feedback", response_model=WikiFeedbackResponse)
async def create_article_feedback(
    article_slug: str,
    data: WikiFeedbackCreate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    current_user: Annotated[Optional[User], Depends(get_current_active_user_optional)] = None,
) -> WikiFeedbackResponse:
    """
    Отметить статью как полезную.

    - **helpful**: Отметить статью как полезную (доступно всем, включая анонимов)

    Для текстовых отзывов используйте общий API /feedback/ с source='wiki_article'.
    """
    # Текстовые отзывы теперь идут через общий Feedback API
    if data.feedback_type == "feedback":
        raise_error(400, ERR_WIKI_USE_FEEDBACK)

    # Проверяем что статья существует
    result = await db.execute(
        select(WikiArticle.id).where(
            WikiArticle.slug == article_slug,
            WikiArticle.status == WikiArticleStatus.PUBLISHED,
        )
    )
    article_id = result.scalar_one_or_none()
    if not article_id:
        raise_error(404, ERR_ARTICLE_NOT_FOUND)

    # Генерируем anonymous_id для анонимов
    anonymous_id = None if current_user else _get_anonymous_id(request)

    # Проверяем уникальность для авторизованных пользователей
    if current_user:
        existing = await db.execute(
            select(WikiArticleFeedback).where(
                WikiArticleFeedback.article_id == article_id,
                WikiArticleFeedback.user_id == current_user.id,
                WikiArticleFeedback.feedback_type == WikiFeedbackType(data.feedback_type),
            )
        )
        if existing.scalar_one_or_none():
            if data.feedback_type == "helpful":
                raise_error(400, ERR_ALREADY_HELPFUL)
            else:
                raise_error(400, ERR_ALREADY_FEEDBACK)
    else:
        # Для анонимов проверяем по anonymous_id (только для helpful)
        existing = await db.execute(
            select(WikiArticleFeedback).where(
                WikiArticleFeedback.article_id == article_id,
                WikiArticleFeedback.anonymous_id == anonymous_id,
                WikiArticleFeedback.feedback_type == WikiFeedbackType.HELPFUL,
            )
        )
        if existing.scalar_one_or_none():
            raise_error(400, ERR_ALREADY_HELPFUL)

    # Создаем feedback
    feedback = WikiArticleFeedback(
        article_id=article_id,
        user_id=current_user.id if current_user else None,
        feedback_type=WikiFeedbackType(data.feedback_type),
        comment=data.comment,
        anonymous_id=anonymous_id,
    )
    db.add(feedback)
    await db.commit()
    await db.refresh(feedback)

    return WikiFeedbackResponse(
        id=feedback.id,
        article_id=feedback.article_id,
        user_id=feedback.user_id,
        feedback_type=feedback.feedback_type.value,
        comment=feedback.comment,
        created_at=feedback.created_at,
        username=current_user.username if current_user else None,
    )


@router.delete("/articles/{article_slug}/feedback/helpful")
async def remove_helpful_mark(
    article_slug: str,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    current_user: Annotated[Optional[User], Depends(get_current_active_user_optional)] = None,
) -> dict:
    """
    Убрать отметку "Полезно" со статьи.

    Доступно и для авторизованных пользователей, и для анонимов.
    """
    # Проверяем что статья существует
    result = await db.execute(
        select(WikiArticle.id).where(
            WikiArticle.slug == article_slug,
            WikiArticle.status == WikiArticleStatus.PUBLISHED,
        )
    )
    article_id = result.scalar_one_or_none()
    if not article_id:
        raise_error(404, ERR_ARTICLE_NOT_FOUND)

    # Ищем feedback для удаления
    if current_user:
        feedback_result = await db.execute(
            select(WikiArticleFeedback).where(
                WikiArticleFeedback.article_id == article_id,
                WikiArticleFeedback.user_id == current_user.id,
                WikiArticleFeedback.feedback_type == WikiFeedbackType.HELPFUL,
            )
        )
    else:
        anonymous_id = _get_anonymous_id(request)
        feedback_result = await db.execute(
            select(WikiArticleFeedback).where(
                WikiArticleFeedback.article_id == article_id,
                WikiArticleFeedback.anonymous_id == anonymous_id,
                WikiArticleFeedback.feedback_type == WikiFeedbackType.HELPFUL,
            )
        )

    feedback = feedback_result.scalar_one_or_none()
    if not feedback:
        raise_error(404, ERR_HELPFUL_MARK_NOT_FOUND)

    await db.delete(feedback)
    await db.commit()

    return {"message": "Helpful mark removed successfully"}


@router.get("/articles/{article_slug}/feedback", response_model=list[WikiFeedbackResponse])
async def list_article_feedback(
    article_slug: str,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    page: int = Query(1, ge=1, description="Page number"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page"),
) -> list[WikiFeedbackResponse]:
    """
    Получить список отзывов (feedback) для статьи.

    Возвращает только отзывы с комментариями (не helpful marks).
    """
    # Проверяем что статья существует
    result = await db.execute(
        select(WikiArticle.id).where(
            WikiArticle.slug == article_slug,
            WikiArticle.status == WikiArticleStatus.PUBLISHED,
        )
    )
    article_id = result.scalar_one_or_none()
    if not article_id:
        raise_error(404, ERR_ARTICLE_NOT_FOUND)

    # Получаем feedback с join на users для username
    from app.models.user import User as UserModel

    query = (
        select(WikiArticleFeedback, UserModel.username)
        .outerjoin(UserModel, WikiArticleFeedback.user_id == UserModel.id)
        .where(
            WikiArticleFeedback.article_id == article_id,
            WikiArticleFeedback.feedback_type == WikiFeedbackType.FEEDBACK,
        )
        .order_by(WikiArticleFeedback.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )

    result = await db.execute(query)
    rows = result.all()

    return [
        WikiFeedbackResponse(
            id=feedback.id,
            article_id=feedback.article_id,
            user_id=feedback.user_id,
            feedback_type=feedback.feedback_type.value,
            comment=feedback.comment,
            created_at=feedback.created_at,
            username=username,
        )
        for feedback, username in rows
    ]
