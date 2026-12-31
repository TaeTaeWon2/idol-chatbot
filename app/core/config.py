"""과제 폴더를 기준으로 경로를 정합니다."""

from datetime import timedelta, timezone
from os import getenv
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_DIR / "data"
DB_PATH = Path(getenv("IDOL_DB_PATH", str(PROJECT_DIR / "idol.db")))
PROFILES_DIR = DATA_DIR / "profiles"
PROFILE_URL_PREFIX = "/profiles"
SESSION_TTL_SECONDS = 60 * 60
PHOTOS_DIR = PROJECT_DIR / "photos"
PHOTO_URL_PREFIX = "/photos"
KST = timezone(timedelta(hours=9), "KST")


def find_env_file() -> Path | None:
    for directory in (PROJECT_DIR, *PROJECT_DIR.parents):
        env_file = directory / ".env"
        if (directory / "uv.lock").is_file() and env_file.is_file():
            return env_file
    return None


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=find_env_file(),
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,
    )

    upstage_api_key: SecretStr | None = None


class DeploymentSettings(BaseSettings):
    model_config = Settings.model_config

    deployment_mode: bool = False
    service_api_key: SecretStr | None = None
    manager_password: SecretStr | None = None
    photo_generation_enabled: bool = True
    git_sha: str = "unknown"
    deployed_at: str = "unknown"

    def validate_deployment_secrets(self) -> None:
        if self.deployment_mode:
            for name in ("service_api_key", "manager_password"):
                secret = getattr(self, name)
                if secret is None or not secret.get_secret_value().strip():
                    raise RuntimeError(f"{name.upper()} 환경변수를 설정해 주세요.")
