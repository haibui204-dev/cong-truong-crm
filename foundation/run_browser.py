"""Run the synthetic preview on loopback only. Provisioning lives in the test runner."""
from argparse import ArgumentParser
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
import os
from waitress import serve

from .browser_app import App
from .runtime_roles import configure_schema, validate_runtime


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--port",type=int,default=8765)
    parser.add_argument("--schema",required=True)
    parser.add_argument("--pool-size", type=int, choices=range(1, 5), default=2,
                        help="Maximum PostgreSQL connections in this process (1-4)")
    opts = parser.parse_args()
    if not 1024 <= opts.port <= 65535:
        parser.error("Choose an unprivileged TCP port")
    app = App(os.environ["CRM_RUNTIME_DSN"],opts.schema,f"http://127.0.0.1:{opts.port}",
              bytes.fromhex(os.environ["CRM_SANDBOX_CURSOR_KEY"]))
    def configure(db):
        configure_schema(db, opts.schema)
        validate_runtime(db, opts.schema)

    options = "-c statement_timeout=5000 -c lock_timeout=2000 -c transaction_timeout=6000"
    with ConnectionPool(app.dsn, min_size=1, max_size=opts.pool_size,
                        kwargs={"autocommit": True, "row_factory": dict_row,
                                "connect_timeout": 3, "options": options},
                        configure=configure, timeout=0.5, max_waiting=4,
                        max_lifetime=300, open=False) as pool:
        pool.wait(timeout=8)
        app.connection = pool.connection
        serve(app,host="127.0.0.1",port=opts.port,threads=4,connection_limit=24,
              backlog=24,max_request_header_size=8192,max_request_body_size=32768,
              channel_timeout=15,cleanup_interval=5,channel_request_lookahead=0)


if __name__ == "__main__":
    main()
