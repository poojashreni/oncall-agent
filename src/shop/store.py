"""Database access for the catalog and orders services."""

import logging
import threading
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolClosed, PoolTimeout

from shop.config import DbSettings

log = logging.getLogger("shop")

WAIT_SECONDS = 1.5


class DatabaseUnavailable(Exception):
    """The database cannot be reached, refuses us, or has no free connection."""


class Store:
    def __init__(self, settings: DbSettings):
        self.pool = ConnectionPool(
            kwargs={
                "host": settings.db_host,
                "port": settings.db_port,
                "dbname": settings.db_name,
                "user": settings.db_user,
                "password": settings.db_password.get_secret_value(),
                "connect_timeout": 2,
                "row_factory": dict_row,
            },
            min_size=1,
            max_size=settings.db_pool_size,
            timeout=WAIT_SECONDS,
            check=ConnectionPool.check_connection,
            open=False,
        )
        self._closing = threading.Event()

    def open(self) -> None:
        # Do not wait: the service must start, and say what is wrong, even without a database.
        self.pool.open(wait=False)
        threading.Thread(target=self._log_price_changes, daemon=True).start()

    def close(self) -> None:
        self._closing.set()
        self.pool.close()

    def _log_price_changes(self) -> None:
        """Prices are changed directly in the database, so note each change in our log.

        Keeps one connection of the pool for as long as the service runs.
        """
        while not self._closing.is_set():
            try:
                with self.pool.connection() as conn:
                    conn.execute("LISTEN price_changes")
                    conn.commit()
                    while not self._closing.is_set():
                        for change in conn.notifies(timeout=1):
                            log.info("price changed: %s", change.payload)
            except (PoolTimeout, PoolClosed, psycopg.Error):
                self._closing.wait(5)  # the requests report what is wrong with the database

    @contextmanager
    def connection(self):
        try:
            with self.pool.connection() as conn:
                yield conn
        except PoolTimeout as error:
            stats = self.pool.get_stats()
            raise DatabaseUnavailable(
                f"no free connection within {WAIT_SECONDS} seconds "
                f"(pool: {stats['pool_size']} open, {stats['pool_max']} allowed)"
            ) from error
        except psycopg.OperationalError as error:
            raise DatabaseUnavailable(str(error)) from error

    def ping(self) -> None:
        with self.connection() as conn:
            conn.execute("SELECT 1")


class CatalogStore(Store):
    def list_products(self) -> list[dict]:
        with self.connection() as conn:
            return conn.execute("SELECT id, name, price_cents FROM products ORDER BY id").fetchall()

    def get_product(self, product_id: int) -> dict | None:
        with self.connection() as conn:
            return conn.execute(
                "SELECT id, name, price_cents FROM products WHERE id = %s", (product_id,)
            ).fetchone()


class OrderStore(Store):
    COLUMNS = "id, product_id, quantity, unit_price_cents"

    def add_order(self, product_id: int, quantity: int, unit_price_cents: int) -> dict:
        with self.connection() as conn:
            return conn.execute(
                "INSERT INTO orders (product_id, quantity, unit_price_cents) "
                f"VALUES (%s, %s, %s) RETURNING {self.COLUMNS}",
                (product_id, quantity, unit_price_cents),
            ).fetchone()

    def get_order(self, order_id: int) -> dict | None:
        with self.connection() as conn:
            return conn.execute(
                f"SELECT {self.COLUMNS} FROM orders WHERE id = %s", (order_id,)
            ).fetchone()
