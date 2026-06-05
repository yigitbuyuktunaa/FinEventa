import os
from dataclasses import dataclass

DEFAULT_API_URL = "http://localhost:8000"


@dataclass(frozen=True)
class Config:
    api_url: str
    api_key: str


def load_config() -> Config:
    api_key = os.environ.get("FINEVENTA_API_KEY", "")
    if not api_key:
        raise ValueError(
            "FINEVENTA_API_KEY is not set. Create one with "
            "'python -m app.cli create-key' in your FinEventa API instance."
        )
    api_url = os.environ.get("FINEVENTA_API_URL", DEFAULT_API_URL).rstrip("/")
    return Config(api_url=api_url, api_key=api_key)
