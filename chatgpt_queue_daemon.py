"""
Daemon central de fila unica do ChatGPT Image MCP (http://127.0.0.1:9364).

Todas as instancias do MCP (varios projetos abertos ao mesmo tempo) mandam os trabalhos para ca.
O daemon e o unico dono do Chrome isolado (porta CDP 9363) e processa um job por vez.
"""
import asyncio
import importlib
import json
import logging
import os
import random
import re
import sqlite3
import sys
import uuid
from collections import deque
from datetime import datetime

from aiohttp import web
from playwright.async_api import async_playwright

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import chatgptapi

DAEMON_HOST = "127.0.0.1"
DAEMON_PORT = int(os.environ.get("CHATGPT_DAEMON_PORT", "9364"))
DB_PATH = os.path.join(chatgptapi.CHROME_PROFILE_DIR, "chatgpt_queue.db")
LOG_PATH = os.path.join(chatgptapi.CHROME_PROFILE_DIR, "chatgpt_daemon.log")
STATUS_EM_ANDAMENTO = ("queued", "running", "uploading", "generating", "downloading")
CACHE_REDE_MAX = 12

log = logging.getLogger("chatgpt-image-daemon")

COLUNAS = [
    ("job_id", "TEXT PRIMARY KEY"),
    ("workspace", "TEXT"),
    ("prompt", "TEXT"),
    ("proporcao", "TEXT"),
    ("referencias_json", "TEXT"),
    ("fundo_transparente", "INTEGER DEFAULT 0"),
    ("prompt_bruto", "INTEGER DEFAULT 0"),
    ("output_path", "TEXT"),
    ("conversation_url", "TEXT"),
    ("status", "TEXT"),
    ("file_path", "TEXT"),
    ("files_json", "TEXT"),
    ("width", "INTEGER DEFAULT 0"),
    ("height", "INTEGER DEFAULT 0"),
    ("capture_source", "TEXT"),
    ("account_email", "TEXT"),
    ("response_text", "TEXT"),
    ("error", "TEXT"),
    ("elapsed_seconds", "REAL DEFAULT 0"),
    ("created_at", "TEXT"),
    ("updated_at", "TEXT"),
    ("priority", "INTEGER DEFAULT 100"),
]


def init_db():
    os.makedirs(chatgptapi.CHROME_PROFILE_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("CREATE TABLE IF NOT EXISTS jobs (%s)" % ", ".join(f"{n} {t}" for n, t in COLUNAS))
    existentes = {r[1] for r in c.execute("PRAGMA table_info(jobs)")}
    for nome, tipo in COLUNAS:
        if nome not in existentes:
            c.execute(f"ALTER TABLE jobs ADD COLUMN {nome} {tipo}")
    conn.commit()
    conn.close()


def db_save_job(job: dict):
    linha = {
        "job_id": job["job_id"],
        "workspace": job.get("workspace", ""),
        "prompt": job.get("prompt", ""),
        "proporcao": job.get("proporcao", ""),
        "referencias_json": json.dumps(job.get("referencias") or [], ensure_ascii=False),
        "fundo_transparente": int(bool(job.get("fundo_transparente"))),
        "prompt_bruto": int(bool(job.get("prompt_bruto"))),
        "output_path": job.get("output_path", ""),
        "conversation_url": job.get("conversation_url") or "",
        "status": job.get("status", "queued"),
        "file_path": job.get("file_path") or "",
        "files_json": json.dumps(job.get("files") or [], ensure_ascii=False),
        "width": int(job.get("width") or 0),
        "height": int(job.get("height") or 0),
        "capture_source": job.get("capture_source") or "",
        "account_email": job.get("account_email") or "",
        "response_text": job.get("response_text") or "",
        "error": job.get("error") or "",
        "elapsed_seconds": float(job.get("elapsed_seconds") or 0),
        "created_at": job.get("created_at", ""),
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "priority": int(job.get("priority", 100)),
    }
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        "INSERT OR REPLACE INTO jobs (%s) VALUES (%s)" % (", ".join(linha), ", ".join("?" for _ in linha)),
        list(linha.values()),
    )
    conn.commit()
    conn.close()


