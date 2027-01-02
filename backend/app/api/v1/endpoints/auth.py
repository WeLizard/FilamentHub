"""Authentication endpoints."""

import asyncio
import logging
import math
import secrets
from datetime import datetime, timezone
from typing import Annotated, Literal, NoReturn
from urllib.parse import urlencode, urlparse

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Body,
    Depends,
    File,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.dependencies import (
    get_current_active_user,
    get_current_user_for_legal_onboarding,
    is_token_revoked,
    require_preset_read,
)
from app.core.i18n import resolve_language
from app.core.password_hashing import check_password, hash_password
from app.core.security import (
    create_plugin_token,
    create_session_access_token,
    decode_access_token,
    decode_email_change_token,
    decode_email_verification_token,
    decode_password_reset_token,
    decode_refresh_token,
    generate_email_change_token,
    generate_email_verification_token,
    password_hash_is_outdated,
    token_auth_version_matches,
    token_fingerprint,
)
from app.core.utils import normalize_email
from app.db.session import get_db
from app.models.admin_action_confirmation import AdminConfirmationAction
from app.models.audit_event import AuditAction, AuditReason
from app.models.brand import Brand
from app.models.calculator_profile import UserCalculatorProfile
from app.models.preset import Preset
from app.models.revoked_token import RevokedToken
from app.models.user import User, UserRole
from app.models.user_saved_preset import UserSavedPreset
from app.schemas.account_email_change import (
    AccountEmailChangeChallengeRequest,
    AccountEmailChangeChallengeResponse,
)
from app.schemas.preset import PresetListResponse, PresetResponse
from app.schemas.session import (
    AccountSessionListResponse,
    AccountSessionRevokeResponse,
    OtherSessionsRevokeResponse,
)
from app.schemas.user import (
    AccessibleBrandResponse,
    AccountDeleteRequest,
    AccountDeletionStats,
    ActiveBrandUpdate,
    AuthMethodsResponse,
    ConfirmEmailChangeResponse,
    EmailChangeResponse,
    ForgotPasswordRequest,
    ForgotPasswordResponse,
    LegalAcceptanceRequest,
    LegalDocumentResponse,
    LegalRequirementsResponse,
    LoginRequest,
    LogoutRequest,
    OAuthCallbackRequest,
    OAuthUrlResponse,
    PluginOAuthFlowAuthorizeResponse,
    PluginOAuthFlowCompleteRequest,
    PluginOAuthFlowCreateRequest,
    PluginOAuthFlowCreateResponse,
    PluginOAuthFlowFailureRequest,
    PluginOAuthFlowPollRequest,
    PluginOAuthFlowPollResponse,
    PluginOAuthFlowStatusResponse,
    PluginSessionTokenResponse,
    RefreshTokenRequest,
    RefreshTokenResponse,
    RegisterRequest,
    ResetPasswordRequest,
    ResetPasswordResponse,
    Token,
    UserEmailUpdate,
    UserPasswordUpdate,
    UserPreferencesResponse,
    UserPreferencesUpdate,
    UserResponse,
    UserSettingsUpdate,
    UserUpdate,
    UserUsernameUpdate,
)
from app.services.account_auth_service import (
    InvalidPasswordResetError,
    issue_password_reset_grant,
    lock_user_auth_state,
    replace_password_and_revoke_auth,
    reset_password_with_grant,
    revoke_all_account_auth,
    token_data_for_user,
)
from app.services.account_email_change_service import (
    consume_account_email_change_link,
    consume_account_email_change_proof,
    invalidate_account_email_change_confirmations,
    issue_account_email_change_challenge,
    mark_account_email_change_link_delivered,
)
from app.services.account_session_service import (
    list_account_sessions,
    revoke_account_session,
    revoke_other_account_sessions,
)
from app.services.admin_confirmation_service import (
    consume_admin_confirmation,
    consume_admin_email_change_link,
    invalidate_admin_confirmations,
)
from app.services.audit_service import record_audit_event
from app.services.brand_invite_registration import claim_registration_email
from app.services.calculator_defaults_service import (
    calculator_profile_default_values,
    starting_defaults_for_user,
)
from app.services.email_service import (
    send_email_change_completed,
    send_email_change_email,
    send_email_verification_email,
    send_password_reset_email,
)
from app.services.email_validator import validate_email_domain
from app.services.legal_acceptance_service import (
    current_legal_requirements,
    record_current_legal_acceptance,
    required_current_legal_acceptances,
    requires_current_legal_acceptance,
)
from app.services.legal_document_service import (
    LegalContentError,
    LegalDocumentType,
    LegalPack,
    get_legal_document,
    normalize_legal_pack,
    resolve_legal_pack,
)
from app.services.orcaslicer_exporter import ORCA_FILAMENT_EXPORT_REVISION
from app.services.organization_access import can_select_active_workspace, list_accessible_brands
from app.services.password_attempt_guard import (
    remember_familiar_address,
    require_password_confirmation_attempt,
    require_sign_in_attempt,
)
from app.services.plugin_oauth_handoff_service import (
    POLL_INTERVAL_SECONDS,
    PluginOAuthHandoffConflict,
    PluginOAuthHandoffError,
    PluginOAuthHandoffExpired,
    PluginOAuthHandoffNotFound,
    PluginOAuthHandoffUnavailable,
    authorize_flow,
    bind_oauth_state,
    create_flow,
    fail_flow,
    poll_flow,
)
from app.services.printer_economics_service import (
    clear_incompatible_account_money,
    lock_account_economics_profile,
    platform_default_economics_sources,
    update_account_economics_sources,
)
from app.services.provisional_account_service import sweep_abandoned_provisional_accounts
from app.services.refresh_session_service import (
    InvalidRefreshSessionError,
    issue_refresh_session,
    revoke_refresh_session,
    rotate_refresh_session,
)
from app.services.request_region_service import (
    AccessRegion,
    get_request_client_ip,
    resolve_access_region,
    resolve_request_country_code,
)
from app.services.text_moderation import PublicTextGuard

router = APIRouter(prefix="/auth", tags=["auth"])
logger = logging.getLogger(__name__)

# Импортируем limiter из core
from app.core.errors import (
    ERR_ACCESS_DENIED,
    ERR_ACCOUNT_INACTIVE,
    ERR_ADMIN_CONFIRMATION_DELIVERY_FAILED,
    ERR_BRAND_NOT_FOUND,
    ERR_DEVICE_NOT_FOUND,
    ERR_EMAIL_CHANGE_DELIVERY_FAILED,
    ERR_EMAIL_CHANGE_INVALID,
    ERR_EMAIL_EXISTS,
    ERR_EMAIL_MISMATCH,
    ERR_INVALID_REFRESH_TOKEN,
    ERR_INVALID_RESET_TOKEN,
    ERR_INVALID_VERIFICATION_TOKEN,
    ERR_LEGAL_ACCEPTANCE_REQUIRED,
    ERR_LEGAL_DOCUMENT_VERSION_MISMATCH,
    ERR_OAUTH_EMAIL_MISSING,
    ERR_OAUTH_EMAIL_TAKEN,
    ERR_OAUTH_EMAIL_UNVERIFIED,
    ERR_OAUTH_FAILED,
    ERR_OAUTH_INVALID_PROVIDER,
    ERR_OAUTH_INVALID_STATE,
    ERR_OAUTH_PROVIDER_NOT_AVAILABLE,
    ERR_OAUTH_PROVIDER_NOT_CONFIGURED,
    ERR_PASSWORD_HASH_ERROR,
    ERR_PLUGIN_OAUTH_FLOW_CONFLICT,
    ERR_PLUGIN_OAUTH_FLOW_EXPIRED,
    ERR_PLUGIN_OAUTH_FLOW_FAILED,
    ERR_PLUGIN_OAUTH_FLOW_INVALID,
    ERR_PLUGIN_OAUTH_FLOW_UNAVAILABLE,
    ERR_PRINTER_NOT_FOUND,
    ERR_PRINTER_PROFILE_NOT_FOUND,
    ERR_RECAPTCHA_FAILED,
    ERR_RESPONSE_ERROR,
    ERR_USER_CREATE_ERROR,
    ERR_USER_NOT_FOUND,
    ERR_USERNAME_EXISTS,
    ERR_WRONG_PASSWORD,
    raise_error,
)
from app.core.limiter import limiter


def _validate_legal_document_versions(
    *,
    legal_pack: LegalPack,
    terms_version: str,
    personal_data_consent_version: str,
    privacy_policy_version: str,
) -> None:
    requirements = current_legal_requirements(legal_pack)
    if (
        terms_version != requirements["terms_version"]
        or personal_data_consent_version != requirements["personal_data_consent_version"]
        or privacy_policy_version != requirements["privacy_policy_version"]
    ):
        raise_error(
            status.HTTP_409_CONFLICT,
            ERR_LEGAL_DOCUMENT_VERSION_MISMATCH,
        )


def _extract_expiry(payload: dict | None) -> datetime | None:
    """Convert JWT exp claim to timezone-aware datetime."""
    if not payload:
        return None

    exp = payload.get("exp")
    if exp is None:
        return None

    try:
        exp_timestamp = int(exp)
    except (TypeError, ValueError):
        return None

    return datetime.fromtimestamp(exp_timestamp, tz=timezone.utc)


async def _revoke_token_if_valid(
    token: str,
    payload: dict | None,
    db: AsyncSession,
) -> None:
    """Store token fingerprint in revoked_tokens when token payload is valid."""
    expires_at = _extract_expiry(payload)
    if not expires_at:
        return

    fingerprint = token_fingerprint(token)
    existing = await db.execute(select(RevokedToken.id).where(RevokedToken.jti == fingerprint))
    if existing.scalar_one_or_none():
        return

    db.add(RevokedToken(jti=fingerprint, expires_at=expires_at))


def _cookie_auth_enabled() -> bool:
    return settings.AUTH_WEB_MODE in {"cookie", "dual"}


def _cookie_common_kwargs() -> dict:
    return {
        "path": settings.AUTH_COOKIE_PATH,
        "domain": settings.AUTH_COOKIE_DOMAIN,
        "secure": settings.AUTH_COOKIE_SECURE,
        "samesite": settings.AUTH_COOKIE_SAMESITE,
    }


def _set_auth_cookies(response: Response, access_token: str, refresh_token: str) -> None:
    common = _cookie_common_kwargs()
    # The endpoint already validated this server-issued token. Decode its
    # signed expiry without re-rejecting it if the last second elapsed during
    # the database rotation; in that case Max-Age=0 is the correct cookie.
    refresh_expires_at = _extract_expiry(
        decode_refresh_token(refresh_token, verify_expiry=False)
    )
    if refresh_expires_at is None:
        raise ValueError("Cannot set an invalid refresh-token cookie")
    refresh_max_age = max(
        0,
        math.ceil((refresh_expires_at - datetime.now(timezone.utc)).total_seconds()),
    )
    response.set_cookie(
        key=settings.AUTH_ACCESS_COOKIE_NAME,
        value=access_token,
        httponly=True,
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        **common,
    )
    response.set_cookie(
        key=settings.AUTH_REFRESH_COOKIE_NAME,
        value=refresh_token,
        httponly=True,
        max_age=refresh_max_age,
        **common,
    )
    response.set_cookie(
        key=settings.AUTH_CSRF_COOKIE_NAME,
        value=secrets.token_urlsafe(32),
        httponly=False,
        max_age=refresh_max_age,
        **common,
    )


