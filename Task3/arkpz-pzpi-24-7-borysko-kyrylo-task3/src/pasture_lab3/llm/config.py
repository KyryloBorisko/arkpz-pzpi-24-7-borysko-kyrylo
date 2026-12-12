"""Окрема конфігурація; секрет лише у пам’яті процесу, мережа типово вимкнена."""
from typing import Annotated, Literal
from urllib.parse import urlsplit
import os
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator


class LLMSettings(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True, hide_input_in_errors=True)
    provider: Literal['disabled', 'mock', 'openai-compatible'] = 'disabled'
    model: Annotated[str, Field(pattern=r'^[A-Za-z0-9._:/-]{1,100}$')] = 'configured-model'
    base_url: str = 'https://api.openai.com/v1'
    api_key: SecretStr = SecretStr('')
    timeout_seconds: Annotated[float, Field(ge=1, le=60)] = 15
    allow_external: bool = False
    allow_local_http: bool = False
    context_bytes: Annotated[int, Field(ge=1024, le=65536)] = 65536
    plan_hourly_limit: Annotated[int, Field(ge=1, le=10)] = 3
    farm_hourly_limit: Annotated[int, Field(ge=1, le=100)] = 20
    min_interval_seconds: Annotated[int, Field(ge=0, le=300)] = 10

    @model_validator(mode='after')
    def url_and_model(self):
        url = urlsplit(self.base_url)
        local = self.allow_local_http and url.hostname in {'localhost', '127.0.0.1', '::1'}
        if (url.scheme not in {'http', 'https'} or (url.scheme == 'http' and not local)
                or not url.hostname or url.username or url.password or url.query or url.fragment):
            raise ValueError('LLM URL: HTTPS або явно дозволений локальний HTTP, без credentials/query/fragment.')
        if self.model.startswith('sk-'):
            raise ValueError('Назва моделі не повинна містити API-ключ.')
        if url.hostname == 'openrouter.ai' and self.model != 'openrouter/free':
            raise ValueError('Для навчальної демонстрації OpenRouter дозволено лише openrouter/free.')
        return self

    @classmethod
    def from_env(cls):
        names = {'provider': 'LLM_PROVIDER', 'model': 'LLM_MODEL', 'base_url': 'LLM_BASE_URL',
                 'api_key': 'LLM_API_KEY', 'timeout_seconds': 'LLM_TIMEOUT_SECONDS',
                 'allow_external': 'LLM_ALLOW_EXTERNAL', 'allow_local_http': 'LLM_ALLOW_LOCAL_HTTP'}
        return cls(**{field: os.environ[name] for field, name in names.items() if name in os.environ})
