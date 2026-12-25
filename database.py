import os
from sqlalchemy import create_engine
from sqlalchemy.engine import URL
from sqlalchemy.orm import declarative_base, sessionmaker

DB_USER = os.getenv("DB_USER", "postgres.aws-1-us-west-2").strip()
DB_PASSWORD = os.getenv("DB_PASSWORD", "").strip()
DB_NAME = os.getenv("DB_NAME", "postgres").strip()

if not DB_PASSWORD:
    raise RuntimeError("CRÍTICO: Falta la variable de entorno DB_PASSWORD en Render.")

DB_HOST = "aws-1-us-west-2" + ".pooler" + ".supabase" + ".com"

url_conexion = URL.create(
    drivername="postgresql+psycopg2",
    username=DB_USER,
    password=DB_PASSWORD,
    host=DB_HOST,
    port=5432,
    database=DB_NAME,
    query={"sslmode": "require"},
)

engine = create_engine(
    url_conexion,
    pool_pre_ping=True,
    pool_size=5,
    max_overflow=10,
    pool_recycle=280,
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