def _clear_auth_cookies(response: Response) -> None:
    common = _cookie_common_kwargs()
    response.delete_cookie(settings.AUTH_ACCESS_COOKIE_NAME, **common)
    response.delete_cookie(settings.AUTH_REFRESH_COOKIE_NAME, **common)
    response.delete_cookie(settings.AUTH_CSRF_COOKIE_NAME, **common)


@router.get("/legal-requirements", response_model=LegalRequirementsResponse)
async def get_legal_requirements(
    request: Request,
    response: Response,
    pack: Literal["ru", "eu", "intl"] | None = Query(default=None),
) -> LegalRequirementsResponse:
    """Return the current public legal document versions and routes."""
    selected_pack = normalize_legal_pack(pack) if pack else resolve_legal_pack(request)
    response.headers["Cache-Control"] = "private, no-store"
    return LegalRequirementsResponse(**current_legal_requirements(selected_pack))


@router.get("/reader-country")
async def get_reader_country(request: Request, response: Response) -> dict[str, str | None]:
    """The country this request appears to come from, for a reader with no account.

    A public page uses it to show a brand's local links first. It is a guess the
    reader can change on the page, never a stored choice, and it must not be
    cached: the answer belongs to one connection.
    """
    response.headers["Cache-Control"] = "private, no-store"
    return {"country": resolve_request_country_code(request)}


@router.get(
    "/legal-documents/{document_type}",
    response_model=LegalDocumentResponse,
)
async def read_legal_document(
    document_type: Literal["terms", "personal_data_consent", "privacy_policy"],
    request: Request,
    response: Response,
    language: str = Query(default="en", pattern=r"^[A-Za-z-]{2,16}$"),
    pack: Literal["ru", "eu", "intl"] | None = Query(default=None),
    edition: str | None = Query(default=None, min_length=1, max_length=64),
) -> LegalDocumentResponse:
    """Return one public Markdown document from the selected immutable edition."""
    selected_pack = normalize_legal_pack(pack) if pack else resolve_legal_pack(request)
    try:
        normalized_pack, selected_edition, document = get_legal_document(
            pack=selected_pack,
            document_type=document_type,
            language=language,
            edition_id=edition,
        )
    except LegalContentError:
        logger.warning("Legal document request could not be resolved", exc_info=True)
        raise_error(status.HTTP_503_SERVICE_UNAVAILABLE, ERR_RESPONSE_ERROR)

    response.headers["Cache-Control"] = (
        "public, max-age=31536000, immutable"
        if edition is not None
        else "public, max-age=60, must-revalidate"
    )
    return LegalDocumentResponse(
        legal_pack=normalized_pack.value,
        edition_id=selected_edition.edition_id,
        document_type=document.document_type.value,
        language=document.language,
        title=document.title,
        revision_label=document.revision_label,
        markdown=document.markdown,
    )


@router.post("/legal-acceptance", response_model=UserResponse)
async def accept_legal_documents(
    data: LegalAcceptanceRequest,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user_for_legal_onboarding)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> UserResponse:
    """Record separate acceptance of the current mandatory documents."""
    expected_pack = (
        normalize_legal_pack(current_user.legal_document_pack)
        if current_user.legal_document_pack
        else resolve_legal_pack(request)
    )
    if data.legal_pack and normalize_legal_pack(data.legal_pack) != expected_pack:
        raise_error(status.HTTP_409_CONFLICT, ERR_LEGAL_DOCUMENT_VERSION_MISMATCH)
    _validate_legal_document_versions(
        legal_pack=expected_pack,
        terms_version=data.terms_version,
        personal_data_consent_version=data.personal_data_consent_version,
        privacy_policy_version=data.privacy_policy_version,
    )
    required_documents = set(required_current_legal_acceptances(current_user))
    if (LegalDocumentType.TERMS in required_documents and data.terms_accepted is not True) or (
        LegalDocumentType.PERSONAL_DATA_CONSENT in required_documents
        and data.personal_data_consent is not True
    ):
        raise_error(status.HTTP_403_FORBIDDEN, ERR_LEGAL_ACCEPTANCE_REQUIRED)
    await record_current_legal_acceptance(
        db=db,
        user=current_user,
        language=data.legal_language,
        source="onboarding",
        legal_pack=expected_pack,
        accepted_document_types=required_documents,
    )
    await db.commit()
    await db.refresh(current_user)
    return UserResponse.model_validate(current_user)


@router.post("/register", response_model=Token, status_code=status.HTTP_201_CREATED)
@limiter.limit("3/minute")  # Rate limiting: 3 попытки в минуту
async def register(
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
    data: RegisterRequest,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> Token:
    """Регистрация нового пользователя.

    Отдаёт сессию сразу: пароль уже проверен тем, что его только что задали, и
    отдельный вход следом заставлял бы сервер второй раз считать самую дорогую
    операцию во всём сервисе.
    """

    import logging

    logger = logging.getLogger(__name__)

    legal_pack = resolve_legal_pack(request)
    if data.legal_pack and normalize_legal_pack(data.legal_pack) != legal_pack:
        raise_error(status.HTTP_409_CONFLICT, ERR_LEGAL_DOCUMENT_VERSION_MISMATCH)
    _validate_legal_document_versions(
        legal_pack=legal_pack,
        terms_version=data.terms_version,
        personal_data_consent_version=data.personal_data_consent_version,
        privacy_policy_version=data.privacy_policy_version,
    )

    # Проверка домена email: опечатки + DNS MX/A
    domain_error = await validate_email_domain(data.email)
    if domain_error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=domain_error,  # already {"code": ..., "params": ...} from validator
        )

    # reCAPTCHA v3 verification (international requests only in Phase 1).
    from app.core.utils import verify_recaptcha

    access_region = resolve_access_region(request)
    client_ip = get_request_client_ip(request)
    remote_ip = str(client_ip) if client_ip is not None else None

    if registration_captcha_provider(access_region) == "recaptcha":
        if not await verify_recaptcha(data.recaptcha_token or "", remote_ip=remote_ip):
            raise_error(status.HTTP_400_BAD_REQUEST, ERR_RECAPTCHA_FAILED)

    # Проверка существования email
    normalized_email = normalize_email(data.email)
    result = await db.execute(select(User).where(func.lower(User.email) == normalized_email))
    existing_user = result.scalar_one_or_none()
    if existing_user:
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_EMAIL_EXISTS)

    # Проверка существования username
    result = await db.execute(
        select(User).where(func.lower(User.username) == data.username.lower())
    )
    existing_user = result.scalar_one_or_none()
    if existing_user:
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_USERNAME_EXISTS)

    text_guard = PublicTextGuard(db)
    await text_guard.check(data.username, "username")

    if data.full_name:
        await text_guard.check(data.full_name, "full_name")

    # Роль всегда "user" при регистрации - роль "brand" присваивается только после верификации email
    # если email совпадает с доменом существующего верифицированного бренда
    user_role = UserRole.USER

    # Хеширование пароля
    try:
        password_hash = await hash_password(data.password)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error hashing password: {str(e)}", exc_info=True)
        raise_error(status.HTTP_500_INTERNAL_SERVER_ERROR, ERR_PASSWORD_HASH_ERROR)

    # Confirm the mailbox only. Membership still requires accepting the invitation.
    invited_email_verified = False
    if data.brand_invite_token is not None:
        invited_email_verified = await claim_registration_email(
            db, data.brand_invite_token.get_secret_value(), normalized_email
        )

    # Создание пользователя
    user = User(
        email=data.email,
        username=data.username,
        password_hash=password_hash,
        role=user_role,
        brand_id=None,  # Привязка к бренду происходит только после верификации email
        full_name=data.full_name if data.full_name else None,
        active=True,
        email_verified=invited_email_verified,
        # A starting point for prices and local catalogue data, not a claim about
        # where the person is: it is shown in settings and theirs to correct.
        country=resolve_request_country_code(request),
        last_login=datetime.now(timezone.utc),
    )

    try:
        db.add(user)
        await db.flush()
        await text_guard.flag("user", user.id, author_user_id=user.id)
        await record_current_legal_acceptance(
            db=db,
            user=user,
            language=data.legal_language,
            source="registration",
            legal_pack=legal_pack,
        )
        token_data = token_data_for_user(user)
        refresh_token = await issue_refresh_session(
            db,
            user_id=user.id,
            token_data=token_data,
            user_agent=request.headers.get("user-agent", ""),
        )
        access_token = create_session_access_token(token_data, refresh_token)
        await db.commit()
        await db.refresh(user)
        # Trial is opt-in: the user starts it explicitly via POST /calculator/start-trial,
        # so it never counts down silently before they know it exists.
        logger.info("User registered successfully: user_id=%d", user.id)
        if not user.email_verified:
            background_tasks.add_task(
                _send_verification_letter,
                user_id=user.id,
                email=user.email,
                language=data.legal_language,
                accepted_language=user.legal_acceptance_language,
            )
    except Exception as e:
        await db.rollback()
        logger.error(f"Error creating user: {str(e)}", exc_info=True)
        # Если это ошибка уникальности (например, если пользователь создался между проверками)
        error_str = str(e).lower()
        if "unique" in error_str or "duplicate" in error_str:
            if "email" in error_str:
                raise_error(status.HTTP_400_BAD_REQUEST, ERR_EMAIL_EXISTS)
            elif "username" in error_str:
                raise_error(status.HTTP_400_BAD_REQUEST, ERR_USERNAME_EXISTS)
        raise_error(status.HTTP_500_INTERNAL_SERVER_ERROR, ERR_USER_CREATE_ERROR)

    try:
        if _cookie_auth_enabled():
            _set_auth_cookies(response, access_token, refresh_token)

        return Token(
            access_token=access_token,
            refresh_token=refresh_token,
            legal_onboarding_required=requires_current_legal_acceptance(user),
        )
    except Exception as e:
        logger.error(f"Error serializing user response: {str(e)}", exc_info=True)
        raise_error(status.HTTP_500_INTERNAL_SERVER_ERROR, ERR_RESPONSE_ERROR)


