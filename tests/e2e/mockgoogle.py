import http.server, json, urllib.parse, time
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        tok = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("id_token", [""])[0]
        parts = tok.split("|")
        if parts[0] != "ok":
            self.send_response(400); self.end_headers(); self.wfile.write(b'{"error":"invalid_token"}'); return
        out = {"aud": "test-client.apps.googleusercontent.com", "iss": "https://accounts.google.com", "email": parts[1],
               "sub": parts[2], "name": parts[3], "email_verified": "true", "exp": str(int(time.time()) + 600)}
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
        self.wfile.write(json.dumps(out).encode())
    def log_message(self, *a): pass
http.server.HTTPServer(("127.0.0.1", 5098), H).serve_forever()
