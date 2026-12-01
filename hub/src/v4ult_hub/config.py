from pathlib import Path

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class HubSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="V4ULT_HUB_")

    vault_path: Path
    data_dir: Path  # holds index.sqlite and transcripts/
    token: str
    embed_model: str = "BAAI/bge-small-en-v1.5"
    host: str = "0.0.0.0"
    rest_port: int = 8765
    mcp_port: int = 8766
    debounce_s: float = 2.0
    human_edit_grace_s: float = 5.0
    allowed_clients: list[str] = ["10.10.10.1", "127.0.0.1"]
    dashboard_port: int = 8767
    dashboard_host: str = "127.0.0.1"
    dashboard_owner: str | None = None  # a Tailscale login; unset, there is no dashboard
    dashboard_static: Path | None = None
    # Web Push (scripts/gen_vapid_keys.py). Without both keys there are no notifications.
    vapid_public_key: str | None = None
    vapid_private_key: SecretStr | None = None
    vapid_subject: str = "mailto:hub@example.com"  # push services require a contact
    ollama_url: str = "http://10.10.10.1:11434"  # the desktop: the laptop has no GPU
    ollama_model: str = "gemma4-12b-otto:latest"
    ollama_timeout_s: float = 180.0  # per part of a note, a cold model load included

    # iCloud Calendar, read only: the Apple ID and an app-specific password. Without both
    # there is no calendar.
    icloud_user: SecretStr | None = None
    icloud_app_password: SecretStr | None = None

    @field_validator("dashboard_static", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        return None if value == "" else value  # Path("") would serve the working directory
