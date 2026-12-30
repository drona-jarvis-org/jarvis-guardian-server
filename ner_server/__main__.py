"""python -m ner_server --model contextual=/path --model pattern=/path

Run it inside whatever environment on the host has CUDA torch and gliner; this
package adds no dependencies of its own.
"""
from __future__ import annotations

import argparse

from .server import serve


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ner_server", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--model", action="append", default=[], metavar="NAME=PATH",
                   help="a checkpoint to host; repeat for each one")
    p.add_argument("--host", default="127.0.0.1",
                   help="bind address (use the docker bridge IP to serve a "
                        "container, as the KEV sidecar does)")
    p.add_argument("--port", type=int, default=8020)
    p.add_argument("--device", default="cuda")
    p.add_argument("--dtype", default="fp16", choices=("fp16", "bf16", "fp32"))
    p.add_argument("--no-warmup", action="store_true",
                   help="open the port without warming the checkpoints first; "
                        "the first request to each then costs ~14x its "
                        "steady-state time")
    args = p.parse_args(argv)

    specs: dict[str, str] = {}
    for item in args.model:
        name, sep, path = item.partition("=")
        if not sep or not name.strip() or not path.strip():
            p.error(f"--model wants NAME=PATH, got {item!r}")
        specs[name.strip()] = path.strip()
    if not specs:
        p.error("pass --model NAME=PATH at least once")

    serve(specs, args.host, args.port, device=args.device, dtype=args.dtype,
          warmup=not args.no_warmup)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
