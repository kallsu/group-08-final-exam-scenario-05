import os


def require_database_url(configured=None):
    database_url = configured or os.getenv("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL is required")
    return database_url
