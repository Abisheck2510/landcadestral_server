from sqlalchemy import create_engine
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
import asyncpg
from fastapi import FastAPI
from apps.main.config import *
from sqlalchemy.engine import make_url



if isinstance(HOSTDB_URL, bytes):
    HOSTDB_URL = HOSTDB_URL.decode('utf-8')

hostdb_engine = None
hostdb_SessionLocal = None   

Base = declarative_base()

SPLIT_HOSTDB_URL = make_url(HOSTDB_URL)
HOSTDB_DATABASE_NAME = SPLIT_HOSTDB_URL.database

async def hostdb_connect():
    conn = await asyncpg.connect(user = SPLIT_HOSTDB_URL.username,
                                    password = SPLIT_HOSTDB_URL.password,
                                    host = SPLIT_HOSTDB_URL.host,
                                    database = HOSTDB_DATABASE_NAME
                                )
    db_exists = await conn.fetchval(f"SELECT 1 FROM pg_database WHERE datname = '{HOSTDB_DATABASE_NAME}';")
    if not db_exists:
        await conn.execute(f"CREATE DATABASE {HOSTDB_DATABASE_NAME}")
        print(f"Database '{HOSTDB_DATABASE_NAME}' created successfully")
    else:
        print(f"Database '{HOSTDB_DATABASE_NAME}' already exists")
    await conn.close()

 
async def initialize_database():
    global hostdb_engine, hostdb_SessionLocal

    await hostdb_connect()

    hostdb_engine = create_engine(HOSTDB_URL, pool_size=10, max_overflow=20, pool_timeout=30, pool_recycle=1800)
    hostdb_SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=hostdb_engine)

    Base.metadata.create_all(bind=hostdb_engine)
    

def get_db():
    if hostdb_SessionLocal is None:
        raise Exception("Database session local is not initialized")
    db = hostdb_SessionLocal()
    try:
        yield db
    finally:
        db.close()


app = FastAPI()

@app.on_event("startup")
async def app_startup():
    await initialize_database()

@app.on_event("shutdown")
async def app_shutdown():
    hostdb_engine.dispose()