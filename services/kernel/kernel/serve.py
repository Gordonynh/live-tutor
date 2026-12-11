"""``kernel-serve``: optional debug HTTP server (default 127.0.0.1:7861). The tutor imports the
kernel in-process; this exists only to poke at it by hand. Standard library only.

    GET  /health                      -> {"ok": true}
    POST /evaluate   <Scene JSON>     -> KernelResult JSON
    POST /holds      {"scene": <Scene>, "rel": <Call>}  -> {"holds": true | false | null}
    POST /vet        {"basis": <VetBasis>, "claims": [<Claim>…], "budget_ms": 20000}  -> [<VetVerdict>…]
    POST /vet/parse  {"tex": "<LaTeX>", "basis": <VetBasis>?}  -> how the vet layer reads one formula:
                     {"segments": [[{"sides": ["a(10)", "29"], "ops": ["eq"]}]]} or {"open": "<why>", "detail": "…"}

Bad input returns 422 ``{"error": "...", "line": n}``.

    scripts/py kernel-serve [--port 7861] [--host 127.0.0.1]
"""

from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from pydantic import ValidationError

from .engine import Kernel
from .errors import KernelError

MAX_BODY = 1 << 20


def vet_json(k, body: dict) -> str:
    """``POST /vet``: the kernel's ``vet`` (``kernel.vet.run`` when the kernel has none)."""
    from contracts import Claim, VetBasis

    from .vet import run

    basis = VetBasis.model_validate(body["basis"])
    claims = [Claim.model_validate(c) for c in body["claims"]]
    budget = int(body.get("budget_ms", 20000))
    fn = getattr(k, "vet", None) or run
    return "[" + ",".join(v.model_dump_json() for v in fn(basis, claims, budget)) + "]"


def vet_parse(body: dict) -> dict:
    """``POST /vet/parse``: the SymPy reading of one formula, for debugging the LaTeX reader."""
    from contracts import VetBasis

    from .vet import env_for
    from .vet.latex_in import NoNames, VetOpen, read

    env = env_for(VetBasis.model_validate(body["basis"])) if body.get("basis") else NoNames()
    try:
        segs = read(str(body["tex"]), env)
    except VetOpen as e:
        return {"open": e.why, "detail": e.detail}

    def show(node):
        if hasattr(node, "sides"):
            return [{"sides": [str(s.expr) for s in node.sides], "ops": node.ops}]
        return [{"join": node.join, "kids": [show(kid) for kid in node.kids]}]

    return {"segments": [show(s) for s in segs]}


def make_server(host: str = "127.0.0.1", port: int = 7861, kernel: Kernel | None = None) -> ThreadingHTTPServer:
    k = kernel or Kernel()

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: dict | str) -> None:
            data = (body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            self._send(200, {"ok": True}) if self.path == "/health" else self._send(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                return self._send(413, {"error": "body too large"})
            try:
                body = json.loads(self.rfile.read(n) or b"null")
                if self.path == "/evaluate":
                    return self._send(200, k.evaluate(body).model_dump_json())
                if self.path == "/holds":
                    return self._send(200, {"holds": k.holds(body["scene"], body["rel"])})
                if self.path == "/vet":
                    return self._send(200, vet_json(k, body))
                if self.path == "/vet/parse":
                    return self._send(200, vet_parse(body))
                return self._send(404, {"error": "not found"})
            except KernelError as e:
                self._send(422, {"error": e.msg, "line": e.line})
            except (ValidationError, ValueError, KeyError, TypeError) as e:
                self._send(422, {"error": str(e), "line": None})

        def log_message(self, fmt: str, *args) -> None:
            pass

    return ThreadingHTTPServer((host, port), Handler)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="kernel-serve", description="Debug HTTP server for the geometry kernel")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=7861)
    args = ap.parse_args(argv)
    srv = make_server(args.host, args.port)
    print(f"kernel-serve on http://{args.host}:{srv.server_address[1]}  (POST /evaluate, /holds, /vet, /vet/parse)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
