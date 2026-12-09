"""Application configuration."""

from typing import Literal
from urllib.parse import quote_plus

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Raise when a plugin starts relying on a server feature older deployments lack,
# together with that plugin's entry in scripts/plugin-required-api-level.json.
# The owner release script refuses such a plugin until /health reports this level.
PLUGIN_API_LEVEL = 6


class Settings(BaseSettings):
    """Application settings."""

    # Project
    PROJECT_NAME: str = "FilamentHub"
    VERSION: str = "0.1.0"
    API_V1_PREFIX: str = "/api/v1"
    DEBUG: bool = False
    BASE_URL: str = "https://filamenthub.ru"  # Базовый URL для QR-кодов
    # Public browser entry points. This trust list is intentionally independent
    # from CORS_ORIGINS, which operators may override for cross-origin clients.
    PUBLIC_ORIGINS: list[str] = [
        "https://filamenthub.ru",
        "https://www.filamenthub.ru",
        "https://filamenthub.club",
        "https://www.filamenthub.club",
    ]

    # Database
    # Если DATABASE_URL задан напрямую - используем его, иначе формируем из отдельных переменных
    DATABASE_URL: str | None = None
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_USER: str = "filamenthub"
    POSTGRES_PASSWORD: str = "filamenthub"
    POSTGRES_DB: str = "filamenthub"
    DATABASE_ECHO: bool = False
    DATABASE_POOL_SIZE: int = 10
    DATABASE_MAX_OVERFLOW: int = 20
    DATABASE_POOL_TIMEOUT: int = 30  # seconds
    DATABASE_POOL_RECYCLE: int = 1800  # seconds (30 minutes)

    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"

    # Warnings and errors of every worker are summarised in Redis for the agent
    # (`/service/logs`). Groups whose message contains one of the noise patterns
    # are still kept, only marked as noise.
    AGENT_LOG_SINK_ENABLED: bool = True
    AGENT_LOG_NOISE_PATTERNS: list[str] = ["Failed to decode JWT token"]
    # Commit the running image was built from; set by scripts/deploy.sh.
    FH_BUILD_REVISION: str = "unknown"

    # Security
    SECRET_KEY: str
    # Protected stored fields have their own key so that rotating the one that signs
    # tokens does not make the data unreadable. Empty means "derive it from SECRET_KEY",
    # which is what every existing database was encrypted with.
    FIELD_ENCRYPTION_KEY: str = ""
    # Keys that may still be used to read, newest first. A key stays here until the
    # data written with it has been rewritten; without this list a rotation is a
    # one-way trip.
    FIELD_ENCRYPTION_PREVIOUS_KEYS: list[str] = []
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440  # 24 часа — не банк, удобство важнее
    REFRESH_TOKEN_EXPIRE_DAYS: int = 90  # 90 дней для refresh token
    PLUGIN_TOKEN_EXPIRE_MINUTES: int = 30
    # Hashing a password occupies a core for a fraction of a second, so a crowd
    # arriving at once queues on the processor rather than on the database.
    # Counted per worker process: four workers allow four times this many.
    PASSWORD_HASH_CONCURRENCY: int = 2
    PASSWORD_HASH_WAIT_SECONDS: float = 2.0
    # Argon2id cost, measured against the production machine: this costs 0.19s
    # there, less than the bcrypt it replaces, while asking an attacker for far
    # more than any of the OWASP minimum sets. The memory is claimed for the
    # duration of each hash, so the ceiling above also caps it: 64 MiB times the
    # workers times the number allowed at once.
    PASSWORD_ARGON2_MEMORY_KIB: int = 65536
    PASSWORD_ARGON2_TIME_COST: int = 3
    PASSWORD_ARGON2_PARALLELISM: int = 1

    # Rendering a quote takes a fifth of a second and reading a sliced model can
    # take eight, and both hold a core throughout. Same reasoning as above: a few
    # at a time, a short wait, then an honest answer. Reading a model is given a
    # longer wait because it is a deliberate act with a file already uploaded.
    PDF_RENDER_CONCURRENCY: int = 2
    PDF_RENDER_WAIT_SECONDS: float = 5.0
    # One per worker, not two: reading a sliced model takes seconds rather than
    # a fraction of one, and these numbers are per worker — four of them would
    # otherwise put eight multi-second scans on two cores at once.
    GCODE_PARSE_CONCURRENCY: int = 1
    GCODE_PARSE_WAIT_SECONDS: float = 15.0
    AUTH_WEB_MODE: str = "jwt"  # jwt | cookie | dual
    AUTH_ORCA_MODE: str = "bearer"  # bearer (reserved for explicit mode control)
    AUTH_ACCESS_COOKIE_NAME: str = "fh_access_token"
    AUTH_REFRESH_COOKIE_NAME: str = "fh_refresh_token"
    AUTH_CSRF_COOKIE_NAME: str = "fh_csrf_token"
    AUTH_CSRF_HEADER_NAME: str = "X-CSRF-Token"
    AUTH_COOKIE_PATH: str = "/"
    AUTH_COOKIE_DOMAIN: str | None = None
    AUTH_COOKIE_SECURE: bool = False
    AUTH_COOKIE_SAMESITE: str = "lax"  # lax | strict | none
    # Request-scoped auth region policy. GeoIP failures are handled fail-closed
    # by the resolver; development explicitly enables both OAuth providers.
    AUTH_REGION_MODE: Literal[
        "geoip",
        "static_ru",
        "static_intl",
        "development",
    ] = "geoip"
    GEOIP_COUNTRY_DB_PATH: str = "/app/data/geoip/dbip-country-lite.mmdb"
    AUTH_CLIENT_IP_HEADER: str = "X-FilamentHub-Client-IP"
    AUTH_TRUSTED_PROXY_NETWORKS: str = "172.30.0.10/32"
    # Operational/legal kill switch for Google OAuth and reCAPTCHA in INTL
    # authentication flows. Fail closed when the variable is absent.
    INTL_GOOGLE_SERVICES_ENABLED: bool = False

    # CORS
    CORS_ORIGINS: list[str] = [
        "http://localhost:3000",
        "http://localhost:5173",
        "http://localhost:8080",
        "https://filamenthub.ru",
        "https://www.filamenthub.ru",
        "https://filamenthub.club",
        "https://www.filamenthub.club",
    ]

    # Pagination
    DEFAULT_PAGE_SIZE: int = 50
    MAX_PAGE_SIZE: int = 100

    # Preset version history
    # Within this window, consecutive orca_sync edits by the same user fold
    # into the latest unlabeled version instead of creating a new one, so the
    # timeline isn't spammed when a user tweaks settings in the slicer.
    PRESET_VERSION_SQUASH_WINDOW_MINUTES: int = 10

    # File Upload
    MAX_UPLOAD_SIZE_MB: int = 50
    MAX_FILES_PER_REQUEST: int = 10  # Максимум файлов на одну заявку
    UPLOAD_DIR: str = "uploads"
    DATABASE_DUMP_DIR: str = "backups"
    BACKUP_PUBLIC_KEY: str = "backup-key.pub.asc"
    ALLOWED_PROOF_FILE_EXTENSIONS: list[str] = [".pdf", ".jpg", ".jpeg", ".png", ".doc", ".docx"]
    # Автоматическая очистка файлов от завершенных/отклоненных заявок через N дней
    CLEANUP_FILES_AFTER_DAYS: int = 30

    # OrcaSlicer bundles
    ORCA_SYSTEM_PRESETS_PATH: str = "docs/orca_bundles/system_presets"
    # Raw device reports are retained for a bounded number of accepted sync
    # versions. The latest state survives independently in sync_preset_states.
    ORCA_SYNC_HISTORY_RETENTION_VERSIONS: int = Field(default=100, ge=1, le=1000)

    # Distributions (downloadable files)
    DISTRIBUTIONS_DIR: str = "distributions"

    # QR codes
    QR_CODES_DIR: str = "uploads/qr_codes"  # Изображения QR-кодов для печати

    # reCAPTCHA v3
    RECAPTCHA_SECRET_KEY: str = ""  # Пустая строка = пропуск проверки (для разработки)
    RECAPTCHA_SCORE_THRESHOLD: float = 0.3

    # OAuth (empty = disabled)
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""
    YANDEX_CLIENT_ID: str = ""
    YANDEX_CLIENT_SECRET: str = ""

    # Email. Outgoing messages use the Russian SMTP relay; incoming messages are
    # delivered by the local mail server into INBOUND_MAIL_DIR.
    SMTP_HOST: str = "postbox.cloud.yandex.net"
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_TIMEOUT_SECONDS: int = 20
    EMAIL_SENDING_STALE_SECONDS: int = 300
    EMAIL_FROM: str = "noreply@filamenthub.ru"
    EMAIL_FROM_NAME: str = "FilamentHub"
    EMAIL_CONTACT: str = "support@filamenthub.ru"  # реальный ящик для ответов (не noreply)
    EMAIL_PARTNERSHIPS_FROM: str = "partners@filamenthub.ru"
    EMAIL_PR_FROM: str = "pr@filamenthub.ru"
    EMAIL_INBOUND_DOMAIN: str = ""  # e.g. reply.filamenthub.ru
    # Where the mail server drops delivered letters for the poller to pick up.
    INBOUND_MAIL_DIR: str = "/app/inbound_mail"
    INBOUND_MAIL_POLL_SECONDS: int = 30
    INBOUND_MAIL_CLAIM_TIMEOUT_SECONDS: int = 300
    INBOUND_MAIL_ORPHAN_GRACE_SECONDS: int = 3600
    INBOUND_MAIL_MAINTENANCE_SECONDS: int = 3600
    INBOUND_MAIL_STORED_RETENTION_DAYS: int = 365
    INBOUND_MAIL_FAILED_RETENTION_DAYS: int = 14
    INBOUND_MAIL_MAX_STORAGE_BYTES: int = 1024 * 1024 * 1024

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
    )

    @model_validator(mode="after")
    def build_database_url(self) -> "Settings":
        """Формируем DATABASE_URL из отдельных переменных с правильным экранированием пароля."""
        # ВСЕГДА формируем DATABASE_URL из отдельных переменных
        # с правильным URL-encoding пароля (для поддержки паролей с @, #, и т.д.)
        encoded_password = quote_plus(self.POSTGRES_PASSWORD)
        self.DATABASE_URL = (
            f"postgresql+asyncpg://{self.POSTGRES_USER}:{encoded_password}"
            f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )
        return self


# Global settings instance
settings = Settings()
