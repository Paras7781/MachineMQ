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

    SECRET_KEY: str = "dev-only-change-me-in-production-at-least-32-chars"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 480
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    COOKIE_SECURE: bool = False
    CORS_ORIGINS: str = "http://localhost:5173,http://localhost:3000,http://127.0.0.1:5173"
    LOGIN_RATE_LIMIT_MAX_ATTEMPTS: int = 10
    LOGIN_RATE_LIMIT_WINDOW_SECONDS: int = 300

    DATABASE_URL: str = "sqlite:///./storage/machinaiq_dev.db"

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

    @field_validator("SECRET_KEY")
    @classmethod
    def validate_secret_length(cls, v: str) -> str:
        if len(v) < 32:
            raise ValueError("SECRET_KEY must be at least 32 characters long")
        return v

    @model_validator(mode="after")
    def validate_production_security(self) -> "Settings":
        if self.APP_ENV.lower() == "production":
            if "dev-only" in self.SECRET_KEY or self.SECRET_KEY.startswith("change-me"):
                raise ValueError("Production mode forbids default development SECRET_KEY")
            if self.OPENAPI_ENABLED:
                raise ValueError("Production mode should disable public OpenAPI documentation (OPENAPI_ENABLED=false)")
            if self.DATABASE_URL.startswith("sqlite"):
                raise ValueError("Production mode requires PostgreSQL DATABASE_URL")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()