def db_list_recent_jobs(limit: int = 50):
    if not os.path.exists(DB_PATH):
        return []
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,))]
    conn.close()
    for r in rows:
        for campo, chave in (("referencias_json", "referencias"), ("files_json", "files")):
            try:
                r[chave] = json.loads(r.pop(campo) or "[]")
            except Exception:
                r[chave] = []
        r["fundo_transparente"] = bool(r.get("fundo_transparente"))
        r["prompt_bruto"] = bool(r.get("prompt_bruto"))
    return rows


class ChatGPTImageDaemon:
    """Fila unica + Chrome isolado (porta 9363, perfil ~/.chatgpt-image-profile)."""

    def __init__(self):
        self.queue = asyncio.PriorityQueue()
        self._counter = 0
        self.jobs = {}
        self.job_events = {}
        self.browser_lock = asyncio.Lock()
        self.playwright = None
        self.browser = None
        self.page = None
        self.config_padrao = chatgptapi.carregar_config()
        self.invisivel = bool(self.config_padrao.get("modo_invisivel", True))
        self.active_job_id = None
        self.account_email = ""
        self.logged_in = False
        self.recent_requests = deque(maxlen=30)
        self.cache_rede = {}
        self._attached_pages = set()

    def carregar_historico(self):
        for r in reversed(db_list_recent_jobs(100)):
            if r["status"] in STATUS_EM_ANDAMENTO:
                r["status"] = "interrupted"
                r["error"] = r.get("error") or "Daemon reiniciado antes de o job terminar."
                db_save_job(r)
            self.jobs[r["job_id"]] = r

    async def start(self):
        self.carregar_historico()
        self.playwright = await async_playwright().start()
        asyncio.create_task(self.worker_loop())

    async def stop(self):
        # Nao fecha o Chrome: ele continua logado para a proxima subida do daemon.
        if self.playwright:
            try:
                await self.playwright.stop()
            except Exception:
                pass

    def _attach_network_sniffer(self, page):
        """Guarda os bytes das imagens que passam pela rede: plano B se o download direto falhar."""
        if id(page) in self._attached_pages:
            return
        self._attached_pages.add(id(page))

        async def on_response(resp):
            try:
                url = resp.url
                if not chatgptapi.url_e_de_imagem(url):
                    return
                tipo = (resp.headers.get("content-type") or "").lower()
                tamanho = 0
                if tipo.startswith("image/"):
                    corpo = await resp.body()
                    tamanho = len(corpo)
                    if tamanho > 20000:
                        self.cache_rede[chatgptapi.chave_de_url(url)] = corpo
                        while len(self.cache_rede) > CACHE_REDE_MAX:
                            self.cache_rede.pop(next(iter(self.cache_rede)))
                self.recent_requests.append({
                    "time": datetime.now().isoformat(timespec="seconds"),
                    "url": url[:200],
                    "status": resp.status,
                    "content_type": tipo,
                    "image_bytes": tamanho,
                })
            except Exception:
                pass

        page.on("response", lambda r: asyncio.create_task(on_response(r)))

    async def ensure_browser_and_page(self, force_visible=None, navegar=True):
        primeiro_uso = not chatgptapi.ja_fez_login_inicial()
        if force_visible is not None:
            self.invisivel = not force_visible
        elif primeiro_uso:
            self.invisivel = False

        if not self.browser or not self.browser.is_connected() or (self.page and self.page.is_closed()):
            self.browser = None
            self.page = None
            endpoint = f"http://127.0.0.1:{chatgptapi.CHROME_PORT}"
            try:
                self.browser = await self.playwright.chromium.connect_over_cdp(endpoint)
            except Exception:
                chatgptapi.iniciar_chrome_chatgpt(invisivel=self.invisivel)
                for _ in range(30):
                    await asyncio.sleep(1.0)
                    try:
                        self.browser = await self.playwright.chromium.connect_over_cdp(endpoint)
                        break
                    except Exception:
                        pass
                if not self.browser:
                    raise RuntimeError(f"Nao foi possivel iniciar ou conectar ao Chrome na porta {chatgptapi.CHROME_PORT}")

        ctx = self.browser.contexts[0]
        if not self.page or self.page.is_closed():
            for pg in ctx.pages:
                if "chatgpt.com" in pg.url.lower():
                    self.page = pg
                    break
            if not self.page:
                self.page = ctx.pages[0] if ctx.pages else await ctx.new_page()

        self._attach_network_sniffer(self.page)
        await chatgptapi.posicionar_janela_chrome(self.page, invisivel=self.invisivel)

        if navegar and "chatgpt.com" not in self.page.url.lower():
            await self.page.goto(chatgptapi.carregar_seletores()["urls"]["home"], wait_until="domcontentloaded")
            await asyncio.sleep(2.5)

        await chatgptapi.aguardar_desafio(self.page, timeout_seg=20)
        logado, email = await chatgptapi.verificar_login_chatgpt(self.page)
        self.logged_in = logado
        if email:
            self.account_email = email
        if logado and not chatgptapi.ja_fez_login_inicial():
            chatgptapi.marcar_login_concluido()
        return self.page, logado, email

    def resolver_caminho_saida(self, job: dict) -> str:
        out_raw = os.path.expanduser((job.get("output_path") or "").strip().strip('"').strip("'"))
        ws = (job.get("workspace") or "").strip().strip('"').strip("'")
        nome_padrao = f"chatgpt_{job['job_id'][:8]}.png"

        if not out_raw:
            os.makedirs(chatgptapi.PASTA_SAIDA_PADRAO, exist_ok=True)
            return os.path.join(chatgptapi.PASTA_SAIDA_PADRAO, nome_padrao)

        if not os.path.isabs(out_raw) and ws and os.path.isdir(ws):
            out_abs = os.path.abspath(os.path.join(ws, out_raw))
        else:
            out_abs = os.path.abspath(out_raw)

        if os.path.splitext(out_abs)[1].lower() in (".png", ".jpg", ".jpeg", ".webp"):
            os.makedirs(os.path.dirname(out_abs), exist_ok=True)
            return out_abs
        os.makedirs(out_abs, exist_ok=True)
        return os.path.join(out_abs, nome_padrao)

    async def process_single_job(self, job: dict):
        job_id = job["job_id"]
        self.active_job_id = job_id
        job["status"] = "running"
        db_save_job(job)

        def mudar_status(nome):
            job["status"] = nome
            db_save_job(job)

        try:
            async with self.browser_lock:
                page, logado, email = await self.ensure_browser_and_page()
                if not logado:
                    self.invisivel = False
                    await chatgptapi.posicionar_janela_chrome(page, invisivel=False)
                    raise RuntimeError(
                        "Nao ha conta logada no ChatGPT (Chrome isolado, porta 9363). A janela foi aberta na tela: "
                        "faca login e rode de novo."
                    )

                job["account_email"] = email
                res = await chatgptapi.gerar_imagem_chatgpt(
                    page=page,
                    item=job,
                    config=self.config_padrao,
                    output_path=self.resolver_caminho_saida(job),
                    cache_rede=self.cache_rede,
                    ao_mudar_status=mudar_status,
                )
                job.update({
                    "file_path": res["file_path"],
                    "files": res["files"],
                    "width": res["width"],
                    "height": res["height"],
                    "capture_source": res["capture_source"],
                    "conversation_url": res["conversation_url"],
                    "response_text": res["response_text"],
                    "prompt_enviado": res["prompt_enviado"],
                    "elapsed_seconds": res["elapsed_seconds"],
                    "status": "completed",
                    "error": "",
                })
                db_save_job(job)
                log.info("job %s concluido em %ss -> %s", job_id, res["elapsed_seconds"], res["file_path"])

        except Exception as e:
            job["status"] = "failed"
            job["error"] = str(e)
            log.warning("job %s falhou: %s", job_id, e)
            try:
                if self.page and not self.page.is_closed():
                    job["conversation_url"] = job.get("conversation_url") or self.page.url
                    diag = await chatgptapi.coletar_diagnostico_pagina(
                        self.page,
                        motivo=f"Falha no job {job_id}: {e}",
                        recent_requests=list(self.recent_requests),
                        take_screenshot=True,
                    )
                    # Na resposta do job vai so o resumo; o relatorio inteiro fica em report_path.
                    job["diagnostics"] = {
                        "report_path": diag.get("report_path"),
                        "screenshot_path": diag.get("screenshot_path"),
                        "page_url": diag.get("page_url"),
                        "alerts_or_dialogs": (diag.get("dom_snapshot") or {}).get("alerts_or_dialogs", []),
                        "hint": "Leia report_path e screenshot_path; siga o protocolo de Auto-Healing da skill chatgpt-image.",
                    }
            except Exception:
                pass
            db_save_job(job)
        finally:
            self.active_job_id = None
            ev = self.job_events.get(job_id)
            if ev:
                ev.set()

    async def worker_loop(self):
        while True:
            _, _, job_id = await self.queue.get()
            job = self.jobs.get(job_id)
            if not job or job.get("status") == "cancelled":
                self.queue.task_done()
                continue
            try:
                await self.process_single_job(job)
            except Exception as e:
                log.exception("erro inesperado no worker: %s", e)
            self.queue.task_done()
            await asyncio.sleep(random.uniform(
                float(self.config_padrao.get("espera_minima", 4)),
                float(self.config_padrao.get("espera_maxima", 10)),
            ))

    def create_job(self, item: dict) -> dict:
        job_id = uuid.uuid4().hex[:12]
        prio = int(item.get("priority", 100))

        refs = item.get("referencias") or item.get("reference_images") or []
        if isinstance(refs, str):
            texto = refs.strip()
            if texto.startswith("["):
                try:
                    refs = json.loads(texto)
                except Exception:
                    refs = [texto]
            else:
                refs = [p.strip() for p in re.split(r"[;\n]", texto) if p.strip()]

        job = {
            "job_id": job_id,
            "workspace": item.get("workspace", ""),
            "prompt": (item.get("prompt") or item.get("text") or "").strip(),
            "proporcao": (item.get("proporcao") or self.config_padrao.get("proporcao_padrao") or "").strip(),
            "referencias": [str(r) for r in refs if r],
            "fundo_transparente": bool(item.get("fundo_transparente")),
            "prompt_bruto": bool(item.get("prompt_bruto")),
            "output_path": item.get("output_path", ""),
            "conversation_url": (item.get("conversation_url") or "").strip(),
            "timeout": item.get("timeout_geracao") or 0,
            "status": "queued",
            "file_path": "",
            "files": [],
            "width": 0,
            "height": 0,
            "capture_source": "",
            "account_email": self.account_email,
            "response_text": "",
            "error": "",
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "priority": prio,
        }
        self.jobs[job_id] = job
        self.job_events[job_id] = asyncio.Event()
        db_save_job(job)
        self._counter += 1
        self.queue.put_nowait((prio, self._counter, job_id))
        return job