def _send_verification_letter(
    *,
    user_id: int,
    email: str,
    language: str | None,
    accepted_language: str | None,
) -> None:
    """Ask the address owner to confirm — and give them a way to disown the account.

    Failure to send never fails the caller: the account is usable unconfirmed and
    the letter can be requested again.
    """
    token = generate_email_verification_token(user_id, email)
    verify_url = f"{settings.BASE_URL}/verify-email?token={token}"
    try:
        send_email_verification_email(
            to=email,
            verify_url=verify_url,
            reject_url=f"{verify_url}&action=reject",
            language=resolve_language(language, accepted_language),
        )
    except Exception:
        logger.warning("Verification letter not sent: user_id=%d", user_id, exc_info=True)


def _send_password_reset_letter(
    *,
    user_id: int,
    email: str,
    reset_url: str,
    language: str,
) -> None:
    try:
        sent = send_password_reset_email(to=email, reset_url=reset_url, language=language)
    except Exception:
        logger.warning("Password reset letter not sent: user_id=%d", user_id, exc_info=True)
        return
    if not sent:
        logger.warning("Password reset email delivery failed: user_id=%d", user_id)


@router.post("/resend-verification", response_model=EmailChangeResponse)
@limiter.limit("3/hour")
async def resend_verification(
    request: Request,
    background_tasks: BackgroundTasks,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> EmailChangeResponse:
    """Send the confirmation letter again."""
    if not current_user.email_verified:
        background_tasks.add_task(
            _send_verification_letter,
            user_id=current_user.id,
            email=current_user.email,
            language=None,
            accepted_language=current_user.legal_acceptance_language,
        )
    return EmailChangeResponse()


@router.post("/reject-registration", response_model=ResetPasswordResponse)
@limiter.limit("10/hour")
async def reject_registration(
    request: Request,
    token: Annotated[str, Query(...)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> ResetPasswordResponse:
    """Remove an account someone opened on an address that is not theirs.

    Only the mailbox owner holds this token, and it works only while the address
    is still unconfirmed — so it can never remove an account in real use.
    """
    payload = decode_email_verification_token(token)
    if not payload:
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_INVALID_VERIFICATION_TOKEN)

    user = await db.scalar(select(User).where(User.id == int(payload.get("user_id", 0))))
    if user is None or normalize_email(user.email) != normalize_email(
        str(payload.get("email", ""))
    ):
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_INVALID_VERIFICATION_TOKEN)
    if user.email_verified:
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_INVALID_VERIFICATION_TOKEN)

    logger.info("Registration disowned by the address owner: user_id=%d", user.id)
    from app.services.account_deletion import delete_user_account

    await delete_user_account(
        user=user,
        delete_reviews=True,
        release_brand_representation=True,
        db=db,
    )
    return ResetPasswordResponse()


