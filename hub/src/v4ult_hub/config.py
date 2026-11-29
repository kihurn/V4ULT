from pathlib import Path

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
