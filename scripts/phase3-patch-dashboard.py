#!/usr/bin/env python3
"""Insert canonical page registration into station/dashboard.py."""
from pathlib import Path

root = Path(__file__).resolve().parent.parent
dash = root / "station" / "dashboard.py"
s = dash.read_text()
if "register_canonical" in s:
    print("already registered")
    raise SystemExit(0)
marker = "    return app\n"
assert marker in s, "return app marker not found"
insert = """    try:
        import sys
        if "/app" not in sys.path:
            sys.path.insert(0, "/app")
        from canonical.web import register_canonical
        register_canonical(app, cfg)
    except Exception:
        import traceback
        traceback.print_exc()

"""
# Insert before the LAST 'return app' (end of make_app).
idx = s.rfind(marker)
s = s[:idx] + insert + s[idx:]
dash.write_text(s)
print("PATCHED dashboard.py")
