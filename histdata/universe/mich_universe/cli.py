"""python -m mich_universe <refresh|fetch-wayback|fetch-current|fetch-form25|fetch-extra|build|report|spotcheck|sources|validate>"""
from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    cmd = argv[0] if argv else "help"
    if cmd == "refresh":  # the daily, incremental update (see refresh.py)
        from . import refresh
        rf = argv[argv.index("--result-file") + 1] if "--result-file" in argv else None
        return refresh.main(rf)
    if cmd == "fetch-wayback":
        from . import fetch; fetch.fetch_wayback()
    elif cmd == "fetch-current":
        from . import fetch; fetch.fetch_current()
    elif cmd == "fetch-form25":
        from . import fetch; fetch.fetch_form25()
    elif cmd == "fetch-extra":
        from . import fetch; fetch.fetch_submissions_and_ftd()
    elif cmd == "build":
        from . import pipeline
        uni, src, stats = pipeline.run()
        print(f"universe rows {len(uni)}, source rows {len(src)}, {stats}")
    elif cmd == "report":
        from . import report; report.main()
    elif cmd == "spotcheck":
        from . import report; report.spotcheck()
    elif cmd == "sources":
        from . import evaluate; evaluate.main()
    elif cmd == "validate":
        from . import report; report.validate_quotelinks()
    else:
        print(__doc__)
        return 1
    return 0
