import os
import secrets
from enum import Enum
from functools import lru_cache
from typing import Annotated
from urllib.parse import quote

import bcrypt
from loguru import logger as log
from pydantic import (
    BeforeValidator,
    EmailStr,
    Field,
    TypeAdapter,
    ValidationInfo,
    computed_field,
    field_validator,
)
from pydantic.networks import HttpUrl, PostgresDsn
from pydantic_settings import BaseSettings

HttpUrlStr = Annotated[
    str,
    BeforeValidator(
        lambda value: str(TypeAdapter(HttpUrl).validate_python(value) if value else "")
    ),
]


class MonitoringTypes(str, Enum):
    """Configuration options for monitoring."""

    NONE = ""
    SENTRY = "sentry"


class OtelSettings(BaseSettings):
    """Inherited OpenTelemetry specific settings (monitoring).

    These mostly set environment variables set by the OTEL SDK.
    """

    LOG_LEVEL: str | None = Field(default="INFO", exclude=True)

    @computed_field
    @property
    def otel_log_level(self) -> str | None:
        """Set OpenTelemetry log level based on main app log level."""
        log_level = (self.LOG_LEVEL or "INFO").lower()
        # NOTE setting to DEBUG makes very verbose for every library
        os.environ["OTEL_LOG_LEVEL"] = log_level
        return log_level

    @computed_field
    @property
    def otel_service_name(self) -> HttpUrlStr | None:
        """Set OpenTelemetry service name for traces."""
        service_name = "unknown"
        if self.DOMAIN:
            # Return domain with underscores
            service_name = self.FMTM_DOMAIN.replace(".", "_")
            # Export to environment for OTEL instrumentation
            os.environ["OTEL_SERVICE_NAME"] = service_name
        return service_name

    @computed_field
    @property
    def otel_python_excluded_urls(self) -> str | None:
        """Set excluded URLs for Python instrumentation."""
        endpoints = "__lbheartbeat__,docs,openapi.json"
        os.environ["OTEL_PYTHON_EXCLUDED_URLS"] = endpoints

        return endpoints

    @computed_field
    @property
    def otel_python_log_correlation(self) -> str | None:
        """Set log correlation for OpenTelemetry Python spans."""
        value = "true"
        os.environ["OTEL_PYTHON_LOG_CORRELATION"] = value
        return value


class SentrySettings(OtelSettings):
    """Optional Sentry OpenTelemetry specific settings (monitoring)."""

    SENTRY_DSN: HttpUrlStr


