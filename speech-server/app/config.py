import os
from typing import Optional
from pydantic import Field

try:
    from pydantic_settings import BaseSettings, SettingsConfigDict

    class Settings(BaseSettings):
        model_config = SettingsConfigDict(
            env_file=".env",
            env_file_encoding="utf-8",
            extra="ignore",
        )

        # Indic-Transcribe: a local folder made by scripts/download_model.py.
        MODEL_NAME_OR_PATH: str = Field(default="../models/indic-transcribe-flex")
        # "indic-transcribe" (default), "faster-whisper", "indic-conformer", "fake"
        MODEL_BACKEND: str = Field(default="indic-transcribe")
        DEVICE: str = Field(default="auto")  # "cuda", "cpu", "auto"
        COMPUTE_TYPE: str = Field(default="auto")  # "float16", "int8", "float32", "auto"
        SPEECH_SERVER_TOKEN: Optional[str] = Field(default=None)
        PORT: int = Field(default=8090)
        HOST: str = Field(default="0.0.0.0")
        MAX_CONCURRENT_TRANSCRIPTIONS: int = Field(default=10)
        # Indic-Transcribe only (see app/engine/indic_transcribe.py):
        TRANSCRIBE_MODE: str = Field(default="mixed")  # "mixed" (Flex), "native", "romanized"
        USE_CACHE: bool = Field(default=True)  # False only with transformers 5.x (cache bug there)
        MAX_NEW_TOKENS: int = Field(default=256)
        ENGLISH_SHARE: float = Field(default=1.0)  # this share of Latin-letter words -> English

except ImportError:
    from pydantic import BaseModel

    class Settings(BaseModel):
        MODEL_NAME_OR_PATH: str = os.getenv("MODEL_NAME_OR_PATH", "../models/indic-transcribe-flex")
        MODEL_BACKEND: str = os.getenv("MODEL_BACKEND", "indic-transcribe")
        DEVICE: str = os.getenv("DEVICE", "auto")
        COMPUTE_TYPE: str = os.getenv("COMPUTE_TYPE", "auto")
        SPEECH_SERVER_TOKEN: Optional[str] = os.getenv("SPEECH_SERVER_TOKEN") or None
        PORT: int = int(os.getenv("PORT", "8090"))
        HOST: str = os.getenv("HOST", "0.0.0.0")
        MAX_CONCURRENT_TRANSCRIPTIONS: int = int(os.getenv("MAX_CONCURRENT_TRANSCRIPTIONS", "10"))
        TRANSCRIBE_MODE: str = os.getenv("TRANSCRIBE_MODE", "mixed")
        USE_CACHE: bool = os.getenv("USE_CACHE", "true").lower() in ("1", "true", "yes")
        MAX_NEW_TOKENS: int = int(os.getenv("MAX_NEW_TOKENS", "256"))
        ENGLISH_SHARE: float = float(os.getenv("ENGLISH_SHARE", "1.0"))


settings = Settings()


def get_settings() -> Settings:
    return settings

