from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str = "postgresql+psycopg://pipeline:pipeline@localhost:5432/pipeline"
    secret_key: str = "dev-secret"
    access_token_minutes: int = 720
    cors_origins: str = "http://localhost:5173"
    s3_endpoint: str = "http://localhost:9000"
    s3_access_key: str = "minio"
    s3_secret_key: str = "minio12345"
    s3_bucket: str = "assets"
    storage_backend: str = "local"   # local | s3
    local_path: str = "/data/assets"


settings = Settings()
