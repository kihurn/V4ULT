from pathlib import Path
from typing import Literal

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class HubSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="V4ULT_HUB_")

    vault_path: Path
    data_dir: Path  # holds index.sqlite and transcripts/
    token: str
    embed_model: str = "BAAI/bge-small-en-v1.5"
    # Re-scores search candidates for agents; empty turns re-ranking off.
    rerank_model: str = "jinaai/jina-reranker-v1-tiny-en"
    host: str = "0.0.0.0"
    rest_port: int = 8765
    mcp_port: int = 8766
    debounce_s: float = 2.0
    human_edit_grace_s: float = 5.0
    allowed_clients: list[str] = ["10.10.10.1", "127.0.0.1"]
    # MCP only: agents' memory writes wait for the user to accept. REST stays direct.
    agent_inbox: bool = True
    dashboard_port: int = 8767
    dashboard_host: str = "127.0.0.1"
    dashboard_owner: str | None = None  # a Tailscale login; unset, there is no dashboard
    dashboard_static: Path | None = None
    # Web Push (scripts/gen_vapid_keys.py). Without both keys there are no notifications.
    vapid_public_key: str | None = None
    vapid_private_key: SecretStr | None = None
    vapid_subject: str = "mailto:hub@example.com"  # push services require a contact

    # The local model "Clean up" asks about headings and the like (the hub machine's own
    # Ollama). An empty name turns it off: rules only.
    format_model: str = "granite4.1:3b"
    format_url: str = "http://127.0.0.1:11434"
    format_num_gpu: int = 0  # 0: CPU only

    # Organise: "lines" asks the model about one line at a time (the default); "plan" asks it
    # for one plan of the whole note. An empty model name means format_model.
    organise_mode: Literal["lines", "plan"] = "lines"
    organise_model: str = ""
    organise_url: str = ""  # empty means format_url; the desktop's Ollama, say
    # Sent as "Authorization: Bearer ..." when organise_url is a gateway that wants a key.
    organise_key: SecretStr | None = None
    organise_num_gpu: int | None = None  # None means format_num_gpu
    organise_ctx: int = 8192  # tokens the model is given for a plan
    organise_budget_s: float = 150.0  # the dashboard waits 180 s for the whole request

    # NVIDIA's hosted chat API for Organise (always in plan mode), Clean up and Ask, with private
    # details hidden first. Notes about people and other private ones are never sent (cloud.py).
    # No key: nothing is ever sent, and the local models above and below are used.
    cloud_key: SecretStr | None = None
    cloud_url: str = "https://integrate.api.nvidia.com/v1"
    cloud_model: str = "nvidia/nemotron-3-ultra-550b-a55b"
    cloud_budget_s: float = 60.0

    # Ask your notes: a local model answers from search hits. An empty model turns it off (the
    # answer is then the matching notes). An empty URL means format_url.
    ask_model: str = "qwen3.5:4b"
    ask_url: str = ""
    ask_budget_s: float = 90.0

    # iCloud Calendar: the Apple ID and an app-specific password. Without both there is
    # no calendar.
    icloud_user: SecretStr | None = None
    icloud_app_password: SecretStr | None = None
    # Where a new event goes unless it names a calendar; else the first writable one.
    calendar_default: str = "Events"

    @field_validator("dashboard_static", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        return None if value == "" else value  # Path("") would serve the working directory
