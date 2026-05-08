#!/usr/bin/env python3
"""Localhost relay — Safari pushes PDF bytes via POST, we write to disk.

Safari is the only client on this Mac that can reach war.gov (Akamai
blocks every CLI / curl). So we use Safari as a fetch proxy: a small
JavaScript driver in the page does

    fetch(<war.gov pdf>).then(r => r.arrayBuffer())
        .then(buf => fetch('http://127.0.0.1:8767/put?name=<basename>',
                            {method:'POST', body: buf}))

This server accepts each POST, sha256s the bytes on the way to disk,
and writes <files_dir>/<basename> atomically.

Usage:
  python3 relay.py <files_dir> [port]
"""
import hashlib
import http.server
import os
import socketserver
import sys
import urllib.parse


class Handler(http.server.BaseHTTPRequestHandler):
    files_dir = ""

    def log_message(self, fmt, *args):
        # quieter
        sys.stderr.write("relay: %s\n" % (fmt % args))

    def _set_cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def do_OPTIONS(self):
        self.send_response(204)
        self._set_cors()
        self.end_headers()

    def do_GET(self):
        if self.path == "/health":
            self.send_response(200)
            self._set_cors()
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"ok")
            return
        self.send_error(404)

    def do_POST(self):
        if not self.path.startswith("/put"):
            self.send_error(404); return
        q = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(q.query)
        name = params.get("name", ["unnamed"])[0]
        # Sanitize basename
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in name)
        if not safe:
            safe = "unnamed"
        n = int(self.headers.get("Content-Length", "0"))
        out = os.path.join(self.files_dir, safe)
        tmp = out + ".tmp"
        h = hashlib.sha256()
        os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
        with open(tmp, "wb") as fp:
            remaining = n
            while remaining > 0:
                chunk = self.rfile.read(min(65536, remaining))
                if not chunk:
                    break
                fp.write(chunk)
                h.update(chunk)
                remaining -= len(chunk)
        os.rename(tmp, out)
        digest = h.hexdigest()
        size = os.path.getsize(out)
        sys.stderr.write(f"relay: wrote {out} ({size} bytes, sha256={digest[:16]}…)\n")
        self.send_response(200)
        self._set_cors()
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(
            f'{{"ok":true,"name":"{safe}","size":{size},"sha256":"{digest}"}}'.encode()
        )


def main():
    if len(sys.argv) < 2:
        print("usage: relay.py <files_dir> [port]", file=sys.stderr)
        sys.exit(2)
    files_dir = os.path.abspath(sys.argv[1])
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 8767
    os.makedirs(files_dir, exist_ok=True)
    Handler.files_dir = files_dir
    socketserver.TCPServer.allow_reuse_address = True

    cert_dir = os.path.join(os.path.dirname(__file__), "cert")
    cert_pem = os.path.join(cert_dir, "cert.pem")
    key_pem = os.path.join(cert_dir, "key.pem")
    use_https = os.path.exists(cert_pem) and os.path.exists(key_pem)

    with socketserver.ThreadingTCPServer(("127.0.0.1", port), Handler) as srv:
        scheme = "http"
        if use_https:
            import ssl  # noqa: PLC0415
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cert_pem, key_pem)
            srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
            scheme = "https"
        sys.stderr.write(
            f"relay listening on {scheme}://127.0.0.1:{port}/  files_dir={files_dir}\n"
        )
        srv.serve_forever()


if __name__ == "__main__":
    main()
