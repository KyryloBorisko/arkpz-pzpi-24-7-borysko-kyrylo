"""Налаштування HTTP-сервера без вбудованого ключа підпису."""
from dataclasses import dataclass, field
from pathlib import Path
import os

from dotenv import load_dotenv
from .config import ConfigurationError


@dataclass(frozen=True)
class WebSettings:
    secret_key: str = field(repr=False)
    allow_insecure_http: bool = False
    issuer: str = "pasture-api"
    audience: str = "pasture-users"
    token_ttl: int = 900
    cursor_ttl: int = 86400
    photo_storage_root: Path = field(default_factory=lambda: Path.cwd() / "photos")

    def __post_init__(self):
        if not Path(self.photo_storage_root).is_absolute():
            raise ConfigurationError("PHOTO_STORAGE_ROOT має бути абсолютним приватним шляхом.")
        root = Path(os.path.abspath(self.photo_storage_root))
        project = Path(__file__).resolve().parents[2]
        repository = next((p for p in project.parents if (p / ".git").exists()), None)
        if repository and root.is_relative_to(repository) and not root.is_relative_to(project / "photos"):
            raise ConfigurationError("У репозиторії PHOTO_STORAGE_ROOT дозволено лише всередині локального photos/; інше сховище оберіть поза Git.")
        if len(self.secret_key.encode("utf-8")) < 32:
            raise ConfigurationError("API_SECRET_KEY має містити не менше 32 випадкових байтів/символів; згенеруйте його локально.")

    @classmethod
    def from_env(cls):
        load_dotenv(Path.cwd() / ".env", override=False)
        flag = os.environ.get("ALLOW_INSECURE_HTTP", "0")
        if flag not in {"0", "1"}:
            raise ConfigurationError("ALLOW_INSECURE_HTTP має бути 0 або 1.")
        return cls(os.environ.get("API_SECRET_KEY", ""), allow_insecure_http=flag == "1",
                   photo_storage_root=Path(os.environ.get("PHOTO_STORAGE_ROOT") or Path.cwd() / "photos"))
