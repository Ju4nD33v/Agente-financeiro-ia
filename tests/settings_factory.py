from app.config import Settings


class IsolatedSettings(Settings):
    """Settings que ignora .env e variaveis de ambiente (ex.: as do CI)."""

    @classmethod
    def settings_customise_sources(
        cls, settings_cls, init_settings, env_settings, dotenv_settings,
        file_secret_settings,
    ):
        return (init_settings,)


BASE = {
    "database_url": "postgresql+psycopg2://app:x@localhost/db",
    "jwt_secret_key": "x" * 48,
    "credentials_encryption_key": "A" * 43 + "=",
}


def make_settings(**overrides) -> Settings:
    return IsolatedSettings(**{**BASE, **overrides})
