"""CLI entry point.

  python -m vericlaim run <claim> [--claim-id ID] [--out DIR]
  python -m vericlaim serve [--port 8000]   (web demo, needs fastapi + uvicorn)
"""

from __future__ import annotations

import argparse
import json
import sys

from .orchestrator import process, write_outputs


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="vericlaim", description="VeriClaim claim processor")
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="process a claim folder or claims.json entry")
    run_p.add_argument("source", help="claim directory, claim JSON file, or claims.json")
    run_p.add_argument("--claim-id", default=None, help="claim id inside a claims array")
    run_p.add_argument("--policies", default=None, help="path to policies.json")
    run_p.add_argument("--contract", default=None, help="path to contract markdown")
    run_p.add_argument("--use-llm", action="store_true",
                       help="enable Gemini for explanation polish")
    run_p.add_argument("--out", default=None, help="output directory for artifacts")
    run_p.add_argument("--quiet", action="store_true", help="only print decision JSON")

    serve_p = sub.add_parser("serve", help="start the web demo (http://127.0.0.1:8000)")
    serve_p.add_argument("--host", default="127.0.0.1")
    serve_p.add_argument("--port", type=int, default=8000)

    args = parser.parse_args(argv)

    if args.command == "serve":
        try:
            import uvicorn
        except ImportError:
            print("The web demo needs: pip install fastapi uvicorn python-multipart", file=sys.stderr)
            return 2
        print(f"VeriClaim demo: http://{args.host}:{args.port}")
        uvicorn.run("vericlaim.web.app:app", host=args.host, port=args.port, log_level="warning")
        return 0

    if args.command == "run":
        result = process(
            args.source, claim_id=args.claim_id,
            policies_path=args.policies, contract_path=args.contract,
            use_llm=args.use_llm,
        )
        if args.out:
            write_outputs(result, args.out)

        if result.decision is not None:
            print(json.dumps(result.decision.model_dump(mode="json"),
                             indent=2, ensure_ascii=False))
        else:
            print(json.dumps({
                "error_state": result.error_state.value if result.error_state else None,
                "errors": result.errors,
            }, indent=2, ensure_ascii=False))
        if not args.quiet and result.errors:
            for e in result.errors:
                print(f"[warn] {e}", file=sys.stderr)
        return 0 if result.error_state is None else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
