# -*- coding: utf-8 -*-
"""FASE B — O SERVIÇO DA COMPORTA (baqe).
Servidor HTTP read-only que serve os 2 endpoints do contrato v1 a partir de baqe/comporta.db.
NUNCA abre a mãe (dados/anr.db) — lê só a projeção gerada por publish_comporta.py.

Stdlib pura (http.server + sqlite3), mesmo padrão do app/design/quadro_server.py. Zero terceiro.
Bind só em 127.0.0.1 (localhost) — nada exposto na rede até a Fase D (VM).

Endpoints:
  GET /health                              -> status (sem auth; health-check estável)
  GET /v1/artistas                         -> roster leve (escopo da chave)
  GET /v1/artista/{spotify_id}/fonogramas  -> faixas lançadas do artista

Auth: header X-API-Key contra baqe/api_keys.json (fora do git). Na 1ª execução,
cria o arquivo com uma chave dev e imprime — use essa chave nos testes/na Fase C.
Erros: 401 chave inválida · 403 fora do escopo · 404 artista desconhecido · 405 método.

Uso: python baqe/comporta.py    (roda em http://127.0.0.1:8799)
"""
import os, sys, json, sqlite3, secrets
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, unquote

HERE = os.path.dirname(os.path.abspath(__file__))
# configuráveis por env (pro container/Coolify); default = comportamento local idêntico
DB   = os.environ.get("COMPORTA_DB")   or os.path.join(HERE, "comporta.db")
KEYS = os.environ.get("COMPORTA_KEYS") or os.path.join(HERE, "api_keys.json")
PORT = int(os.environ.get("COMPORTA_PORT") or 8799)
HOST = os.environ.get("COMPORTA_HOST") or "127.0.0.1"   # container seta 0.0.0.0 (só o proxy alcança)

def carregar_chaves():
    """Lê baqe/api_keys.json {chave: {nome, escopo}}. Cria com chave dev se faltar."""
    if not os.path.exists(KEYS):
        k = secrets.token_urlsafe(24)
        json.dump({k: {"nome": "dev-local", "escopo": "roster"}},
                  open(KEYS, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print(f"[comporta] api_keys.json criado — chave dev: {k}")
    return json.load(open(KEYS, encoding="utf-8"))

CHAVES = carregar_chaves()

def con():
    return sqlite3.connect(f'file:{DB.replace(chr(92),"/")}?mode=ro', uri=True)

def _meta(c):
    m = dict(c.execute("select k, v from _meta").fetchall())
    return {"contrato": m.get("contrato", "v1"), "gerado_em": m.get("gerado_em")}

def escopo_ids(escopo, todos):
    if escopo in ("roster", "*"):
        return todos
    if isinstance(escopo, list):
        return [i for i in todos if i in escopo]
    return []

# ---------- construtores de payload ----------
def q_artistas(escopo):
    c = con()
    rows = c.execute("""select spotify_id, nome, categoria, ouvintes, seguidores,
                               var_pct, var_dias, var_desde, atualizado_em from c_artistas""").fetchall()
    permitidos = set(escopo_ids(escopo, [r[0] for r in rows]))
    arts = [{
        "spotify_id": r[0], "nome": r[1], "categoria": r[2],
        "ouvintes": r[3], "seguidores": r[4],
        "variacao": {"pct": r[5], "dias": r[6], "desde": r[7]},
        "atualizado_em": r[8],
    } for r in rows if r[0] in permitidos]
    out = {"artistas": arts, "_meta": {**_meta(c), "n": len(arts)}}
    c.close()
    return out

def q_fonogramas(sid):
    c = con()
    art = c.execute("select spotify_id, nome from c_artistas where spotify_id=?", (sid,)).fetchone()
    if not art:
        c.close()
        return None  # 404
    rows = c.execute("""select isrc, spotify_track_id, titulo, capa, lancamento, distribuidora, selo,
                               papel, participantes, spotify_playcount, youtube_views, ano
                        from c_fonogramas where artista_spotify_id=? order by lancamento""", (sid,)).fetchall()
    fon = [{
        "isrc": r[0], "spotify_track_id": r[1], "titulo": r[2], "capa": r[3],
        "lancamento": r[4], "distribuidora": r[5], "selo": r[6], "papel": r[7],
        "participantes": json.loads(r[8]) if r[8] else [],
        "metricas": {"spotify_playcount": r[9], "youtube_views": r[10]},
        "ano": r[11],
    } for r in rows]
    out = {"artista": {"spotify_id": art[0], "nome": art[1]},
           "fonogramas": fon,
           "_meta": {**_meta(c), "n_fonogramas": len(fon), "ordenacao": "lancamento_asc"}}
    c.close()
    return out

# ---------- HTTP ----------
class H(BaseHTTPRequestHandler):
    server_version = "comporta/1.0"

    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):   # silêncio: request-log mata pythonw (padrão do quadro_server)
        pass

    def do_GET(self):
        path = urlparse(self.path).path

        # health — sem auth (endpoint estável de saúde)
        if path == "/health":
            try:
                c = con(); m = _meta(c)
                n = c.execute("select count(*) from c_artistas").fetchone()[0]; c.close()
                return self._send(200, {"ok": True, **m, "n_artistas": n})
            except Exception as e:
                return self._send(503, {"ok": False, "erro": f"projecao indisponivel: {e}"})

        # auth
        chave = self.headers.get("X-API-Key")
        info = CHAVES.get(chave) if chave else None
        if not info:
            return self._send(401, {"erro": "chave invalida ou ausente (header X-API-Key)"})
        escopo = info.get("escopo", "roster")

        parts = [p for p in path.split("/") if p != ""]
        # /v1/artistas
        if parts == ["v1", "artistas"]:
            return self._send(200, q_artistas(escopo))
        # /v1/artista/{id}/fonogramas
        if len(parts) == 4 and parts[0] == "v1" and parts[1] == "artista" and parts[3] == "fonogramas":
            sid = unquote(parts[2])
            if not (escopo in ("roster", "*") or (isinstance(escopo, list) and sid in escopo)):
                return self._send(403, {"erro": "artista fora do escopo desta chave", "spotify_id": sid})
            out = q_fonogramas(sid)
            if out is None:
                return self._send(404, {"erro": "artista desconhecido", "spotify_id": sid})
            return self._send(200, out)

        return self._send(404, {"erro": "rota desconhecida", "path": path})

    def do_POST(self):  # comporta é read-only
        self._send(405, {"erro": "somente GET"})

if __name__ == "__main__":
    if not os.path.exists(DB):
        print(f"[comporta] projecao ausente: {DB}\n  rode antes: python baqe/publish_comporta.py")
        raise SystemExit(1)
    srv = ThreadingHTTPServer((HOST, PORT), H)
    srv.allow_reuse_address = True
    print(f"[comporta] no ar: http://{HOST}:{PORT}  (health: /health)  chaves: {len(CHAVES)}")
    srv.serve_forever()
