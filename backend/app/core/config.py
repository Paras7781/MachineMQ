from functools import lru_cache
from pathlib import Path
from typing import List
from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "MachinaIQ"
    APP_ENV: str = "development"
    COMPANY_NAME: str = "Precision Mechanical Works"
    COMPANY_TIMEZONE: str = "Asia/Kolkata"

    SECRET_KEY: str = "machinaiq-internal-config-no-individual-auth"
    WORKSPACE_PASSCODE: str = ""
    OWNER_ADMIN_USERNAME: str = ""
    OWNER_ADMIN_PASSWORD: str = ""
    OWNER_ADMIN_EMAIL: str = ""
    OWNER_ADMIN_FULL_NAME: str = "Application Owner"
    OWNER_CONTACT_INFO: str = "Contact your MachinaIQ provider to renew or activate your license."
    DEFAULT_CLIENT_USERNAME: str = ""
    DEFAULT_CLIENT_PASSWORD: str = ""
    SESSION_TTL_HOURS: int = 24
    CORS_ORIGINS: str = "http://localhost:5173,http://localhost:3000,http://127.0.0.1:5173"
    WRITE_RATE_LIMIT_MAX_REQUESTS: int = 120
    WRITE_RATE_LIMIT_WINDOW_SECONDS: int = 60

    DATABASE_URL: str = "sqlite:///./storage/machinaiq_dev.db"
    FRONTEND_DIST_DIR: str = ""

    STORAGE_ROOT: str = "./storage"
    REPORT_AUTO_REGENERATE_DEFAULT: bool = True
    REPORT_DEBOUNCE_SECONDS: int = 2
    OPTIONAL_NETWORK_SHARE_PATH: str = ""
    REFERENCE_WORKBOOK_PATH: str = ""

    BACKUP_RETENTION_DAYS: int = 30
    BACKUP_SCHEDULE_CRON: str = "0 2 * * *"

    BACKEND_HOST: str = "0.0.0.0"
    BACKEND_PORT: int = 8000
    LOG_LEVEL: str = "INFO"
    OPENAPI_ENABLED: bool = True

    # Transactional email delivery (optional; never fakes delivery when unconfigured)
    # EMAIL_PROVIDER: "auto" | "brevo_api" | "smtp" | "none"
    # Render Free blocks outbound SMTP ports 25/465/587, so "brevo_api" (HTTPS 443) is recommended on Render.
    APP_PUBLIC_URL: str = ""
    EMAIL_PROVIDER: str = "auto"
    EMAIL_FROM_EMAIL: str = ""
    EMAIL_FROM_NAME: str = ""
    EMAIL_TIMEOUT_SECONDS: int = 15
    BREVO_API_KEY: str = ""
    BREVO_API_URL: str = "https://api.brevo.com/v3/smtp/email"
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_USE_TLS: bool = True
    SMTP_USE_SSL: bool = False
    SMTP_FROM_EMAIL: str = ""
    SMTP_FROM_NAME: str = "MachinaIQ"
    ACTIVATION_TOKEN_TTL_HOURS: int = 48
    PASSWORD_RESET_TOKEN_TTL_MINUTES: int = 60
    EMAIL_VERIFY_TOKEN_TTL_HOURS: int = 24

    @property
    def cors_origins_list(self) -> List[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @property
    def storage_path(self) -> Path:
        return Path(self.STORAGE_ROOT).resolve()

    @property
    def reports_path(self) -> Path:
        return self.storage_path / "reports"

    @property
    def templates_path(self) -> Path:
        return self.storage_path / "templates"

    @property
    def backups_path(self) -> Path:
        return self.storage_path / "backups"

    @field_validator("DATABASE_URL")
    @classmethod
    def normalize_database_url(cls, v: str) -> str:
        # Cloud PostgreSQL providers (Render, Neon, Railway) emit postgres:// or postgresql://.
        # SQLAlchemy needs the explicit psycopg v3 driver prefix since psycopg2 is not installed.
        if v.startswith("postgres://"):
            return "postgresql+psycopg://" + v[len("postgres://") :]
        if v.startswith("postgresql://"):
            return "postgresql+psycopg://" + v[len("postgresql://") :]
        return v

    @model_validator(mode="after")
    def validate_production_security(self) -> "Settings":
        if self.WORKSPACE_PASSCODE.strip() and len(self.WORKSPACE_PASSCODE.strip()) < 4:
            raise ValueError("WORKSPACE_PASSCODE must be at least 4 characters")
        if self.APP_ENV.lower() == "production":
            if self.OPENAPI_ENABLED:
                raise ValueError("Production mode should disable public OpenAPI documentation (OPENAPI_ENABLED=false)")
            if self.DATABASE_URL.startswith("sqlite"):
                raise ValueError("Production mode requires PostgreSQL DATABASE_URL")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()