daemon = ChatGPTImageDaemon()
routes = web.RouteTableDef()


def _estado_base() -> dict:
    return {
        "daemon_port": DAEMON_PORT,
        "chrome_port": chatgptapi.CHROME_PORT,
        "profile_dir": chatgptapi.CHROME_PROFILE_DIR,
        "invisivel": daemon.invisivel,
        "logged_in": daemon.logged_in,
        "account_email": daemon.account_email,
        "active_job_id": daemon.active_job_id,
        "queued_count": daemon.queue.qsize(),
    }


async def _esperar(eventos, timeout_sec):
    try:
        await asyncio.wait_for(asyncio.gather(*eventos), timeout=timeout_sec)
        return True
    except asyncio.TimeoutError:
        return False


@routes.get("/health")
async def handle_health(request: web.Request):
    return web.json_response({"ok": True, "service": "chatgpt-image-daemon", **_estado_base()})


@routes.post("/enqueue")
async def handle_enqueue(request: web.Request):
    data = await request.json()
    wait = bool(data.get("wait", True))
    timeout_sec = float(data.get("timeout", 900.0))

    if isinstance(data.get("items"), list):
        criados = [daemon.create_job(it) for it in data["items"]]
        terminou = True
        if wait and criados:
            terminou = await _esperar([daemon.job_events[j["job_id"]].wait() for j in criados], timeout_sec)
        jobs = [daemon.jobs[j["job_id"]] for j in criados]
        return web.json_response({
            "ok": all(j["status"] == "completed" for j in jobs),
            "wait_timed_out": not terminou,
            "jobs": jobs,
        })

    job = daemon.create_job(data)
    terminou = True
    if wait:
        terminou = await _esperar([daemon.job_events[job["job_id"]].wait()], timeout_sec)
    atual = daemon.jobs[job["job_id"]]
    return web.json_response({"ok": atual["status"] == "completed", "wait_timed_out": not terminou, "job": atual})


