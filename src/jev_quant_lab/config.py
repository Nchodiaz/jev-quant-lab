from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    massive_api_key: str | None = None
    massive_s3_access_key: str | None = None
    massive_s3_secret_key: str | None = None
    massive_s3_endpoint: str = "https://files.massive.com"
    massive_s3_bucket: str = "flatfiles"
    typesafe_api_key: str | None = None
    data_dir: Path = Path("./data")
    app_timezone: str = "America/New_York"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
