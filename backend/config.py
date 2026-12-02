from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    DATABASE_URL: str = "sqlite:///./app.db"
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 10
    DB_POOL_PRE_PING: bool = True
    DB_POOL_RECYCLE: int = 1800
    API_HOST: str = "0.0.0.0"
    API_PORT: int = 8000
    DEBUG: bool = False

    # Comma-separated browser origins allowed to call the public API.
    # Keep this explicit rather than using "*" so credentialed requests do
    # not accidentally become available from arbitrary sites.
    CORS_ORIGINS: str = "http://localhost:3000,http://localhost:3001"

    # File storage: files live OUTSIDE the database (S3 or local disk).
    STORAGE_BACKEND: str = "local"   # "local" (dev/test/CI) | "s3" (production)
    S3_BUCKET: str = ""              # required when STORAGE_BACKEND=s3
    AWS_REGION: str = "ap-southeast-1"
    # Optional static credentials (pick up from .env / container env).
    # Leave empty on EC2/IAM-role deployments -- boto3 uses the role credential chain.
    AWS_ACCESS_KEY_ID: str = ""
    AWS_SECRET_ACCESS_KEY: str = ""
    LOCAL_STORAGE_DIR: str = "./storage"  # used when STORAGE_BACKEND=local
    # V3-3 uploads: PDF only, at most this many bytes per file (10 MB).
    MAX_UPLOAD_BYTES: int = 10 * 1024 * 1024
    # Signs the local backend's stand-in for S3 presigned URLs. Empty = a random
    # key per process (links stop working after a restart, fine for dev/CI).
    LOCAL_SIGNING_KEY: str = ""

    # Login (V3): "cognito" (default) or "local" for demo/lab deployments
    # where Cognito cannot be created. Local auth stores salted password hashes
    # in local_credentials and signs its own short-lived HS256 tokens.
    AUTH_BACKEND: str = "cognito"
    LOCAL_AUTH_SECRET: str = ""      # required when AUTH_BACKEND=local
    LOCAL_AUTH_TOKEN_MINUTES: int = 60
    AUTH_LOGIN_FAIL_LIMIT: int = 5
    AUTH_LOGIN_RATE_LIMIT: int = 120
    AUTH_LOGIN_WINDOW_SECONDS: int = 60

    # Login (V3): users, passwords and role groups live in an Amazon Cognito
    # User Pool. These IDs are not secrets; the backend needs no AWS keys for
    # login because Cognito's sign-in and JWKS endpoints are unauthenticated.
    COGNITO_REGION: str = "ap-southeast-1"
    COGNITO_USER_POOL_ID: str = ""   # e.g. ap-southeast-1_xxxxxxxxx
    COGNITO_APP_CLIENT_ID: str = ""  # app client without a client secret

    model_config = {"env_file": ".env", "extra": "ignore"}

    @property
    def cors_origins(self) -> list[str]:
        """Return normalized, non-empty origins from ``CORS_ORIGINS``."""
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]


@lru_cache()
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
