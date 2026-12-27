"""Isolated request bridge for the Chrome smoke test."""
import json
import os
import sys
from contextlib import ExitStack
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from tests.fixtures import sample
from twiggy.identity import create_app


def main():
    os.environ.pop("GENIE_LLM_URL", None)
    sys.stdin.reconfigure(encoding="utf-8")
    with TemporaryDirectory() as folder:
        url = os.environ["DATABASE_URL"] = f"sqlite:///{folder}/browser.db"
        engine = create_engine(url)
        sample.seed(engine)
        engine.dispose()
        with ExitStack() as stack:
            for line in sys.stdin:
                req = json.loads(line)
                if req["path"] == "/genie":
                    # Each viewport gets an independent app and rate-limit window.
                    stack.close()
                    app = create_app()
                    stack.callback(app.state.db_engine.dispose)
                    client = stack.enter_context(TestClient(app, base_url="https://testserver"))
                response = client.request(req["method"], req["path"], headers=req["headers"],
                                          content=req["body"])
                print(json.dumps(dict(status=response.status_code, headers=dict(response.headers),
                                      body=response.text)), flush=True)


if __name__ == "__main__":
    main()
