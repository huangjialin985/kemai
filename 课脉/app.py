"""课脉 —— 本地服务入口。双击 启动课脉.bat 或 python app.py 即可。"""
import json, sys, webbrowser, tempfile, threading, socket, shutil, traceback
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core, brain, llm

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False)
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        p = u.path
        try:
            if p in ("/", "/index.html"):
                return self._send(200, (WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
            if p == "/app.js":
                return self._send(200, (WEB / "app.js").read_bytes(), "application/javascript; charset=utf-8")
            if p == "/lines.js":
                return self._send(200, (WEB / "lines.js").read_bytes(), "application/javascript; charset=utf-8")
            if p == "/style.css":
                return self._send(200, (WEB / "style.css").read_bytes(), "text/css; charset=utf-8")
            if p == "/api/state":
                subs = core.load_subjects()
                ix = core.load_index()
                stat = {}
                for name in subs:
                    files = {c["file"]: c for c in ix if c["subject"] == name}
                    stat[name] = {"files": len(files), "chunks": sum(1 for c in ix if c["subject"] == name)}
                import ocr as _ocr
                return self._send(200, {"subjects": list(subs.keys()), "stat": stat,
                                        "history": core.load_history()[:12],
                                        "ai": llm.masked(),
                                        "ocr": {"ok": _ocr.available(), "lang": _ocr.engine_name()}})
            if p == "/api/ai":
                return self._send(200, llm.masked())
            if p == "/api/ai/test":
                return self._send(200, llm.test())
            if p == "/api/ask":
                return self._send(200, brain.answer(q.get("q", ""), q.get("subject") or None,
                                                    use_ai=q.get("ai") != "0"))
            if p == "/api/files":
                s = q.get("subject")
                ix = [c for c in core.load_index() if c["subject"] == s]
                seen, out = set(), []
                for c in ix:
                    if c["file"] in seen:
                        continue
                    seen.add(c["file"])
                    out.append({"file": c["file"], "name": c["name"], "kind": c["kind"],
                                "chunks": sum(1 for x in ix if x["file"] == c["file"])})
                return self._send(200, {"subject": s, "files": out,
                                        "dir": str(core.subject_dir(s))})
            if p == "/api/concepts":
                return self._send(200, {"items": brain.concepts(q.get("subject"))})
            if p == "/api/concept":
                return self._send(200, brain.concept_detail(q.get("term"), q.get("subject")))
            return self._send(404, {"msg": "no route"})
        except Exception as e:
            traceback.print_exc()
            return self._send(200, {"status": "error", "msg": core.friendly_error(e)})

    def do_POST(self):
        u = urlparse(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            body = {}
        try:
            if u.path == "/api/upload":
                import base64
                name = body.get("name", "未命名.txt")
                try:
                    raw = base64.b64decode(body.get("data", ""))
                except Exception:
                    return self._send(200, {"ok": False,
                                            "msg": f"{name} 上传过程中出错了，请重新拖一次。"})
                if not raw:
                    return self._send(200, {"ok": False, "msg": f"{name} 是空文件，里面没有内容。"})
                tmpdir = Path(tempfile.mkdtemp(prefix="kemai_up_"))
                tmp = tmpdir / name
                tmp.write_bytes(raw)
                r = core.import_file(tmp, subject=body.get("subject") or None)
                try:
                    shutil.rmtree(tmpdir, ignore_errors=True)
                except Exception:
                    pass
                return self._send(200, r)
            if u.path == "/api/ai":
                llm.save_cfg(body)
                return self._send(200, llm.masked())
            if u.path == "/api/reclassify":
                r = core.reclassify(body.get("file"), body.get("subject"))
                return self._send(200, r)
            if u.path == "/api/correct":
                core.learn(body.get("subject"), body.get("text", ""))
                return self._send(200, {"ok": True})
            if u.path == "/api/subject":
                subs = core.load_subjects()
                name = (body.get("name") or "").strip()
                if name and name not in subs:
                    subs[name] = {"keywords": [w for w in (body.get("keywords") or "").split() if w],
                                  "learned": []}
                    core.save_subjects(subs)
                    core.subject_dir(name)
                return self._send(200, {"ok": True, "subjects": list(subs.keys())})
            return self._send(404, {"msg": "no route"})
        except Exception as e:
            traceback.print_exc()
            return self._send(200, {"status": "error", "msg": core.friendly_error(e)})


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def main():
    core.load_subjects()
    for n in core.load_subjects():
        core.subject_dir(n)
    port = int(sys.argv[1]) if len(sys.argv) > 1 else free_port()
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    url = f"http://127.0.0.1:{port}/"
    print("=" * 46)
    print("  课脉 已启动")
    print(f"  浏览器打开： {url}")
    print(f"  你的资料都存在： {core.DATA}")
    print("  关掉这个黑窗口 = 退出软件（数据不会丢）")
    print("=" * 46)
    threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出。")


if __name__ == "__main__":
    main()
