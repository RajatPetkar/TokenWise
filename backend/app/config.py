from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[1]


Provider = Literal["openai", "gemini", "anthropic", "xai", "deepseek"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore", env_ignore_empty=True)
    database: Path = ROOT / "tokenwise.sqlite3"
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_models: Path = Path.home() / ".ollama/models"
    ollama_model: str = "qwen2.5:7b"
    cloud_provider: Provider = "openai"
    openai_model: str = "gpt-4.1-mini"
    openai_api_key: SecretStr = SecretStr("")
    openai_input_per_million: float | None = Field(None, ge=0)
    openai_output_per_million: float | None = Field(None, ge=0)
    gemini_model: str = ""
    gemini_api_key: SecretStr = SecretStr("")
    gemini_input_per_million: float | None = Field(None, ge=0)
    gemini_output_per_million: float | None = Field(None, ge=0)
    anthropic_model: str = ""
    anthropic_api_key: SecretStr = SecretStr("")
    anthropic_input_per_million: float | None = Field(None, ge=0)
    anthropic_output_per_million: float | None = Field(None, ge=0)
    xai_model: str = ""
    xai_api_key: SecretStr = SecretStr("")
    xai_input_per_million: float | None = Field(None, ge=0)
    xai_output_per_million: float | None = Field(None, ge=0)
    deepseek_model: str = ""
    deepseek_api_key: SecretStr = SecretStr("")
    deepseek_input_per_million: float | None = Field(None, ge=0)
    deepseek_output_per_million: float | None = Field(None, ge=0)

    def profile(self, provider: Provider | None = None):
        name = provider or self.cloud_provider
        return {field: getattr(self, f"{name}_{field}") for field in
                ("model", "api_key", "input_per_million", "output_per_million")}


settings = Settings()
