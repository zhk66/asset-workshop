from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "asset-workshop"
    app_env: str = "dev"
    debug: bool = True
    secret_key: str = "dev-secret-key-change-me"
    access_token_expire_minutes: int = 720
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    database_url: str = (
        "postgresql+asyncpg://aw_admin:aw_dev_pass_change_me@192.168.139.128:5432/asset_workshop"
    )
    db_pool_size: int = 10
    db_max_overflow: int = 20

    redis_url: str = "redis://:aw_redis_pass_change_me@192.168.139.128:6379/0"

    s3_endpoint_url: str = "http://192.168.139.128:9000"
    s3_public_endpoint_url: str = "http://192.168.139.128:9000"
    s3_access_key: str = "aw_minio"
    s3_secret_key: str = "aw_minio_pass_change_me"
    s3_bucket: str = "asset-workshop"
    s3_region: str = "us-east-1"

    llm_provider: str = "mock"
    llm_api_base: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    llm_api_key: str = ""
    llm_model: str = "qwen-plus"
    vision_model: str = "qwen3-vl-plus"
    image_model: str = "z-image-turbo"
    tts_provider: str = "mock"
    tts_model: str = "qwen3-tts-flash"
    tts_voice: str = "Cherry"
    lipsync_provider: str = "mock"

    tencent_ads_client_id: str = ""
    tencent_ads_client_secret: str = ""
    tencent_ads_access_token: str = ""
    tencent_ads_webhook_secret: str = "aw-tencent-webhook-dev-secret"
    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"
    local_gpu_enabled: bool = True
    local_models_dir: str = r"D:\AGY_Work\models"
    whisper_model_size: str = "small"
    demucs_model: str = "htdemucs"
    arq_max_jobs: int = 3
    arq_queue_name: str = "aw:batch_queue"
    feishu_webhook_url: str = ""
    idle_warning_hours: int = 48
    cleanup_retention_days: int = 20


@lru_cache
def get_settings() -> Settings:
    return Settings()
