import argparse
import sys

from . import config, db


def main(argv=None):
    ap = argparse.ArgumentParser(prog="station", description=__doc__)
    ap.add_argument("--config", help="path to config.toml")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("scan", help="find files and fill the queue")
    p.add_argument("--rescan", action="store_true", help="re-probe every file")

    p = sub.add_parser("worker", help="encode queued files")
    p.add_argument("--max-jobs", type=int, default=0, help="stop after N files (trial run)")
    p.add_argument("--ignore-window", action="store_true",
                   help="run now even outside the nightly window")
    p.add_argument("--job-id", type=int, default=0,
                   help="encode only this job now (one-file test; "
                        "ignores PAUSE and the window)")

    p = sub.add_parser("dashboard", help="serve the progress page")
    p.add_argument("--host")
    p.add_argument("--port", type=int)

    p = sub.add_parser("swap", help="move finished files into the library")
    p.add_argument("--apply", action="store_true", help="actually move files")
    p.add_argument("--revert", action="store_true", help="undo earlier swaps")
    p.add_argument("--kind", choices=["feature", "extra"])
    p.add_argument("--limit", type=int, default=0)

    sub.add_parser("status", help="print queue totals")
    args = ap.parse_args(argv)
    cfg = config.load(args.config)

    if args.cmd == "scan":
        from . import scan
        return scan.run(cfg, args.rescan)
    if args.cmd == "worker":
        from . import worker
        return worker.run(cfg, args.max_jobs, args.ignore_window,
                          args.job_id)
    if args.cmd == "dashboard":
        from . import dashboard
        return dashboard.serve(cfg, args.host, args.port)
    if args.cmd == "swap":
        from . import swap
        return swap.run(cfg, args.apply, args.revert, args.kind, args.limit)
    if args.cmd == "status":
        conn = db.connect(cfg)
        for r in conn.execute("SELECT status, COUNT(*) n FROM jobs GROUP BY status"):
            print(f"{r['status']:10} {r['n']}")
        return 0


if __name__ == "__main__":
    sys.exit(main())