@router.post("/login", response_model=Token)
@limiter.limit("5/minute")  # Rate limiting: 5 попыток в минуту
async def login(
    request: Request,
    response: Response,
    data: LoginRequest,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> Token:
    """Вход пользователя (получить JWT token).

    Можно использовать email или username (без учёта регистра).
    """
    login_value = data.email.strip().lower()

    # Email takes precedence over username so the two identifier namespaces
    # cannot make one login value ambiguous. Both lookups ignore letter case.
    result = await db.execute(
        select(User)
        .where(func.lower(User.email) == login_value)
        .with_for_update()
    )
    user = result.scalar_one_or_none()
    if user is None:
        username_result = await db.execute(
            select(User)
            .where(func.lower(User.username) == login_value)
            .limit(2)
            .with_for_update()
        )
        username_matches = username_result.scalars().all()
        if len(username_matches) == 1:
            user = username_matches[0]
        elif len(username_matches) > 1:
            # A pre-constraint database must fail closed instead of choosing an
            # arbitrary account or leaking an internal MultipleResultsFound.
            logger.error(
                "Ambiguous case-insensitive username during login: matches=%d",
                len(username_matches),
            )

    require_sign_in_attempt(request, login_value, user.id if user else None)

    password_matches = bool(user and user.password_hash) and await check_password(
        data.password, user.password_hash
    )
    if not password_matches:
        raise_error(
            status.HTTP_401_UNAUTHORIZED, ERR_WRONG_PASSWORD, headers={"WWW-Authenticate": "Bearer"}
        )

    if not user.active:
        raise_error(status.HTTP_403_FORBIDDEN, ERR_ACCOUNT_INACTIVE)

    # Signing in is the only moment the password is known, so it is the only
    # moment a hash written by an older algorithm can be replaced. Nobody is
    # asked to change anything, and a failure here must not cost them the login.
    if password_hash_is_outdated(user.password_hash):
        try:
            user.password_hash = await hash_password(data.password)
        except Exception:  # noqa: BLE001
            logger.warning("Could not rewrite the password hash on sign-in", exc_info=True)

    # Keep credential verification, hash upgrades, and refresh-family issuance
    # in one account-locked transaction. A concurrent password replacement can
    # therefore only happen wholly before or wholly after this login.
    user.last_login = datetime.now(timezone.utc)
    token_data = token_data_for_user(user)
    refresh_token = await issue_refresh_session(
        db,
        user_id=user.id,
        token_data=token_data,
        user_agent=request.headers.get("user-agent", ""),
    )
    access_token = create_session_access_token(token_data, refresh_token)
    await db.commit()
    remember_familiar_address(request, user.id)

    if _cookie_auth_enabled():
        _set_auth_cookies(response, access_token, refresh_token)

    return Token(
        access_token=access_token,
        refresh_token=refresh_token,
        legal_onboarding_required=requires_current_legal_acceptance(user),
    )


@router.post("/refresh", response_model=RefreshTokenResponse)
@limiter.limit("120/minute")
async def refresh_token(
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    data: RefreshTokenRequest | None = Body(default=None),
) -> RefreshTokenResponse:
    """Обновить access token используя refresh token."""
    refresh_token_value = data.refresh_token if data and data.refresh_token else None
    using_cookie_refresh = False
    if not refresh_token_value and _cookie_auth_enabled():
        refresh_token_value = request.cookies.get(settings.AUTH_REFRESH_COOKIE_NAME)
        using_cookie_refresh = bool(refresh_token_value)

    if not refresh_token_value:
        raise_error(
            status.HTTP_401_UNAUTHORIZED,
            ERR_INVALID_REFRESH_TOKEN,
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Для cookie-based refresh требуем CSRF header/cookie match.
    if using_cookie_refresh:
        csrf_cookie = request.cookies.get(settings.AUTH_CSRF_COOKIE_NAME)
        csrf_header = request.headers.get(settings.AUTH_CSRF_HEADER_NAME)
        if not csrf_cookie or not csrf_header or csrf_cookie != csrf_header:
            raise_error(status.HTTP_403_FORBIDDEN, ERR_ACCESS_DENIED)

    # Validate the signature before any database lookup.  Arbitrary input must
    # not be able to grow or probe server-side auth state.
    payload = decode_refresh_token(refresh_token_value)

    if payload is None:
        raise_error(
            status.HTTP_401_UNAUTHORIZED,
            ERR_INVALID_REFRESH_TOKEN,
            headers={"WWW-Authenticate": "Bearer"},
        )

    if await is_token_revoked(refresh_token_value, db):
        raise_error(
            status.HTTP_401_UNAUTHORIZED,
            ERR_INVALID_REFRESH_TOKEN,
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Legacy tokens are identified by email.  Rotating tokens also carry the
    # stable user id so an email change does not silently destroy the session.
    email: str | None = payload.get("sub")
    payload_user_id = payload.get("user_id")
    if email is None and not isinstance(payload_user_id, int):
        raise_error(
            status.HTTP_401_UNAUTHORIZED,
            ERR_INVALID_REFRESH_TOKEN,
            headers={"WWW-Authenticate": "Bearer"},
        )

    if isinstance(payload_user_id, int):
        result = await db.execute(
            select(User).where(User.id == payload_user_id).with_for_update()
        )
    else:
        result = await db.execute(
            select(User)
            .where(func.lower(User.email) == normalize_email(email or ""))
            .with_for_update()
        )
    user = result.scalar_one_or_none()

    if user is None:
        raise_error(
            status.HTTP_401_UNAUTHORIZED, ERR_USER_NOT_FOUND, headers={"WWW-Authenticate": "Bearer"}
        )

    if not user.active:
        raise_error(status.HTTP_403_FORBIDDEN, ERR_ACCOUNT_INACTIVE)

    if not token_auth_version_matches(payload, user.auth_version):
        raise_error(
            status.HTTP_401_UNAUTHORIZED,
            ERR_INVALID_REFRESH_TOKEN,
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        rotated_refresh_token = await rotate_refresh_session(
            db,
            refresh_token=refresh_token_value,
            payload=payload,
            user_id=user.id,
            user_agent=request.headers.get("user-agent", ""),
            legacy_disabled=user.legacy_refresh_disabled_at is not None,
        )
    except InvalidRefreshSessionError:
        raise_error(
            status.HTTP_401_UNAUTHORIZED,
            ERR_INVALID_REFRESH_TOKEN,
            headers={"WWW-Authenticate": "Bearer"},
        )

    token_data = token_data_for_user(user)
    access_token = create_session_access_token(token_data, rotated_refresh_token)

    if _cookie_auth_enabled():
        _set_auth_cookies(response, access_token, rotated_refresh_token)
    remember_familiar_address(request, user.id)

    return RefreshTokenResponse(
        access_token=access_token,
        refresh_token=rotated_refresh_token if not using_cookie_refresh else None,
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user_for_legal_onboarding)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    data: LogoutRequest | None = Body(default=None),
) -> None:
    """Инвалидировать текущие access/refresh токены (server-side blacklist)."""
    # Match refresh/confirmation lock order before touching a family or its audit FK.
    locked_user = await lock_user_auth_state(db, current_user.id)
    if locked_user is None:
        raise_error(status.HTTP_401_UNAUTHORIZED, ERR_USER_NOT_FOUND)
    current_user = locked_user
    authorization = request.headers.get("Authorization")
    access_token = None
    if authorization and authorization.lower().startswith("bearer "):
        access_token = authorization.split(" ", 1)[1]
    elif _cookie_auth_enabled():
        access_token = request.cookies.get(settings.AUTH_ACCESS_COOKIE_NAME)

    if access_token:
        access_payload = decode_access_token(access_token)
        await _revoke_token_if_valid(access_token, access_payload, db)
        if access_payload:
            await invalidate_admin_confirmations(
                db, actor_id=current_user.id, session_id=access_payload.get("sid")
            )
            await invalidate_account_email_change_confirmations(
                db, user_id=current_user.id, session_id=access_payload.get("sid")
            )

    refresh_token = data.refresh_token if data and data.refresh_token else None
    if not refresh_token and _cookie_auth_enabled():
        refresh_token = request.cookies.get(settings.AUTH_REFRESH_COOKIE_NAME)

    if refresh_token:
        refresh_payload = decode_refresh_token(refresh_token)
        if refresh_payload is None:
            raise_error(
                status.HTTP_401_UNAUTHORIZED,
                ERR_INVALID_REFRESH_TOKEN,
                headers={"WWW-Authenticate": "Bearer"},
            )

        refresh_email: str | None = refresh_payload.get("sub")
        refresh_user_id = refresh_payload.get("user_id")
        identity_matches = (
            refresh_user_id == current_user.id
            if isinstance(refresh_user_id, int)
            else refresh_email == current_user.email
        )
        if not identity_matches:
            raise_error(
                status.HTTP_401_UNAUTHORIZED,
                ERR_INVALID_REFRESH_TOKEN,
                headers={"WWW-Authenticate": "Bearer"},
            )

        try:
            session_revoked = await revoke_refresh_session(
                db,
                refresh_token=refresh_token,
                payload=refresh_payload,
                user_id=current_user.id,
            )
        except InvalidRefreshSessionError:
            raise_error(
                status.HTTP_401_UNAUTHORIZED,
                ERR_INVALID_REFRESH_TOKEN,
                headers={"WWW-Authenticate": "Bearer"},
            )
        if not session_revoked:
            await _revoke_token_if_valid(refresh_token, refresh_payload, db)

    await record_audit_event(
        db,
        action=AuditAction.AUTH_REVOKED,
        actor_user_id=current_user.id,
        target_user_id=current_user.id,
        reason=AuditReason.LOGOUT,
    )
    await db.commit()
    if _cookie_auth_enabled():
        _clear_auth_cookies(response)


@router.get("/sessions", response_model=AccountSessionListResponse)
async def get_account_sessions(
    request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    page: int = Query(1, ge=1, le=1_000_000),
    size: int = Query(20, ge=1, le=100),
) -> AccountSessionListResponse:
    response.headers["Cache-Control"] = "private, no-store"
    return await list_account_sessions(db, request=request, user_id=current_user.id, page=page, size=size)


@router.post("/sessions/revoke-others", response_model=OtherSessionsRevokeResponse)
async def end_other_account_sessions(
    request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> OtherSessionsRevokeResponse:
    response.headers["Cache-Control"] = "private, no-store"
    return await revoke_other_account_sessions(db, request=request, user_id=current_user.id)


@router.delete("/sessions/{session_id}", response_model=AccountSessionRevokeResponse)
async def end_account_session(
    request: Request,
    response: Response,
    session_id: Annotated[str, Path(min_length=1, max_length=43)],
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> AccountSessionRevokeResponse:
    response.headers["Cache-Control"] = "private, no-store"
    return await revoke_account_session(db, request=request, user_id=current_user.id, session_id=session_id)


@router.get("/me", response_model=UserResponse)
async def get_current_user_info(
    current_user: Annotated[User, Depends(get_current_user_for_legal_onboarding)],
) -> UserResponse:
    """Получить информацию о текущем пользователе."""
    return UserResponse.model_validate(current_user)


@router.post("/me/avatar", response_model=UserResponse)
@limiter.limit("20/hour")
async def upload_avatar(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    current_user: Annotated[User, Depends(get_current_active_user)],
    file: UploadFile = File(...),
) -> UserResponse:
    """Загрузить аватар текущего пользователя."""
    import uuid
    from pathlib import Path

    from app.core.errors import (
        ERR_FILE_EXT_NOT_ALLOWED,
        ERR_FILE_SIZE_EXCEEDED,
        ERR_INVALID_FILE_PATH,
    )
    from app.services.file_service import (
        AVATAR_ALLOWED_EXTENSIONS,
        get_upload_root_dir,
        normalize_avatar_upload,
    )

    allowed_ext = AVATAR_ALLOWED_EXTENSIONS
    file_ext = Path(file.filename or "").suffix.lower()
    if file_ext not in allowed_ext:
        raise_error(
            400,
            ERR_FILE_EXT_NOT_ALLOWED,
            {"ext": file_ext, "allowed": ", ".join(sorted(allowed_ext))},
        )

    old_avatar_url = current_user.avatar_url
    max_size = 2 * 1024 * 1024
    content = await file.read(max_size + 1)
    if len(content) > max_size:
        raise_error(400, ERR_FILE_SIZE_EXCEEDED, {"size_mb": ">2", "max_mb": "2"})
    content, stored_ext = await run_in_threadpool(normalize_avatar_upload, content, file_ext)

    base_upload_dir = get_upload_root_dir()
    avatar_dir = base_upload_dir / "avatars"
    avatar_dir.mkdir(parents=True, exist_ok=True)
    file_name = f"{current_user.id}_{uuid.uuid4().hex[:8]}{stored_ext}"
    file_path = (avatar_dir / file_name).resolve()
    if not str(file_path).startswith(str(avatar_dir.resolve())):
        raise_error(400, ERR_INVALID_FILE_PATH)

    with open(file_path, "wb") as f:
        f.write(content)

    current_user.avatar_url = f"/uploads/avatars/{file_name}"
    await db.commit()
    await db.refresh(current_user)

    # The owner explicitly replaces the previous avatar. Remove the superseded
    # file only after the new file and DB update both succeeded.
    if old_avatar_url and old_avatar_url.startswith("/uploads/avatars/"):
        old_path = (avatar_dir / Path(old_avatar_url).name).resolve()
        if old_path != file_path and old_path.is_relative_to(avatar_dir.resolve()):
            try:
                old_path.unlink(missing_ok=True)
            except OSError:
                logger.warning("Failed to remove replaced avatar %s", old_path, exc_info=True)
    return UserResponse.model_validate(current_user)


@router.get("/me/presets-stats", response_model=dict)
async def get_my_presets_stats(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> dict:
    """
    Получить статистику пресетов пользователя.

    Возвращает:
    - total_presets: рабочие пресеты филамента (созданные + добавленные из каталога)
    - synced_presets: количество пресетов с включенной синхронизацией (sync_enabled=True)
    """
    # Unbound/inactive Orca imports are preparation drafts. They remain in the
    # user's draft list but must not inflate the visible filament-preset count.
    library_preset = and_(Preset.active.is_(True), Preset.filament_id.isnot(None))
    saved_preset_ids_query = (
        select(UserSavedPreset.preset_id)
        .join(Preset)
        .where(UserSavedPreset.user_id == current_user.id, library_preset)
    )
    saved_preset_ids_result = await db.execute(saved_preset_ids_query)
    saved_preset_ids = {row[0] for row in saved_preset_ids_result.all()}

    direct_preset_ids_query = select(Preset.id).where(
        Preset.user_id == current_user.id,
        library_preset,
    )
    direct_preset_ids_result = await db.execute(direct_preset_ids_query)
    direct_preset_ids = {row[0] for row in direct_preset_ids_result.all()}

    total_preset_ids = saved_preset_ids | direct_preset_ids
    total_presets = len(total_preset_ids)

    # Counted as synchronised only what actually reaches OrcaSlicer: a draft has
    # no material, never leaves the site, and inflating the number here made the
    # plugin's own header disagree with the library on the site.
    syncable = and_(Preset.active.is_(True), Preset.filament_id.isnot(None))
    synced_result = await db.execute(
        select(UserSavedPreset.preset_id)
        .join(Preset)
        .where(
            UserSavedPreset.user_id == current_user.id,
            UserSavedPreset.sync.is_(True),
            syncable,
        )
    )
    synced_ids = {row[0] for row in synced_result.all()}
    # Historical own presets without a saved relation remain syncable; all new
    # writers create that relation and therefore honour its explicit toggle.
    historical_result = await db.execute(
        select(Preset.id).where(Preset.user_id == current_user.id, syncable)
    )
    synced_ids.update({row[0] for row in historical_result.all()} - saved_preset_ids)
    synced_presets = len(synced_ids) if current_user.allow_filament_presets_export else 0

    return {
        "total_presets": total_presets,
        "synced_presets": synced_presets,
    }


@router.get("/my-presets", response_model=PresetListResponse)
async def get_my_presets(
    current_user: Annotated[User, Depends(require_preset_read)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    updated_since: datetime | None = Query(
        None,
        description="ISO 8601 timestamp. Возвращает только пресеты, обновленные после указанного времени (инкрементальная синхронизация).",
    ),
) -> PresetListResponse:
    """
    Получить все пресеты пользователя (созданные + сохраненные из каталога).

    Используется для синхронизации пресетов в OrcaSlicer.
    Поддерживает инкрементальную синхронизацию через параметр updated_since.
    """
    if not current_user.allow_filament_presets_export:
        return PresetListResponse(items=[], total=0, page=1, size=0, pages=1)

    from app.models.user_saved_preset import UserSavedPreset

    preset_ids: set[int] = set()
    presets_dict: dict[int, Preset] = {}

    # Получаем пресеты из двух источников:
    # 1. Из user_saved_presets с sync_enabled=True (основной путь - для синхронизации)
    # 2. Прямо созданные пользователем пресеты (preset.user_id == current_user.id)
    #    Это нужно для случаев, когда пресет был создан до добавления логики user_saved_presets
    #    или если по какой-то причине запись в user_saved_presets отсутствует

    # This list is the plugin's desired state: it writes every item here into
    # OrcaSlicer's FilamentHub bundle. A draft must not appear. It arrived from
    # the user's own slicer, where its original file already sits untouched, so a
    # managed copy beside it is a duplicate the user never asked for. A draft
    # becomes syncable the moment it is bound to a filament and activated — the
    # same condition that decides whether the sync toggle exists in the interface.
    eligible = and_(Preset.active.is_(True), Preset.filament_id.isnot(None))
    saved_query = select(UserSavedPreset).where(
        UserSavedPreset.user_id == current_user.id,
        UserSavedPreset.sync.is_(True),
    )

    if updated_since:
        saved_query = saved_query.join(Preset).where(
            eligible,
            or_(
                UserSavedPreset.saved_at >= updated_since,
                Preset.updated_at >= updated_since,
            ),
        )
    else:
        saved_query = saved_query.join(Preset).where(eligible)

    saved_result = await db.execute(
        saved_query.options(selectinload(UserSavedPreset.preset).selectinload(Preset.filament))
    )
    saved_presets_relations = saved_result.scalars().all()

    from app.models.preset_version import PresetVersion

    version_rows: list[tuple[int, int, int]] = []
    relation_preset_ids = {
        relation.preset_id for relation in saved_presets_relations
    }
    if relation_preset_ids:
        version_rows = [
            (version_id, preset_id, version_number)
            for version_id, preset_id, version_number in (
                await db.execute(
                    select(
                        PresetVersion.id,
                        PresetVersion.preset_id,
                        PresetVersion.version_number,
                    )
                    .where(PresetVersion.preset_id.in_(relation_preset_ids))
                    .order_by(
                        PresetVersion.preset_id.asc(),
                        PresetVersion.version_number.asc(),
                    )
                )
            ).all()
        ]
    versions_by_id = {
        version_id: (version_id, preset_id, version_number)
        for version_id, preset_id, version_number in version_rows
    }
    latest_by_preset: dict[int, tuple[int, int, int]] = {}
    for version_id, preset_id, version_number in version_rows:
        latest_by_preset[preset_id] = (version_id, preset_id, version_number)

    version_state_by_preset: dict[
        int, tuple[tuple[int, int, int] | None, tuple[int, int, int] | None]
    ] = {}
    for saved_preset_relation in saved_presets_relations:
        preset = saved_preset_relation.preset
        preset_id = preset.id
        preset_ids.add(preset_id)
        presets_dict[preset_id] = preset
        latest = latest_by_preset.get(preset_id)
        selected = versions_by_id.get(saved_preset_relation.selected_version_id)
        if selected is None or selected[1] != preset_id:
            selected = latest
        version_state_by_preset[preset_id] = (selected, latest)

    # 2. УДАЛЕНО: Старая логика проверки presets.sync_enabled
    # Теперь ВСЕ пресеты (свои + чужие) управляются через user_saved_presets.sync_enabled
    # При создании своего пресета автоматически создаётся запись в user_saved_presets (см. presets.py:249)
    # Поэтому НЕ нужно дополнительно проверять Preset.user_id и Preset.sync_enabled

    # 3. Формируем список пресетов
    presets_list = [presets_dict[pid] for pid in sorted(preset_ids)]

    # 4. Преобразуем в PresetResponse
    preset_responses = []
    for preset in presets_list:
        response = PresetResponse.model_validate(preset)
        selected, latest = version_state_by_preset.get(preset.id, (None, None))
        response.selected_version_id = selected[0] if selected else None
        response.selected_version_number = selected[2] if selected else None
        response.latest_version_id = latest[0] if latest else None
        response.latest_version_number = latest[2] if latest else None
        response.update_available = bool(
            selected is not None and latest is not None and selected[0] != latest[0]
        )
        response.export_revision = ORCA_FILAMENT_EXPORT_REVISION
        preset_responses.append(response)

    return PresetListResponse(
        items=preset_responses,
        total=len(preset_responses),
        page=1,
        size=len(preset_responses),
        pages=1,
    )


@router.post("/plugin-session", response_model=PluginSessionTokenResponse)
@limiter.limit("10/minute")
async def create_plugin_session(
    request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> PluginSessionTokenResponse:
    """Mint a capability that cannot authenticate against regular user APIs."""
    plugin_token = create_plugin_token(
        data={
            "sub": current_user.email,
            "user_id": current_user.id,
            "auth_version": current_user.auth_version,
        },
        scopes=[
            "presets:read",
            "presets:write",
            "sync:report",
            "printer-bundles:read",
            "material-topology:read",
            "material-topology:report",
            "material-topology:write",
            "stock-alerts:read",
        ],
    )
    response.headers["Cache-Control"] = "no-store"
    return PluginSessionTokenResponse(
        plugin_token=plugin_token,
        expires_in=settings.PLUGIN_TOKEN_EXPIRE_MINUTES * 60,
    )


@router.patch("/me", response_model=UserResponse)
async def update_current_user(
    request: Request,
    data: UserUpdate,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> UserResponse:
    """Обновить профиль текущего пользователя."""
    raw_data = await request.json()
    if isinstance(raw_data, dict) and "password" in raw_data:
        # Keep password out of the profile schema and reject the legacy input
        # without reflecting its plaintext value through validation details.
        raise_error(status.HTTP_401_UNAUTHORIZED, ERR_WRONG_PASSWORD)

    # Обновляем поля пользователя
    update_data = data.model_dump(exclude_unset=True)

    # email changes only via the verified flow (/me/email + /confirm-email-change)
    update_data.pop("email", None)

    if "username" in update_data and update_data["username"]:
        result = await db.execute(
            select(User).where(func.lower(User.username) == update_data["username"].lower())
        )
        existing_user = result.scalar_one_or_none()
        if existing_user and existing_user.id != current_user.id:
            raise_error(status.HTTP_400_BAD_REQUEST, ERR_USERNAME_EXISTS)

    text_guard = PublicTextGuard(db, current_user)

    if "username" in update_data:
        await text_guard.check(update_data["username"], "username")

    if "full_name" in update_data and update_data["full_name"]:
        await text_guard.check(update_data["full_name"], "full_name")

    # Если обновляется printer_id, проверяем что принтер существует
    # (None допустим — это сброс выбранного принтера)
    if "printer_id" in update_data and update_data["printer_id"] is not None:
        from app.models.printer import Printer

        result = await db.execute(select(Printer).where(Printer.id == update_data["printer_id"]))
        printer = result.scalar_one_or_none()
        if not printer:
            raise_error(status.HTTP_404_NOT_FOUND, ERR_PRINTER_NOT_FOUND)

    # Catalog recommendation selection must reference the user's own printer/config.
    if update_data.get("recommend_physical_printer_id") is not None:
        from app.models.user_printer_device import UserPrinterDevice

        owned_device = await db.execute(
            select(UserPrinterDevice.id).where(
                UserPrinterDevice.id == update_data["recommend_physical_printer_id"],
                UserPrinterDevice.user_id == current_user.id,
            )
        )
        if owned_device.scalar_one_or_none() is None:
            raise_error(status.HTTP_404_NOT_FOUND, ERR_DEVICE_NOT_FOUND)
    if update_data.get("recommend_printer_profile_id") is not None:
        from app.models.printer_profile import PrinterProfile

        owned_profile = await db.execute(
            select(PrinterProfile.id).where(
                PrinterProfile.id == update_data["recommend_printer_profile_id"],
                PrinterProfile.owner_user_id == current_user.id,
            )
        )
        if owned_profile.scalar_one_or_none() is None:
            raise_error(status.HTTP_404_NOT_FOUND, ERR_PRINTER_PROFILE_NOT_FOUND)

    # Применяем обновления
    for key, value in update_data.items():
        if hasattr(current_user, key):
            setattr(current_user, key, value)

    try:
        await text_guard.flag("user", current_user.id)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        if "username" in update_data:
            raise_error(status.HTTP_400_BAD_REQUEST, ERR_USERNAME_EXISTS)
        raise
    await db.refresh(current_user)

    return UserResponse.model_validate(current_user)


@router.get("/me/brands", response_model=list[AccessibleBrandResponse])
async def get_accessible_brands(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> list[AccessibleBrandResponse]:
    """Return brand workspaces available to the current user."""
    rows = await list_accessible_brands(db, current_user)
    return [
        AccessibleBrandResponse(
            brand_id=brand.id,
            brand_name=brand.name,
            brand_slug=brand.slug,
            organization_id=organization.id,
            organization_name=organization.name,
            membership_role=membership.role if membership else None,
            is_active=(
                current_user.brand_id == brand.id
                and current_user.active_organization_id == organization.id
            ),
        )
        for brand, organization, membership in rows
    ]


@router.put("/me/active-brand", response_model=UserResponse)
async def update_active_brand(
    data: ActiveBrandUpdate,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> UserResponse:
    """Select a brand workspace without changing authorization grants."""
    # A workspace is one atomic pair. Partial state makes every downstream
    # authorization check ambiguous, so it is only valid to set or clear both.
    if (data.brand_id is None) != (data.organization_id is None):
        raise_error(status.HTTP_403_FORBIDDEN, ERR_ACCESS_DENIED)

    if data.brand_id is not None:
        brand = await db.get(Brand, data.brand_id)
        if brand is None or not brand.active:
            raise_error(status.HTTP_404_NOT_FOUND, ERR_BRAND_NOT_FOUND)
        if not await can_select_active_workspace(
            db,
            current_user,
            brand_id=data.brand_id,
            organization_id=data.organization_id,
        ):
            raise_error(status.HTTP_403_FORBIDDEN, ERR_ACCESS_DENIED)

    current_user.active_organization_id = data.organization_id
    current_user.brand_id = data.brand_id
    await db.commit()
    await db.refresh(current_user)
    return UserResponse.model_validate(current_user)


@router.post("/api-key", status_code=status.HTTP_410_GONE)
async def retired_api_key_endpoint(
    _current_user: Annotated[User, Depends(get_current_active_user)],
) -> None:
    """Keep the retired account-key route stable during the rollback window."""
    raise_error(status.HTTP_410_GONE, ERR_ACCESS_DENIED)


@router.get("/deletion-stats", response_model=AccountDeletionStats)
async def get_deletion_stats(
    current_user: Annotated[User, Depends(get_current_user_for_legal_onboarding)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> AccountDeletionStats:
    """Получить статистику данных пользователя перед удалением аккаунта."""
    from app.services.account_deletion import get_deletion_stats

    stats = await get_deletion_stats(current_user.id, db)
    return AccountDeletionStats(**stats)


@router.post("/verify-email", response_model=UserResponse)
async def verify_email(
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
    token: str = Body(..., embed=True),
) -> UserResponse:
    """
    Верифицировать email пользователя по токену.

    После верификации автоматически проверяет, можно ли присвоить роль brand,
    если домен email совпадает с доменом сайта существующего верифицированного бренда.
    """
    import logging

    logger = logging.getLogger(__name__)

    # Декодируем токен верификации
    payload = decode_email_verification_token(token)
    if not payload:
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_INVALID_VERIFICATION_TOKEN)

    user_id: int | None = payload.get("user_id")
    email: str | None = payload.get("email")

    if not user_id or not email:
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_INVALID_VERIFICATION_TOKEN)

    # Получаем пользователя
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        raise_error(status.HTTP_404_NOT_FOUND, ERR_USER_NOT_FOUND)

    # Проверяем, что email совпадает
    if user.email != email:
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_EMAIL_MISMATCH)

    # Проверяем, не верифицирован ли уже
    if user.email_verified:
        logger.info("Email already verified: user_id=%d", user.id)
        return UserResponse.model_validate(user)

    # Устанавливаем email_verified = True
    user.email_verified = True

    await db.commit()
    await db.refresh(user)

    return UserResponse.model_validate(user)


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
async def delete_account(
    request: Request,
    data: Annotated[AccountDeleteRequest, Body()],
    current_user: Annotated[User, Depends(get_current_user_for_legal_onboarding)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> None:
    """
    Удалить аккаунт текущего пользователя.

    Требует подтверждения пароля и предоставляет опции обработки данных.
    """
    from app.services.account_deletion import delete_user_account

    # Проверяем пароль (только если у пользователя есть пароль)
    if current_user.password_hash:
        require_password_confirmation_attempt(current_user.id)
        confirmed = bool(data.password_confirm) and await check_password(
            data.password_confirm, current_user.password_hash
        )
        if not confirmed:
            raise_error(status.HTTP_401_UNAUTHORIZED, ERR_WRONG_PASSWORD)

    # Выполняем удаление аккаунта
    await delete_user_account(
        user=current_user,
        delete_reviews=data.delete_reviews,
        release_brand_representation=(
            data.release_brand_representation or bool(data.delete_brand_if_sole_representative)
        ),
        db=db,
    )


@router.post("/forgot-password", response_model=ForgotPasswordResponse)
@limiter.limit("5/hour")  # Rate limiting: 5 запросов в час
async def forgot_password(
    request: Request,
    background_tasks: BackgroundTasks,
    data: ForgotPasswordRequest,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> ForgotPasswordResponse:
    """
    Запрос на восстановление пароля.

    Отправляет токен восстановления на email пользователя (если email существует).
    Для безопасности всегда возвращает успешный ответ, даже если email не найден.
    """
    import logging

    logger = logging.getLogger(__name__)

    # Ищем пользователя по email
    result = await db.execute(
        select(User)
        .where(func.lower(User.email) == normalize_email(data.email))
        .with_for_update()
    )
    user = result.scalar_one_or_none()

    if user and user.active:
        user_id = user.id
        try:
            reset_token = await issue_password_reset_grant(db, user=user)
            await db.commit()
        except Exception:
            await db.rollback()
            logger.warning(
                "Could not persist password reset grant: user_id=%d",
                user_id,
                exc_info=True,
            )
            return ForgotPasswordResponse()
        reset_url = f"{settings.BASE_URL}/reset-password?token={reset_token}"
        # The answer must not wait for the mail server: it would hold the worker
        # and tell by its delay that the address has an account.
        background_tasks.add_task(
            _send_password_reset_letter,
            user_id=user.id,
            email=user.email,
            reset_url=reset_url,
            language=resolve_language(data.language, user.legal_acceptance_language),
        )

    # Всегда возвращаем успешный ответ для безопасности (чтобы не раскрывать существование email)
    return ForgotPasswordResponse()


@router.post("/reset-password", response_model=ResetPasswordResponse)
@limiter.limit("5/hour")  # Rate limiting: 5 попыток в час
async def reset_password(
    request: Request,
    response: Response,
    data: ResetPasswordRequest,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> ResetPasswordResponse:
    """
    Установка нового пароля по токену восстановления.

    Токен должен быть получен через /forgot-password и действителен (не истёк).
    """
    import logging

    logger = logging.getLogger(__name__)

    # Декодируем токен восстановления
    payload = decode_password_reset_token(data.token)
    if not payload:
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_INVALID_RESET_TOKEN)

    # Хешируем новый пароль
    try:
        password_hash = await hash_password(data.new_password)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error hashing password: {str(e)}", exc_info=True)
        raise_error(status.HTTP_500_INTERNAL_SERVER_ERROR, ERR_PASSWORD_HASH_ERROR)

    try:
        user = await reset_password_with_grant(
            db,
            token=data.token,
            password_hash=password_hash,
        )
    except InvalidPasswordResetError:
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_INVALID_RESET_TOKEN)
    await db.commit()
    # The mailbox proved who this is; someone else's guessing must not stop them now.
    remember_familiar_address(request, user.id)
    _clear_auth_cookies(response)

    logger.info("Password reset successful: user_id=%d", user.id)

    return ResetPasswordResponse()


@router.patch("/me/settings", response_model=UserResponse)
async def update_user_settings(
    data: UserSettingsUpdate,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> UserResponse:
    """Обновить настройки синхронизации текущего пользователя."""
    update_data = data.model_dump(exclude_unset=True)

    # Обновляем только поля настроек
    for key, value in update_data.items():
        if hasattr(current_user, key):
            setattr(current_user, key, value)

    await db.commit()
    await db.refresh(current_user)

    return UserResponse.model_validate(current_user)


@router.get("/me/preferences", response_model=UserPreferencesResponse)
async def get_user_preferences(
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> UserPreferencesResponse:
    """Return account-wide preferences without requiring a paid entitlement."""
    currency = await db.scalar(
        select(UserCalculatorProfile.currency).where(
            UserCalculatorProfile.user_id == current_user.id
        )
    )
    return UserPreferencesResponse(currency=currency)


@router.patch("/me/preferences", response_model=UserPreferencesResponse)
async def update_user_preferences(
    data: UserPreferencesUpdate,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> UserPreferencesResponse:
    """Persist account-wide preferences independently of calculator access."""
    profile = await lock_account_economics_profile(db, current_user.id)
    if profile is None:
        # Picking a currency must not be the moment a profile appears out of the
        # column defaults: those are one country's economics, and stamping another
        # currency on them prices someone's work at foreign numbers.
        defaults, _ = await starting_defaults_for_user(db, current_user)
        values = calculator_profile_default_values(defaults, profile_currency=data.currency)
        profile = UserCalculatorProfile(
            user_id=current_user.id,
            currency=data.currency,
            economics_field_sources=platform_default_economics_sources(),
            **values,
        )
        db.add(profile)

    previous_currency = profile.currency
    profile.currency = data.currency
    clear_incompatible_account_money(
        profile,
        previous_currency=previous_currency,
        explicit_fields={"currency"},
    )
    update_account_economics_sources(profile, {"currency"}, "account_explicit")
    await db.commit()
    return UserPreferencesResponse(currency=profile.currency)


@router.patch("/me/password", response_model=UserResponse)
async def update_user_password(
    data: UserPasswordUpdate,
    response: Response,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> UserResponse:
    """Изменить пароль текущего пользователя."""
    expected_password_hash = current_user.password_hash
    if expected_password_hash:
        # Обычный пользователь — требуем текущий пароль
        if not data.current_password:
            raise_error(status.HTTP_401_UNAUTHORIZED, ERR_WRONG_PASSWORD)
        require_password_confirmation_attempt(current_user.id)
        if not await check_password(data.current_password, expected_password_hash):
            raise_error(status.HTTP_401_UNAUTHORIZED, ERR_WRONG_PASSWORD)
    # OAuth-пользователь без пароля — current_password не нужен, просто устанавливаем

    # Хешируем новый пароль
    try:
        password_hash = await hash_password(data.new_password)
    except HTTPException:
        raise
    except Exception as e:
        import logging

        logger = logging.getLogger(__name__)
        logger.error(f"Error hashing password: {str(e)}", exc_info=True)
        raise_error(status.HTTP_500_INTERNAL_SERVER_ERROR, ERR_PASSWORD_HASH_ERROR)

    locked_user = await lock_user_auth_state(db, current_user.id)
    if locked_user is None or not locked_user.active:
        raise_error(status.HTTP_403_FORBIDDEN, ERR_ACCOUNT_INACTIVE)
    if locked_user.password_hash != expected_password_hash:
        if (
            not data.current_password
            or not locked_user.password_hash
            or not await check_password(
                data.current_password,
                locked_user.password_hash,
            )
        ):
            raise_error(status.HTTP_401_UNAUTHORIZED, ERR_WRONG_PASSWORD)

    await replace_password_and_revoke_auth(
        db,
        user=locked_user,
        password_hash=password_hash,
    )
    await record_audit_event(
        db,
        action=AuditAction.PASSWORD_CHANGE,
        actor_user_id=current_user.id,
        target_user_id=locked_user.id,
        reason=AuditReason.AUTHENTICATED_CHANGE,
    )
    await db.commit()
    await db.refresh(locked_user)
    _clear_auth_cookies(response)

    return UserResponse.model_validate(locked_user)


@router.patch("/me/username", response_model=UserResponse)
async def update_user_username(
    data: UserUsernameUpdate,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> UserResponse:
    """Изменить username текущего пользователя."""
    # Проверяем уникальность нового username
    result = await db.execute(
        select(User).where(func.lower(User.username) == data.new_username.lower())
    )
    existing_user = result.scalar_one_or_none()
    if existing_user and existing_user.id != current_user.id:
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_USERNAME_EXISTS)

    text_guard = PublicTextGuard(db, current_user)
    await text_guard.check(data.new_username, "username")

    # Обновляем username
    current_user.username = data.new_username
    try:
        await text_guard.flag("user", current_user.id)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_USERNAME_EXISTS)
    await db.refresh(current_user)

    return UserResponse.model_validate(current_user)


@router.post(
    "/me/email-change/challenges",
    response_model=AccountEmailChangeChallengeResponse,
)
@limiter.limit("5/hour")
async def create_account_email_change_challenge(
    request: Request,
    data: AccountEmailChangeChallengeRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> AccountEmailChangeChallengeResponse:
    """Send a new-address-bound code to the regular account's current email."""
    return await issue_account_email_change_challenge(
        db,
        request=request,
        user_id=current_user.id,
        data=data,
    )


@router.patch("/me/email", response_model=EmailChangeResponse)
@limiter.limit("5/hour")
async def update_user_email(
    request: Request,
    data: UserEmailUpdate,
    current_user: Annotated[User, Depends(get_current_active_user)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> EmailChangeResponse:
    """Prove control of the current address, then send a link to the new one."""
    requested_email = normalize_email(data.new_email)
    if requested_email == normalize_email(current_user.email):
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_EMAIL_EXISTS)

    result = await db.execute(select(User).where(func.lower(User.email) == requested_email))
    existing_user = result.scalar_one_or_none()
    if existing_user:
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_EMAIL_EXISTS)

    if current_user.role == UserRole.ADMIN:
        current_user, _, confirmation = await consume_admin_confirmation(
            db,
            request=request,
            actor_id=current_user.id,
            target_id=current_user.id,
            action=AdminConfirmationAction.CHANGE_ADMIN_EMAIL,
            proof=data.confirmation,
            new_email=requested_email,
        )
        await record_audit_event(
            db,
            action=AuditAction.EMAIL_CHANGE_REQUESTED,
            actor_user_id=current_user.id,
            target_user_id=current_user.id,
            reason=AuditReason.ADMIN_EMAIL_CODE,
        )
        token = generate_email_change_token(
            current_user.id,
            requested_email,
            admin_confirmation_id=confirmation.id,
        )
        confirm_url = f"{settings.BASE_URL}/confirm-email-change?token={token}"
        sent = await asyncio.to_thread(
            send_email_change_email,
            to=requested_email,
            confirm_url=confirm_url,
            language=resolve_language(
                data.language, current_user.legal_acceptance_language
            ),
        )
        if not sent:
            raise_error(503, ERR_ADMIN_CONFIRMATION_DELIVERY_FAILED)
        await db.commit()
        return EmailChangeResponse()

    current_user, confirmation, requested_email = await consume_account_email_change_proof(
        db,
        request=request,
        user_id=current_user.id,
        proof=data.confirmation,
        new_email=requested_email,
    )
    token = generate_email_change_token(
        current_user.id,
        requested_email,
        account_confirmation_id=confirmation.id,
    )
    confirm_url = f"{settings.BASE_URL}/confirm-email-change?token={token}"
    language = resolve_language(data.language, current_user.legal_acceptance_language)
    await db.commit()
    sent = await asyncio.to_thread(
        send_email_change_email,
        to=requested_email,
        confirm_url=confirm_url,
        language=language,
    )
    if not sent:
        raise_error(503, ERR_EMAIL_CHANGE_DELIVERY_FAILED)
    await mark_account_email_change_link_delivered(db, challenge_id=confirmation.id)
    await record_audit_event(
        db,
        action=AuditAction.EMAIL_CHANGE_REQUESTED,
        actor_user_id=current_user.id,
        target_user_id=current_user.id,
        reason=AuditReason.AUTHENTICATED_CHANGE,
    )
    await db.commit()

    return EmailChangeResponse()


@router.post("/confirm-email-change", response_model=ConfirmEmailChangeResponse)
async def confirm_email_change(
    token: Annotated[str, Query(...)],
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> ConfirmEmailChangeResponse:
    """Confirm email change via token from the confirmation email."""
    import logging

    logger = logging.getLogger(__name__)

    payload = decode_email_change_token(token)
    if not payload:
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_INVALID_RESET_TOKEN)

    user_id: int | None = payload.get("user_id")
    new_email: str | None = payload.get("new_email")
    if not user_id or not new_email:
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_INVALID_RESET_TOKEN)

    user = await lock_user_auth_state(db, user_id)
    if not user or not user.active:
        raise_error(status.HTTP_404_NOT_FOUND, ERR_USER_NOT_FOUND)

    # Check the new email isn't taken (someone else could have registered during the 24h window)
    taken = await db.execute(
        select(User).where(func.lower(User.email) == normalize_email(new_email), User.id != user_id)
    )
    if taken.scalar_one_or_none():
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_EMAIL_EXISTS)

    admin_change = user.role == UserRole.ADMIN or "admin_confirmation_id" in payload
    account_change = "account_confirmation_id" in payload
    if admin_change:
        await consume_admin_email_change_link(db, user=user, payload=payload)
    elif account_change:
        await consume_account_email_change_link(db, user=user, payload=payload)
    else:
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_EMAIL_CHANGE_INVALID)
    if admin_change or account_change:
        await revoke_all_account_auth(db, user=user)
        await record_audit_event(
            db,
            action=AuditAction.EMAIL_CHANGED,
            actor_user_id=user.id,
            target_user_id=user.id,
            reason=(
                AuditReason.ADMIN_EMAIL_CODE
                if admin_change
                else AuditReason.AUTHENTICATED_CHANGE
            ),
        )
    old_email = user.email
    language = user.legal_acceptance_language
    user.email = new_email
    user.email_verified = True
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise_error(status.HTTP_400_BAD_REQUEST, ERR_EMAIL_EXISTS)
    logger.info("Email changed: user_id=%s", user_id)
    if account_change:
        notified = await asyncio.to_thread(
            send_email_change_completed,
            to=old_email,
            new_email=new_email,
            language=language,
        )
        if not notified:
            logger.warning("Email-change completion notice failed: user_id=%s", user_id)

    return ConfirmEmailChangeResponse(
        session_revoked=True,
        user_id=user.id,
    )


# ── OAuth endpoints ──────────────────────────────────────────────────

import logging as _logging

from app.services.oauth_service import (
    allowed_oauth_providers,
    exchange_google_code,
    exchange_yandex_code,
    generate_oauth_state,
    generate_username_from_email,
    get_google_auth_url,
    get_yandex_auth_url,
    is_provider_allowed,
    is_provider_configured,
    registration_captcha_provider,
)

_oauth_logger = _logging.getLogger(__name__)

_VALID_PROVIDERS = {"google", "yandex"}

# CSRF protection for the OAuth flow: the state issued in get_oauth_url is also
# stored in an HttpOnly cookie, so the callback only succeeds in the browser
# that initiated the flow.
_OAUTH_STATE_COOKIE = "fh_oauth_state"
_OAUTH_STATE_MAX_AGE = 600  # seconds


def _oauth_public_origin(request: Request) -> str:
    """Return a configured public origin without trusting an arbitrary Host.

    OAuth state cookies are host-only.  The provider must therefore return to
    the same accepted FilamentHub hostname that initiated the flow; otherwise
    a login started on the Cloudflare domain would lose its state cookie when
    the canonical .ru callback is opened.
    """
    # nginx and Cloudflare preserve the public Host and the backend is not
    # exposed directly. Do not accept X-Forwarded-Host here: a browser can
    # supply it itself unless every proxy in the chain overwrites it.
    request_host = (request.url.hostname or "").lower()
    for configured_origin in settings.PUBLIC_ORIGINS:
        parsed = urlparse(configured_origin)
        if parsed.scheme == "https" and (parsed.hostname or "").lower() == request_host:
            return configured_origin.rstrip("/")
    return settings.BASE_URL.rstrip("/")


def _oauth_authorization_url(provider: str, state: str, public_origin: str) -> str:
    url = (
        get_google_auth_url(state, public_origin)
        if provider == "google"
        else get_yandex_auth_url(state, public_origin)
    )
    if not url:
        raise_error(
            status.HTTP_400_BAD_REQUEST,
            ERR_OAUTH_PROVIDER_NOT_CONFIGURED,
            params={"provider": provider},
        )
    return url


def _set_oauth_state_cookie(response: Response, state: str) -> None:
    response.set_cookie(
        key=_OAUTH_STATE_COOKIE,
        value=state,
        httponly=True,
        max_age=_OAUTH_STATE_MAX_AGE,
        **_cookie_common_kwargs(),
    )


def _raise_plugin_oauth_handoff_error(exc: Exception) -> NoReturn:
    if isinstance(exc, PluginOAuthHandoffNotFound):
        raise_error(status.HTTP_404_NOT_FOUND, ERR_PLUGIN_OAUTH_FLOW_INVALID)
    if isinstance(exc, PluginOAuthHandoffExpired):
        raise_error(status.HTTP_410_GONE, ERR_PLUGIN_OAUTH_FLOW_EXPIRED)
    if isinstance(exc, PluginOAuthHandoffConflict):
        raise_error(status.HTTP_409_CONFLICT, ERR_PLUGIN_OAUTH_FLOW_CONFLICT)
    raise_error(status.HTTP_503_SERVICE_UNAVAILABLE, ERR_PLUGIN_OAUTH_FLOW_UNAVAILABLE)


@router.get("/methods", response_model=AuthMethodsResponse)
async def get_auth_methods(request: Request, response: Response) -> AuthMethodsResponse:
    """Return server-authoritative methods for the current request region."""
    access_region = resolve_access_region(request)
    response.headers["Cache-Control"] = "private, no-store"
    return AuthMethodsResponse(
        access_region=access_region,
        oauth_providers=list(allowed_oauth_providers(access_region)),
        registration_captcha=registration_captcha_provider(access_region),
    )


def _require_provider_allowed(provider: str, access_region: AccessRegion) -> None:
    if not is_provider_allowed(provider, access_region):
        raise_error(
            status.HTTP_403_FORBIDDEN,
            ERR_OAUTH_PROVIDER_NOT_AVAILABLE,
            params={"provider": provider},
        )


@router.get("/oauth/{provider}/url", response_model=OAuthUrlResponse)
async def get_oauth_url(
    provider: str,
    request: Request,
    response: Response,
) -> OAuthUrlResponse:
    """Get OAuth authorization URL for the specified provider."""
    if provider not in _VALID_PROVIDERS:
        raise_error(
            status.HTTP_400_BAD_REQUEST, ERR_OAUTH_INVALID_PROVIDER, params={"provider": provider}
        )

    _require_provider_allowed(provider, resolve_access_region(request))

    if not is_provider_configured(provider):
        raise_error(
            status.HTTP_400_BAD_REQUEST,
            ERR_OAUTH_PROVIDER_NOT_CONFIGURED,
            params={"provider": provider},
        )

    state = generate_oauth_state()
    public_origin = _oauth_public_origin(request)
    url = _oauth_authorization_url(provider, state, public_origin)
    _set_oauth_state_cookie(response, state)

    return OAuthUrlResponse(url=url, state=state)


@router.post(
    "/plugin-oauth/flows",
    response_model=PluginOAuthFlowCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit("10/minute")
async def create_plugin_oauth_flow(
    data: PluginOAuthFlowCreateRequest,
    request: Request,
    response: Response,
) -> PluginOAuthFlowCreateResponse:
    """Create separate browser and plugin legs for an external OAuth login."""
    provider = data.provider
    _require_provider_allowed(provider, resolve_access_region(request))
    if not is_provider_configured(provider):
        raise_error(
            status.HTTP_400_BAD_REQUEST,
            ERR_OAUTH_PROVIDER_NOT_CONFIGURED,
            params={"provider": provider},
        )
    try:
        flow = await create_flow(provider)
    except PluginOAuthHandoffUnavailable as exc:
        _raise_plugin_oauth_handoff_error(exc)
    public_origin = _oauth_public_origin(request)
    query = urlencode(
        {
            "flow": flow.flow_id,
        }
    )
    response.headers["Cache-Control"] = "no-store"
    return PluginOAuthFlowCreateResponse(
        flow_id=flow.flow_id,
        poll_secret=flow.poll_secret,
        browser_url=f"{public_origin}/oauth/plugin-start/{provider}?{query}",
        expires_in=max(0, flow.expires_at - int(datetime.now(timezone.utc).timestamp())),
        interval=POLL_INTERVAL_SECONDS,
    )


@router.post(
    "/plugin-oauth/flows/{flow_id}/authorize/{provider}",
    response_model=PluginOAuthFlowAuthorizeResponse,
)
@limiter.limit("10/minute")
async def authorize_plugin_oauth_flow(
    flow_id: Annotated[str, Path(min_length=24, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")],
    provider: str,
    request: Request,
    response: Response,
) -> PluginOAuthFlowAuthorizeResponse:
    """Validate the browser leg and issue its provider authorization URL."""
    if provider not in _VALID_PROVIDERS:
        raise_error(
            status.HTTP_400_BAD_REQUEST,
            ERR_OAUTH_INVALID_PROVIDER,
            params={"provider": provider},
        )
    _require_provider_allowed(provider, resolve_access_region(request))
    if not is_provider_configured(provider):
        raise_error(
            status.HTTP_400_BAD_REQUEST,
            ERR_OAUTH_PROVIDER_NOT_CONFIGURED,
            params={"provider": provider},
        )
    oauth_state = generate_oauth_state()
    try:
        expires_in = await bind_oauth_state(
            flow_id,
            provider=provider,
            oauth_state=oauth_state,
        )
    except PluginOAuthHandoffError as exc:
        _raise_plugin_oauth_handoff_error(exc)
    public_origin = _oauth_public_origin(request)
    url = _oauth_authorization_url(provider, oauth_state, public_origin)
    _set_oauth_state_cookie(response, oauth_state)
    response.headers["Cache-Control"] = "no-store"
    return PluginOAuthFlowAuthorizeResponse(
        url=url,
        state=oauth_state,
        expires_in=expires_in,
    )


@router.post(
    "/plugin-oauth/flows/{flow_id}/complete",
    response_model=PluginOAuthFlowStatusResponse,
)
@limiter.limit("10/minute")
async def complete_plugin_oauth_flow(
    flow_id: Annotated[str, Path(min_length=24, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")],
    data: PluginOAuthFlowCompleteRequest,
    request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user_for_legal_onboarding)],
) -> PluginOAuthFlowStatusResponse:
    """Bind the authenticated browser account to the waiting desktop plugin."""
    try:
        expires_in = await authorize_flow(
            flow_id,
            oauth_state=data.state,
            user_id=current_user.id,
            auth_version=current_user.auth_version,
        )
    except PluginOAuthHandoffError as exc:
        _raise_plugin_oauth_handoff_error(exc)
    response.headers["Cache-Control"] = "no-store"
    return PluginOAuthFlowStatusResponse(status="authorized", expires_in=expires_in)


@router.post(
    "/plugin-oauth/flows/{flow_id}/fail",
    response_model=PluginOAuthFlowStatusResponse,
)
@limiter.limit("10/minute")
async def fail_plugin_oauth_flow(
    flow_id: Annotated[str, Path(min_length=24, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")],
    data: PluginOAuthFlowFailureRequest,
    request: Request,
    response: Response,
) -> PluginOAuthFlowStatusResponse:
    """Report a bounded provider/browser failure to the polling plugin."""
    try:
        expires_in = await fail_flow(
            flow_id,
            oauth_state=data.state,
            error=data.error,
        )
    except PluginOAuthHandoffError as exc:
        _raise_plugin_oauth_handoff_error(exc)
    response.headers["Cache-Control"] = "no-store"
    return PluginOAuthFlowStatusResponse(status="failed", expires_in=expires_in)


@router.post(
    "/plugin-oauth/flows/{flow_id}/poll",
    response_model=PluginOAuthFlowPollResponse,
)
@limiter.limit("120/minute")
async def poll_plugin_oauth_flow(
    flow_id: Annotated[str, Path(min_length=24, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")],
    data: PluginOAuthFlowPollRequest,
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> PluginOAuthFlowPollResponse:
    """Return pending state or issue the authorized account session exactly once."""
    try:
        handoff = await poll_flow(flow_id, poll_secret=data.poll_secret)
    except PluginOAuthHandoffError as exc:
        _raise_plugin_oauth_handoff_error(exc)
    response.headers["Cache-Control"] = "no-store"
    if handoff.status == "pending":
        return PluginOAuthFlowPollResponse(
            status="pending",
            expires_in=handoff.expires_in,
            interval=POLL_INTERVAL_SECONDS,
        )
    if handoff.status == "failed":
        raise_error(
            status.HTTP_400_BAD_REQUEST,
            ERR_PLUGIN_OAUTH_FLOW_FAILED,
            params={"reason": handoff.error or "oauth_failed"},
        )
    if handoff.status == "consumed":
        raise_error(status.HTTP_409_CONFLICT, ERR_PLUGIN_OAUTH_FLOW_CONFLICT)

    user = await lock_user_auth_state(db, handoff.user_id or 0)
    if (
        user is None
        or not user.active
        or user.auth_version != handoff.auth_version
    ):
        raise_error(status.HTTP_401_UNAUTHORIZED, ERR_PLUGIN_OAUTH_FLOW_FAILED)
    token_data = token_data_for_user(user)
    refresh_token = await issue_refresh_session(
        db,
        user_id=user.id,
        token_data=token_data,
        user_agent=request.headers.get("user-agent", "")[:512],
    )
    access_token = create_session_access_token(token_data, refresh_token)
    await db.commit()
    return PluginOAuthFlowPollResponse(
        status="complete",
        expires_in=handoff.expires_in,
        interval=POLL_INTERVAL_SECONDS,
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        legal_onboarding_required=requires_current_legal_acceptance(user),
    )


@router.post("/oauth/{provider}/callback", response_model=Token)
@limiter.limit("10/minute")
async def oauth_callback(
    provider: str,
    data: OAuthCallbackRequest,
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db, scope="function")],
) -> Token:
    """Exchange OAuth authorization code for JWT tokens.

    Flow:
    1. Exchange code for user info via provider API
    2. Find existing user by oauth_provider+oauth_provider_id OR by email
    3. If found by OAuth — login
    4. If found by email — link OAuth to existing account
    5. If not found — create new user
    """
    if provider not in _VALID_PROVIDERS:
        raise_error(
            status.HTTP_400_BAD_REQUEST, ERR_OAUTH_INVALID_PROVIDER, params={"provider": provider}
        )

    _require_provider_allowed(provider, resolve_access_region(request))

    if not is_provider_configured(provider):
        raise_error(
            status.HTTP_400_BAD_REQUEST,
            ERR_OAUTH_PROVIDER_NOT_CONFIGURED,
            params={"provider": provider},
        )

    # CSRF check: state must match the one issued to this browser in get_oauth_url
    expected_state = request.cookies.get(_OAUTH_STATE_COOKIE)
    if not expected_state or not secrets.compare_digest(expected_state, data.state):
        # Which of the two it was tells a lost or expired cookie (another
        # browser, a repeated request, more than ten minutes at the provider)
        # from a stale or foreign link.
        _oauth_logger.warning(
            "OAuth state mismatch: provider=%s, cookie=%s, signed_in=%s",
            provider,
            "different" if expected_state else "absent",
            "yes" if request.cookies.get(settings.AUTH_ACCESS_COOKIE_NAME) else "no",
        )
        raise_error(status.HTTP_401_UNAUTHORIZED, ERR_OAUTH_INVALID_STATE)
    response.delete_cookie(_OAUTH_STATE_COOKIE, **_cookie_common_kwargs())

    # Exchange authorization code for user info
    public_origin = _oauth_public_origin(request)
    try:
        if provider == "google":
            oauth_info = await exchange_google_code(data.code, public_origin)
        else:
            oauth_info = await exchange_yandex_code(data.code, public_origin)
    except ValueError as e:
        _oauth_logger.warning("OAuth email missing: provider=%s, error=%s", provider, str(e))
        raise_error(
            status.HTTP_400_BAD_REQUEST, ERR_OAUTH_EMAIL_MISSING, params={"provider": provider}
        )
    except Exception as e:
        _oauth_logger.error(
            "OAuth exchange failed: provider=%s, error=%s", provider, str(e), exc_info=True
        )
        raise_error(status.HTTP_401_UNAUTHORIZED, ERR_OAUTH_FAILED, params={"provider": provider})

    # 1. Try to find by OAuth provider + provider_id
    result = await db.execute(
        select(User).where(
            User.oauth_provider == provider,
            User.oauth_provider_id == oauth_info.provider_id,
        )
    )
    user = result.scalar_one_or_none()

    if user:
        # Existing OAuth user — just login
        if not user.active:
            raise_error(status.HTTP_403_FORBIDDEN, ERR_ACCOUNT_INACTIVE)
        _oauth_logger.info("OAuth login: provider=%s, user_id=%d", provider, user.id)
    else:
        # 2. Try to find by email
        result = await db.execute(
            select(User).where(func.lower(User.email) == oauth_info.email.lower())
        )
        user = result.scalar_one_or_none()

        if user:
            # Existing user with same email — link OAuth
            if user.oauth_provider and user.oauth_provider != provider:
                # Already linked to a different provider
                raise_error(
                    status.HTTP_400_BAD_REQUEST,
                    ERR_OAUTH_EMAIL_TAKEN,
                    params={"provider": user.oauth_provider},
                )
            # An address the provider itself has not verified proves nothing
            # about who owns it. Linking on it alone would hand the existing
            # account to whoever registered that address on their side.
            if not oauth_info.email_verified:
                _oauth_logger.warning(
                    "OAuth link refused, address unverified: provider=%s, user_id=%d",
                    provider,
                    user.id,
                )
                raise_error(
                    status.HTTP_400_BAD_REQUEST,
                    ERR_OAUTH_EMAIL_UNVERIFIED,
                    params={"provider": provider},
                )
            locked_user = await lock_user_auth_state(db, user.id)
            if locked_user is None:
                raise_error(status.HTTP_401_UNAUTHORIZED, ERR_OAUTH_FAILED, params={"provider": provider})
            user = locked_user
            user.oauth_provider = provider
            user.oauth_provider_id = oauth_info.provider_id
            if not user.email_verified:
                # Until now nobody had proved this address, so the password and
                # the open sessions may belong to someone who only typed it in.
                # Its owner has just arrived; nothing set before that survives.
                user.email_verified = True
                user.password_hash = None
                await revoke_all_account_auth(db, user=user)
                await record_audit_event(
                    db,
                    action=AuditAction.AUTH_REVOKED,
                    actor_user_id=user.id,
                    target_user_id=user.id,
                    reason=AuditReason.OTHER_SESSIONS_REVOKE,
                )
            _oauth_logger.info("OAuth linked: provider=%s, user_id=%d", provider, user.id)
        else:
            # 3. New user — create account
            username = generate_username_from_email(oauth_info.email)
            # Ensure username is unique
            username_result = await db.execute(
                select(User).where(func.lower(User.username) == username.lower())
            )
            if username_result.scalar_one_or_none():
                username = f"{username}_{secrets.token_hex(2)}"

            user = User(
                email=oauth_info.email,
                username=username,
                password_hash=None,
                oauth_provider=provider,
                oauth_provider_id=oauth_info.provider_id,
                full_name=oauth_info.name,
                role=UserRole.USER,
                active=True,
                email_verified=oauth_info.email_verified,
                country=resolve_request_country_code(request),
                provisional_since=datetime.now(timezone.utc),
            )
            db.add(user)
            _oauth_logger.info("OAuth new user pending commit: provider=%s", provider)

    # Update last login
    user.last_login = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(user)

    try:
        await sweep_abandoned_provisional_accounts(db)
    except Exception:
        # Housekeeping must never cost someone their sign-in.
        _oauth_logger.warning("Provisional account sweep failed", exc_info=True)
        await db.rollback()

    # Serialize session issuance with password reset/change and account blocking.
    locked_user = await lock_user_auth_state(db, user.id)
    if locked_user is None or not locked_user.active:
        raise_error(status.HTTP_403_FORBIDDEN, ERR_ACCOUNT_INACTIVE)
    user = locked_user
    token_data = token_data_for_user(user)
    refresh_token = await issue_refresh_session(
        db,
        user_id=user.id,
        token_data=token_data,
        user_agent=request.headers.get("user-agent", ""),
    )
    access_token = create_session_access_token(token_data, refresh_token)
    await db.commit()

    if _cookie_auth_enabled():
        _set_auth_cookies(response, access_token, refresh_token)

    return Token(
        access_token=access_token,
        refresh_token=refresh_token,
        legal_onboarding_required=requires_current_legal_acceptance(user),
    )