@routes.get("/queue")
async def handle_queue(request: web.Request):
    return web.json_response({"ok": True, **_estado_base(), "recent_jobs": db_list_recent_jobs(30)})


@routes.get("/jobs/{job_id}")
async def handle_job_status(request: web.Request):
    job_id = request.match_info["job_id"]
    job = daemon.jobs.get(job_id)
    if not job:
        return web.json_response({"ok": False, "error": f"Job {job_id} nao encontrado."}, status=404)
    if request.query.get("wait", "0") == "1" and job["status"] in STATUS_EM_ANDAMENTO:
        ev = daemon.job_events.get(job_id)
        if ev:
            await _esperar([ev.wait()], 900.0)
    return web.json_response({"ok": job["status"] == "completed", "job": daemon.jobs[job_id]})


@routes.post("/jobs/{job_id}/cancel")
async def handle_job_cancel(request: web.Request):
    job_id = request.match_info["job_id"]
    job = daemon.jobs.get(job_id)
    if not job:
        return web.json_response({"ok": False, "error": f"Job {job_id} nao encontrado."}, status=404)
    if job["status"] != "queued":
        return web.json_response({"ok": False, "error": f"So da para cancelar job na fila (status atual: {job['status']})."})
    job["status"] = "cancelled"
    db_save_job(job)
    ev = daemon.job_events.get(job_id)
    if ev:
        ev.set()
    return web.json_response({"ok": True, "job": job})


