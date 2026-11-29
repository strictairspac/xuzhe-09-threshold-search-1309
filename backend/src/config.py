import os

from sqlalchemy import URL


PROJECT = os.environ["COMPOSE_PROJECT_NAME"]
JWT_SECRET = os.environ["JWT_SECRET"]
REDIS_URL = os.environ["REDIS_URL"]
SEED_DEMO = os.getenv("SEED_DEMO", "true").lower() == "true"
DEMO_PASSWORD = os.environ["DEMO_PASSWORD"]
if len(JWT_SECRET) < 32:
    raise RuntimeError("JWT_SECRET must contain at least 32 characters")

DATABASE = URL.create(
    os.environ["DB_DRIVER"],
    username=os.environ["DB_USER"],
    password=os.environ["DB_PASSWORD"],
    # DB_PORT in .env is the host-side mapping; the service talks to db:3306.
    # DB_HOST/DB_INTERNAL_PORT exist only for running the app outside compose.
    host=os.getenv("DB_HOST", "db"),
    port=int(os.getenv("DB_INTERNAL_PORT", "3306")),
    database=os.environ["DB_NAME"],
)
