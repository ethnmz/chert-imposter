"""Settings read from the environment (.env). Never hardcode secrets here."""

import os

from dotenv import load_dotenv
from pydantic import BaseModel


class Settings(BaseModel):
    """One field per variable in .env.example, lowercased."""

    anthropic_api_key: str = ""
    chert_tenant_slug: str = ""
    chert_signing_secret: str = ""
    chert_phone_number: str = ""
    chert_project_id: str = ""
    chert_facetime_api_key: str = ""
    chert_facetime_line_id: str = ""
    livekit_url: str = ""
    livekit_api_key: str = ""
    livekit_api_secret: str = ""
    agent_name: str = ""
    eleven_api_key: str = ""

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        return cls(**{name: os.environ.get(name.upper(), "") for name in cls.model_fields})

    def missing(self) -> list[str]:
        """Names of the environment variables that are unset or empty."""
        return [name.upper() for name, value in self if not value]