async def _visibilidade(visivel: bool, modo: str):
    async with daemon.browser_lock:
        page, logado, email = await daemon.ensure_browser_and_page(force_visible=visivel)
        return web.json_response({
            "ok": True,
            "mode": modo,
            "invisivel": daemon.invisivel,
            "chrome_port": chatgptapi.CHROME_PORT,
            "logged_in": logado,
            "account_email": email,
            "url": page.url,
        })


@routes.post("/browser/login")
async def handle_browser_login(request: web.Request):
    return await _visibilidade(True, "visible_for_login")


@routes.post("/browser/show")
async def handle_browser_show(request: web.Request):
    return await _visibilidade(True, "visible")


@routes.post("/browser/hide")
async def handle_browser_hide(request: web.Request):
    return await _visibilidade(False, "hidden_offscreen")


@routes.post("/diagnose")
async def handle_diagnose(request: web.Request):
    data = await request.json() if request.can_read_body else {}
    async with daemon.browser_lock:
        page, logado, email = await daemon.ensure_browser_and_page(navegar=False)
        diag = await chatgptapi.coletar_diagnostico_pagina(
            page,
            motivo="Manual diagnose requested",
            recent_requests=list(daemon.recent_requests),
            take_screenshot=bool(data.get("take_screenshot", True)),
        )
        return web.json_response({"ok": True, "logged_in": logado, "account_email": email, "diagnostics": diag})


@routes.post("/selectors")
async def handle_update_selectors(request: web.Request):
    novos = chatgptapi.atualizar_seletores(await request.json())
    return web.json_response({"ok": True, "selectors": novos})


@routes.post("/reload")
async def handle_reload(request: web.Request):
    importlib.reload(chatgptapi)
    daemon.config_padrao = chatgptapi.carregar_config()
    return web.json_response({
        "ok": True,
        "reloaded": "chatgptapi",
        "config": daemon.config_padrao,
        "selectors": chatgptapi.carregar_seletores(),
    })


async def on_startup(app: web.Application):
    init_db()
    logging.basicConfig(
        filename=LOG_PATH,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    await daemon.start()
    log.info("daemon no ar em http://%s:%s (Chrome CDP %s)", DAEMON_HOST, DAEMON_PORT, chatgptapi.CHROME_PORT)


async def on_cleanup(app: web.Application):
    await daemon.stop()


def main():
    app = web.Application()
    app.add_routes(routes)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    print(f"[*] ChatGPT Image Daemon em http://{DAEMON_HOST}:{DAEMON_PORT} (Chrome CDP {chatgptapi.CHROME_PORT})...")
    web.run_app(app, host=DAEMON_HOST, port=DAEMON_PORT, print=None, access_log=None)


if __name__ == "__main__":
    main()
