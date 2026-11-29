"""Run the synthetic preview on loopback only. Provisioning lives in the test runner."""
from argparse import ArgumentParser
from contextlib import closing
import os
from waitress import serve

from .browser_app import App


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--port",type=int,default=8765)
    parser.add_argument("--schema",required=True)
    opts = parser.parse_args()
    if not 1024 <= opts.port <= 65535:
        parser.error("Choose an unprivileged TCP port")
    app = App(os.environ["CRM_RUNTIME_DSN"],opts.schema,f"http://127.0.0.1:{opts.port}",
              bytes.fromhex(os.environ["CRM_SANDBOX_CURSOR_KEY"]))
    # Refuse unsafe credentials before opening a listener; every new connection is rechecked.
    with closing(app.connect()):
        pass
    serve(app,host="127.0.0.1",port=opts.port,threads=4,connection_limit=24,
          backlog=24,max_request_header_size=8192,max_request_body_size=8192,
          channel_timeout=15,cleanup_interval=5,channel_request_lookahead=0)


if __name__ == "__main__":
    main()
