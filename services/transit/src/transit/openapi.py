"""Write transit's OpenAPI contract: `python -m transit.openapi <path>`.

Output is stable (sorted keys, trailing newline) so CI can diff it against
contracts/openapi/transit.json.
"""

import json
import sys
from pathlib import Path

from fastapi import FastAPI

from transit.main import create_app


def render(app: FastAPI) -> str:
    return json.dumps(app.openapi(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: python -m transit.openapi <output-path>", file=sys.stderr)
        return 2
    out = Path(args[0])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(create_app()), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
