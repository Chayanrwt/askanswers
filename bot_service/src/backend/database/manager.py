import os
from contextlib import contextmanager

from common.configuration import Configuration
from common.data_model import (
    PostgreSQLConfiguration,
)
from common.logger import logger
from sqlalchemy import MetaData, create_engine
from sqlalchemy.engine import URL, Engine
from sqlalchemy.exc import DatabaseError, DBAPIError
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.schema import CreateTable


class PostgresDBService:
    def __init__(self, config: Configuration) -> None:
        super().__init__()
        # Allow switching between PostgreSQL and SQLite via env var.
        # If DB_BACKEND=sqlite, we use a local SQLite file instead of Postgres.
        use_sqlite = os.environ.get("DB_BACKEND", "postgres").lower() == "sqlite"

        if use_sqlite:
            # Default path relative to project root; can be overridden with SQLITE_DB_PATH
            db_path = os.environ.get("SQLITE_DB_PATH", "bot_service.sqlite3")
            SQLALCHEMY_DATABASE_URL = f"sqlite:///{db_path}"

            self.engine = create_engine(
                SQLALCHEMY_DATABASE_URL,
                connect_args={"check_same_thread": False},
            )
        else:
            SQLALCHEMY_DATABASE_URL = URL.create(
                drivername="postgresql",
                username=config.configuration().postgresql_configuration.username,
                password=config.configuration().postgresql_configuration.password,
                host=config.configuration().postgresql_configuration.host,
                port=config.configuration().postgresql_configuration.port,
                database=config.configuration().postgresql_configuration.db,
            )
            self.engine = create_engine(
                SQLALCHEMY_DATABASE_URL,
                pool_size=0,
                # max_overflow=40,
                pool_timeout=60,
                pool_pre_ping=True,
            )
        self.base = declarative_base()

    def get_custom_conn(self, config: PostgreSQLConfiguration):

        SQLALCHEMY_DATABASE_URL = URL.create(
            drivername="postgresql",
            username=config.username,
            password=config.password,
            host=config.host,
            port=config.port,
            database=config.db,
        )
        engine = create_engine(
            SQLALCHEMY_DATABASE_URL,
            pool_size=0,
            # max_overflow=40,
            pool_timeout=60,
            pool_pre_ping=True,
        )
        return engine, declarative_base()

    def get_db_session(self):
        sessionlocal = sessionmaker(autocommit=False, autoflush=False, bind=self.engine, expire_on_commit=False)
        db = sessionlocal()
        return db

    def get_gen_db(self):
        sessionlocal = sessionmaker(autocommit=False, autoflush=False, bind=self.engine, expire_on_commit=False)
        db = sessionlocal()
        try:
            yield db
        except DatabaseError as e:
            # logger.critical(f"Unable to perform postgres db operation due to error {e}, rolling back")
            raise ValueError(f"Unable to perform postgres db operation due to error {e}, rolling back")
        finally:
            db.close()

    @contextmanager
    def get_custom_db_contxt_session(self, engine: Engine):
        """Creates a context with an open SQLAlchemy session."""
        try:
            connection = engine.connect()
            db_session = scoped_session(sessionmaker(autocommit=False, autoflush=True, bind=engine, expire_on_commit=False))
            yield db_session
            db_session.commit()
        except (DatabaseError, DBAPIError) as e:
            # logger.critical(f"Unable to perform postgres db operation due to error {e}, rolling back")
            db_session.rollback()
            raise ValueError(f"Unable to perform postgres db operation due to error {e}, rolling back")
        finally:
            db_session.close()
            connection.close()

    def get_all_table_ddls(self, engine: Engine):
        try:
            table_ddls = []
            meta = MetaData()
            meta.reflect(bind=engine)

            for table in meta.sorted_tables:
                table_ddls.append(CreateTable(table).compile(engine).string)

            return table_ddls
        except (DatabaseError, DBAPIError) as e:
            logger.error(f"Could not get table ddls due to {e}")
            return []

    def get_all_tables(self, engine: Engine):
        try:
            meta = MetaData()
            meta.reflect(bind=engine)
            return list(meta.tables)
        except (DatabaseError, DBAPIError) as e:
            logger.error(f"Could not get table ddls due to {e}")
            return []


class DatabaseServiceManager:
    """
    Manager for the database service.
    """

    def __init__(self, config: Configuration):
        self._postgres_db_service = PostgresDBService(config)

    def postgres_db_service(self) -> PostgresDBService:
        return self._postgres_db_service
