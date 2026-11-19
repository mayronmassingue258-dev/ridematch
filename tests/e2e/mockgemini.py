"""Gemini falso para os testes de interface (nenhum pedido sai para a internet). Responde com um texto que
confirma ter recebido os dados da frota (o primeiro veículo do contexto)."""
import http.server
import json
import re


class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        user = body["contents"][0]["parts"][0]["text"]
        plate = (re.search(r'"plate": "([^"]+)"', user) or [None, "?"])[1]
        text = f"Resumo da IA de teste: analisei a sua frota (ex: {plate}).\n- Recomendação: rever o preço dos veículos parados."
        out = {"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}],
               "usageMetadata": {"promptTokenCount": 900, "candidatesTokenCount": 40}}
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(out).encode())

    def log_message(self, *a):
        pass


http.server.HTTPServer(("127.0.0.1", 5097), H).serve_forever()
