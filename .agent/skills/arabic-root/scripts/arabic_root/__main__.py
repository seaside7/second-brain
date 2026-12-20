"""CLI: python -m arabic_root "يُقِيمُونَ" (run with scripts/ on PYTHONPATH)."""
from __future__ import annotations

import json
import sys

from .service import identify_roots


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print('usage: python -m arabic_root "<Arabic word>"', file=sys.stderr)
        return 2
    result = identify_roots(argv[1])
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
