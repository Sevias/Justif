from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="JUSTIF_", extra="ignore")

    database_url: str = "postgresql+psycopg://justif:justif@localhost:5432/justif"

    s3_endpoint: str = "http://localhost:8333"
    s3_access_key: str = "justif"
    s3_secret_key: str = "justif-dev-secret"  # noqa: S105 (local dev default only)
    s3_bucket: str = "justif-documents"

    public_url: str = "http://localhost:8080"
    cookie_secure: bool = False
    session_days: int = 30

    # Email ingestion: a dedicated mailbox read over IMAP by the worker. Off when no host.
    mail_imap_host: str = ""
    mail_imap_port: int = 993
    mail_imap_user: str = ""
    mail_imap_password: str = ""
    mail_imap_folder: str = "INBOX"
    # Address shown in the app ("forward to ..."); defaults to the IMAP user.
    mail_address: str = ""
    # Read messages are moved there (created if missing); empty = only marked as read.
    mail_done_folder: str = "Justif"
    # Extra sender addresses, each mapped to an existing account:
    # "perso@gmail.com=moi@lalulu.lu,compta@lalulu.lu=moi@lalulu.lu".
    mail_sender_aliases: str = ""
    # Require the receiving server's DKIM/DMARC verdict for the sender's domain.
    mail_require_auth: bool = True

    @property
    def mail_enabled(self) -> bool:
        return bool(self.mail_imap_host and self.mail_imap_user)

    @property
    def libpq_url(self) -> str:
        """Same database as a plain libpq URL (used by the Procrastinate worker)."""
        return self.database_url.replace("postgresql+psycopg://", "postgresql://", 1)


@lru_cache
def get_settings() -> Settings:
    return Settings()