class Settings(BaseSettings):
    """Main settings class, defining environment variables."""

    APP_NAME: str = "Drone Tasking Manager"
    DEBUG: bool = False
    LOG_LEVEL: str = "INFO"
    API_PREFIX: str = "/api"

    EXTRA_CORS_ORIGINS: str | list[str] | None = []
    FRONTEND_WEB_APP_PORT: int = 3040

    @field_validator("EXTRA_CORS_ORIGINS", mode="before")
    @classmethod
    def assemble_cors_origins(
        cls,
        val: str | list[str],
        info: ValidationInfo,
    ) -> list[str] | str:
        """Build and validate CORS origins list.

        By default, the deployment origin derived from DOMAIN + DEBUG is included.
        If EXTRA_CORS_ORIGINS is set, the provided URLs are appended.
        """
        # Always include the public origin so the frontend can call the API.
        domain = info.data.get("DOMAIN")
        debug = bool(info.data.get("DEBUG"))
        port = info.data.get("FRONTEND_WEB_APP_PORT") or 3040

        default_origins: list[str] = []

        if domain:
            scheme = "http" if debug else "https"
            # The API domain (only needed if frontend deployed via subpath)
            default_origins.append(f"{scheme}://{domain}")
            # If the backend DOMAIN is api.X, also allow the frontend at X
            if domain.startswith("api."):
                frontend_domain = domain[len("api.") :]
                default_origins.append(f"{scheme}://{frontend_domain}")

        # Dev-friendly defaults: include localhost + 127.0.0.1 for the frontend port.
        # This helps when DOMAIN is set but you still access via a different host alias.
        if debug:
            default_origins.extend(
                [
                    f"http://localhost:{port}",
                    f"http://127.0.0.1:{port}",
                ]
            )

        # Final fallback (no DOMAIN set)
        if not default_origins:
            default_origins = [
                f"http://localhost:{port}",
                f"http://127.0.0.1:{port}",
            ]

        # De-dup while preserving order
        seen: set[str] = set()
        default_origins = [o for o in default_origins if not (o in seen or seen.add(o))]

        if val is None:
            return default_origins

        if isinstance(val, str):
            default_origins += [i.strip() for i in val.split(",") if i.strip()]
            return default_origins

        elif isinstance(val, list):
            default_origins += val
            return default_origins

    SECRET_KEY: str = secrets.token_urlsafe(32)

    POSTGRES_HOST: str | None = "db"
    POSTGRES_USER: str | None = "dtm"
    POSTGRES_PASSWORD: str | None = "dtm"
    POSTGRES_DB: str | None = "dtm_db"

    DTM_DB_URL: PostgresDsn | None = None

    @field_validator("DTM_DB_URL", mode="after")
    @classmethod
    def assemble_db_connection(cls, v: str | None, info: ValidationInfo) -> PostgresDsn:
        """Build Postgres connection from environment variables."""
        if isinstance(v, str):
            return v
        pg_url = PostgresDsn.build(
            scheme="postgresql",
            username=info.data.get("POSTGRES_USER"),
            password=info.data.get("POSTGRES_PASSWORD"),
            host=info.data.get("POSTGRES_HOST"),
            path=info.data.get("POSTGRES_DB", ""),
        )
        return pg_url

    # DOMAIN: host[:port] (no scheme), e.g. "drone-tm.example.com" or "localhost:3040"
    DOMAIN: str | None = None

    @computed_field
    @property
    def PUBLIC_BASE_URL(self) -> HttpUrlStr:
        """Public origin of the deployment (scheme + host), derived from DOMAIN + DEBUG."""
        if self.DOMAIN:
            # Domain set unset, defaults to "http" when DEBUG else "https".
            scheme = "http" if self.DEBUG else "https"
            return f"{scheme}://{self.DOMAIN}"
        # Local dev default (frontend dev server)
        return f"http://localhost:{self.FRONTEND_WEB_APP_PORT}"

    # Override when the frontend host cannot be derived from DOMAIN.
    FRONTEND_DOMAIN: str | None = None

    @computed_field
    @property
    def PUBLIC_FRONTEND_URL(self) -> HttpUrlStr:
        if self.FRONTEND_DOMAIN:
            scheme = "http" if self.DEBUG else "https"
            return f"{scheme}://{self.FRONTEND_DOMAIN}"
        if self.DOMAIN and self.DOMAIN.startswith("api."):
            scheme = "http" if self.DEBUG else "https"
            return f"{scheme}://{self.DOMAIN[len('api.') :]}"
        return self.PUBLIC_BASE_URL

    # Internal backend URL for Docker-internal services (webhooks from ODM, etc.)
    BACKEND_URL_INTERNAL: str = "http://backend:8000"
    # Optional shared secret for the ScaleODM webhook, checked against the
    # ?token= query param.
    SCALEODM_WEBHOOK_SECRET: str | None = None

    @computed_field
    @property
    def SCALEODM_WEBHOOK_URL(self) -> str:
        """Callback URL passed to ScaleODM on submit. The secret rides as a
        ?token= param because ScaleODM POSTs the stored URL verbatim."""
        base = f"{self.BACKEND_URL_INTERNAL}{self.API_PREFIX}/integrations/scaleodm/webhook"
        if self.SCALEODM_WEBHOOK_SECRET:
            return f"{base}?token={quote(self.SCALEODM_WEBHOOK_SECRET, safe='')}"
        return base

    # ODM (ScaleODM) API endpoint
    ODM_ENDPOINT: str | None = "http://host.docker.internal:31100"
    # Larger runs tend to exhaust the cluster or hit ScaleODM's 48 hour deadline.
    ODM_MAX_IMAGES: int = 5000
    # In-cluster S3 endpoint passed to ScaleODM workflow pods.
    # Needed when the browser-facing S3 hostname differs from what
    # workflow pods can resolve (self-hosted MinIO/RustFS).
    SCALEODM_S3_ENDPOINT: str | None = None
    QGIS_URL: str | None = "http://qgis:8080"

    # OpenAerialMap prefilled handoff.
    OAM_UPLOADER_URL: str = "https://upload.imagery.hotosm.org"
    OAM_STAC_API_URL: str = "https://api.imagery.hotosm.org/stac"
    OAM_STAC_BROWSER_URL: str = "https://api.imagery.hotosm.org/browser"
    OAM_BROWSE_URL: str = "https://imagery.hotosm.org"
    OAM_STAC_COLLECTION: str = "openaerialmap"
    # Terrain-following DEM, served from OAM ingested GLO-30 dataset
    OAM_RASTER_API_URL: str = "https://api.imagery.hotosm.org/raster"
    DEM_STAC_COLLECTION: str = "cop-dem-glo-30"
    # Covers OAM queueing and server-side download.
    OAM_SOURCE_URL_EXPIRY_HOURS: int = 24
    DRAGONFLY_DSN: str = "redis://dragonfly:6379/0"

    # - S3_ENDPOINT: endpoint used by the backend and workers.
    # - S3_ENDPOINT_UPLOAD: endpoint used for presigned uploads (browser calls this; can be S3 TA).
    # - S3_ENDPOINT_DOWNLOAD: endpoint used for browser downloads/display (can be CloudFront).
    S3_ACCESS_KEY: str | None = ""
    S3_SECRET_KEY: str | None = ""
    S3_BUCKET_NAME: str = "dtm-bucket"
    S3_ENDPOINT: str | None = None
    # Browser-facing endpoints (optional; derived from S3_ENDPOINT if unset).
    S3_ENDPOINT_UPLOAD: str | None = None
    S3_ENDPOINT_DOWNLOAD: str | None = None

    def model_post_init(self, __context, /) -> None:
        """Derive S3 endpoint defaults."""
        if not self.S3_ENDPOINT:
            self.S3_ENDPOINT = self.S3_ENDPOINT_UPLOAD
        if not self.S3_ENDPOINT_UPLOAD:
            self.S3_ENDPOINT_UPLOAD = self.S3_ENDPOINT
        if not self.S3_ENDPOINT_DOWNLOAD:
            self.S3_ENDPOINT_DOWNLOAD = self.S3_ENDPOINT_UPLOAD

    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 60 * 24 * 1  # 1 day
    REFRESH_TOKEN_EXPIRE_MINUTES: int = 60 * 60 * 24 * 8  # 8 day
    RESET_PASSWORD_TOKEN_EXPIRE_MINUTES: int = 5

    # Authentication Provider Switch
    # Options: "legacy" (Google OAuth) or "hanko" (Hanko SSO)
    AUTH_PROVIDER: str = "legacy"

    # Legacy Google OAuth (when AUTH_PROVIDER="legacy")
    GOOGLE_CLIENT_ID: str | None = None
    GOOGLE_CLIENT_SECRET: str | None = None
    GOOGLE_LOGIN_REDIRECT_URI: str = "http://localhost:8000"

    # Hanko SSO (when AUTH_PROVIDER="hanko")
    HANKO_API_URL: str | None = None
    COOKIE_DOMAIN: str | None = None
    # This var is perhaps poorly named, but is necessary for the underlying
    # osm_auth lib that includes all the unified HOT login endpoints.
    # The variable must match that already set in the HOT login backend deployment.
    COOKIE_SECRET: str | None = None

    MONITORING: MonitoringTypes | None = None

    @computed_field
    @property
    def monitoring_config(self) -> SentrySettings | None:
        """Get the monitoring configuration."""
        if self.MONITORING == MonitoringTypes.SENTRY:
            return SentrySettings(LOG_LEVEL=self.LOG_LEVEL)
        return None

    # SMTP Configurations
    SMTP_TLS: bool = True
    SMTP_SSL: bool = False
    SMTP_PORT: int = 587
    SMTP_HOST: str | None = None
    SMTP_USER: str | None = None
    SMTP_PASSWORD: str | None = None
    EMAILS_FROM_EMAIL: EmailStr | None = None
    EMAILS_FROM_NAME: str | None = "Drone Tasking Manager"

    @field_validator("EMAILS_FROM_EMAIL", mode="before")
    @classmethod
    def empty_email_to_none(cls, v):
        """Treat empty strings from env files as unset for optional EmailStr fields."""
        if v == "" or v is None:
            return None
        return v

    @computed_field
    @property
    def emails_enabled(self) -> bool:
        return bool(self.SMTP_HOST and self.EMAILS_FROM_EMAIL)


@lru_cache
def get_settings():
    """Cache settings when accessed throughout app."""
    _settings = Settings()
    if _settings.DEBUG:
        log.info(f"Loaded settings: {_settings.model_dump()}")
    return _settings


settings = get_settings()


def get_password_hash(password: str) -> str:
    salt = bcrypt.gensalt()
    hashed_password = bcrypt.hashpw(password.encode("utf-8"), salt)
    return hashed_password.decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return bcrypt.checkpw(
        plain_password.encode("utf-8"), hashed_password.encode("utf-8")
    )
