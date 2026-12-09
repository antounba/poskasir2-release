"""Application configuration backed by Pydantic Settings."""

from functools import lru_cache
from pathlib import Path
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_ENV: str = "development"
    APP_VERSION: str = "2.8.18-v2"
    HOST: str = "0.0.0.0"
    PORT: int = 8000

    DATABASE_URL: str = "postgresql+psycopg://postgres:postgres@127.0.0.1:5432/poskasir_v2"

    API_SECRET_KEY: str = ""
    JWT_SECRET: str = ""
    JWT_EXPIRES_MINUTES: int = 1440
    ALLOW_LEGACY_PLAINTEXT_UPGRADE: bool = True

    CORS_ORIGINS: str = "*"
    UPLOAD_DIR: str = "uploads"
    BACKUP_DIR: str = "backups"
    FRONTEND_URL: str = "http://localhost:5173"

    LICENSE_ENFORCE: bool = False
    LICENSE_TRIAL_DAYS: int = 14
    LICENSE_SERVER_URL: str = "https://sl.arscomcopy.com"
    LICENSE_MACHINE_SEED: str = ""
    UPDATE_MANIFEST_URL: str = ""
    GITHUB_REPO: str = "antounba/poskasir2-release"

    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""
    GOOGLE_REDIRECT_URI: str = ""
    GOOGLE_TOKEN_ENCRYPTION_KEY: str = ""
    DANA_PUBLIC_KEY: str = ""

    @field_validator("APP_VERSION", mode="before")
    @classmethod
    def force_code_version(cls, _value: str) -> str:
        return cls.model_fields["APP_VERSION"].default

    @field_validator("CORS_ORIGINS")
    @classmethod
    def normalize_cors(cls, value: str) -> str:
        return (value or "*").strip()

    @property
    def cors_origin_list(self) -> list[str]:
        if self.CORS_ORIGINS == "*":
            return ["*"]
        return [item.strip() for item in self.CORS_ORIGINS.split(",") if item.strip()]

    @property
    def upload_path(self) -> Path:
        return Path(self.UPLOAD_DIR)

    @property
    def backup_path(self) -> Path:
        return Path(self.BACKUP_DIR)

    def validate_runtime_secrets(self) -> None:
        """Fail fast in production when required cryptographic secrets are unset."""
        if self.APP_ENV.lower() == "production":
            if not self.JWT_SECRET or len(self.JWT_SECRET) < 16:
                raise RuntimeError("JWT_SECRET wajib diisi minimal 16 karakter pada mode production.")
            if not self.API_SECRET_KEY or len(self.API_SECRET_KEY) < 12:
                raise RuntimeError("API_SECRET_KEY wajib diisi minimal 12 karakter pada mode production.")


@lru_cache
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
