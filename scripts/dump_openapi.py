"""Write the OpenAPI document for the web client generator: python scripts/dump_openapi.py web/openapi.json"""
import json
import sys
from types import SimpleNamespace

from enterprise_search.api.app import create_app

app = create_app(SimpleNamespace())  # type: ignore[arg-type]  # routes only; no services are needed to describe them
json.dump(app.openapi(), open(sys.argv[1], "w"), indent=2, sort_keys=True)
