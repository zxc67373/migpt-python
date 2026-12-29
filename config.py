"""应用配置：全部通过 .env 读取，路径相对项目目录，便于整体迁移。"""

from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent

SYSTEM_PROMPT_SUFFIX = " 请用简洁的语言回答，不超过100字。"
SENTENCE_ENDINGS = set("。？！；?!;\n")

MISSING = "未配置"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        env_prefix="MIGPT_",
        extra="ignore",
        case_sensitive=False,
    )

    # 小米账号
    user_id: str = ""
    password: str = ""
    pass_token: str = ""
    speaker_did: str = ""

    # 大模型
    openai_base_url: str = "https://api.deepseek.com"
    openai_api_key: str = ""
    openai_model: str = "deepseek-chat"

    # 人设与触发
    ai_prefix: str = "让我来告诉你吧。"
    system_prompt: str = "你是一个智能助手，请根据用户的问题给出回答。"
    history_max_length: int = 10
    call_ai_keywords: str = "请,你"

    # 服务
    host: str = "127.0.0.1"
    port: int = 8005
    data_dir: str = "./data"
    log_dir: str = "./logs"
    log_level: str = "INFO"
    admin_token: str = ""
    dry_run: bool = False

    # 频率与 TTS
    poll_interval_seconds: float = 3
    session_check_seconds: float = 120
    tts_max_chunk: int = 120
    tts_min_chunk: int = 8
    tts_char_delay_ms: int = 220

    @property
    def data_path(self) -> Path:
        p = Path(self.data_dir)
        return p if p.is_absolute() else BASE_DIR / p

    @property
    def log_path(self) -> Path:
        p = Path(self.log_dir)
        return p if p.is_absolute() else BASE_DIR / p

    @property
    def env_path(self) -> Path:
        return BASE_DIR / ".env"

    @property
    def keywords(self) -> List[str]:
        return [k.strip() for k in self.call_ai_keywords.split(",") if k.strip()]

    @property
    def effective_system_prompt(self) -> str:
        base = self.system_prompt or ""
        if SYSTEM_PROMPT_SUFFIX.strip() in base:
            return base
        return base + SYSTEM_PROMPT_SUFFIX


@lru_cache
def get_settings() -> Settings:
    return Settings()
