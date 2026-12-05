"""
Servidor MCP `chatgpt-image`: gera imagens no ChatGPT (https://chatgpt.com/) pela conta logada no
Chrome isolado, sem API da OpenAI. As tools so conversam com o daemon de fila (porta 9364),
que e iniciado sozinho na primeira chamada.
"""
import asyncio
import json
import os
import subprocess
import sys
from typing import Any, Dict, List, Optional, Union

import aiohttp
from mcp.server.fastmcp import FastMCP

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DAEMON_SCRIPT = os.path.join(BASE_DIR, "chatgpt_queue_daemon.py")
DAEMON_PORT = int(os.environ.get("CHATGPT_DAEMON_PORT", "9364"))
DAEMON_URL = f"http://127.0.0.1:{DAEMON_PORT}"

mcp = FastMCP("chatgpt-image")


async def _health(session) -> Optional[dict]:
    try:
        async with session.get(f"{DAEMON_URL}/health") as resp:
            if resp.status == 200:
                return await resp.json()
    except Exception:
        pass
    return None


async def ensure_daemon_running() -> Dict[str, Any]:
    timeout = aiohttp.ClientTimeout(total=3)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        saude = await _health(session)
        if saude:
            return saude

        if os.name == "nt":
            pythonw_exe = sys.executable.replace("python.exe", "pythonw.exe")
            if not os.path.exists(pythonw_exe):
                pythonw_exe = sys.executable
            cmd_str = f'"{pythonw_exe}" "{DAEMON_SCRIPT}"'
            ps_cmd = (
                f"Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
                f"-Arguments @{{CommandLine='{cmd_str}'; CurrentDirectory='{BASE_DIR}'}} | Out-Null"
            )
            subprocess.run(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            subprocess.Popen(
                [sys.executable, DAEMON_SCRIPT],
                cwd=BASE_DIR,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )

        for _ in range(30):
            await asyncio.sleep(0.5)
            saude = await _health(session)
            if saude:
                return saude

    raise RuntimeError(f"Nao foi possivel iniciar ou conectar ao ChatGPT Image Daemon na porta {DAEMON_PORT}.")


async def daemon_request(method: str, path: str, payload: Optional[dict] = None, timeout_sec: float = 600.0) -> dict:
    await ensure_daemon_running()
    timeout = aiohttp.ClientTimeout(total=timeout_sec)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        url = f"{DAEMON_URL}{path}"
        if method.upper() == "GET":
            async with session.get(url) as resp:
                return await resp.json()
        async with session.post(url, json=payload or {}) as resp:
            return await resp.json()


def _resumo_job(res: dict) -> Dict[str, Any]:
    job = res.get("job", {}) or {}
    return {
        "ok": res.get("ok", False),
        "job_id": job.get("job_id"),
        "status": job.get("status"),
        "file_path": job.get("file_path"),
        "files": job.get("files"),
        "width": job.get("width"),
        "height": job.get("height"),
        "conversation_url": job.get("conversation_url"),
        "response_text": job.get("response_text"),
        "capture_source": job.get("capture_source"),
        "account_email": job.get("account_email"),
        "elapsed_seconds": job.get("elapsed_seconds"),
        "error": job.get("error"),
        "diagnostics": job.get("diagnostics"),
        "wait_timed_out": res.get("wait_timed_out", False),
    }


@mcp.tool()
async def chatgpt_generate_image(
    prompt: str,
    output_path: str = "",
    proporcao: str = "",
    referencias: Optional[Union[List[str], str]] = None,
    conversation_url: str = "",
    fundo_transparente: bool = False,
    prompt_bruto: bool = False,
    priority: int = 100,
    workspace: str = "",
    wait: bool = True,
) -> Dict[str, Any]:
    """
    Gera 1 imagem no ChatGPT (gerador de imagens da conta logada, sem API da OpenAI) e salva em `output_path`.

    - `prompt`: descricao da imagem. O servidor ja acrescenta a ordem "gere a imagem direto, sem perguntas".
    - `output_path`: arquivo (.png, .jpg ou .webp) ou pasta. Relativo = dentro de `workspace`. Vazio = imagens_geradas/.
    - `proporcao`: "1:1", "2:3", "3:2", "9:16", "16:9", "4:5", "3:4", "4:3". O ChatGPT entrega 1024x1024,
      1024x1536 ou 1536x1024; as outras proporcoes sao pedidas no texto e ele aproxima.
    - `referencias`: caminhos locais de imagens anexadas ao prompt (produto, rosto, estilo, imagem a editar).
    - `conversation_url`: `conversation_url` de um job anterior, para pedir ajuste na MESMA conversa
      ("deixe o fundo mais claro"). Vazio = conversa nova.
    - `fundo_transparente`: pede PNG com fundo transparente.
    - `prompt_bruto`: envia o prompt exatamente como veio, sem o texto de apoio.
    - `wait=False`: devolve o `job_id` na hora; acompanhe com `chatgpt_queue_status`.

    Uma geracao leva de 30 s a 3 min. Se voltar `status="failed"`, leia `error` (recusa de conteudo, limite de
    uso, login) e `diagnostics` (protocolo de Auto-Healing da skill `chatgpt-image`).
    """
    payload = {
        "prompt": prompt,
        "output_path": output_path,
        "proporcao": proporcao,
        "referencias": referencias or [],
        "conversation_url": conversation_url,
        "fundo_transparente": fundo_transparente,
        "prompt_bruto": prompt_bruto,
        "priority": priority,
        "workspace": workspace or os.getcwd(),
        "wait": wait,
        "timeout": 600,
    }
    res = await daemon_request("POST", "/enqueue", payload, timeout_sec=650.0 if wait else 30.0)
    return _resumo_job(res)


@mcp.tool()
async def chatgpt_generate_batch(
    items: Union[List[Dict[str, Any]], str],
    workspace: str = "",
    wait: bool = True,
) -> Dict[str, Any]:
    """
    Enfileira varias imagens de uma vez na fila central (porta 9364). Cada item aceita os mesmos campos de
    `chatgpt_generate_image` (`prompt`, `output_path`, `proporcao`, `referencias`, `conversation_url`,
    `fundo_transparente`, `prompt_bruto`, `priority`). Os jobs rodam um por vez, com pausa entre eles.
    Para lotes grandes use `wait=False` e acompanhe com `chatgpt_queue_status`.
    """
    if isinstance(items, str):
        items = json.loads(items)
    ws = workspace or os.getcwd()
    norm_items = []
    for it in items:
        copia = dict(it)
        copia.setdefault("workspace", ws)
        norm_items.append(copia)

    espera = 300.0 * max(1, len(norm_items))
    res = await daemon_request(
        "POST",
        "/enqueue",
        {"items": norm_items, "wait": wait, "timeout": espera},
        timeout_sec=espera + 50.0 if wait else 30.0,
    )
    return {
        "ok": res.get("ok", False),
        "wait_timed_out": res.get("wait_timed_out", False),
        "jobs": [_resumo_job({"ok": j.get("status") == "completed", "job": j}) for j in res.get("jobs", [])],
    }


@mcp.tool()
async def chatgpt_queue_status(
    job_id: str = "",
    wait: bool = False,
    cancel: bool = False,
) -> Dict[str, Any]:
    """
    Sem `job_id`: mostra a fila central (job ativo, quantos na fila, conta logada, ultimos 30 jobs).
    Com `job_id`: mostra aquele job; `wait=True` espera ele terminar; `cancel=True` cancela se ainda estiver na fila.
    """
    jid = job_id.strip()
    if jid and cancel:
        return await daemon_request("POST", f"/jobs/{jid}/cancel", timeout_sec=15.0)
    if jid:
        q = "?wait=1" if wait else ""
        return await daemon_request("GET", f"/jobs/{jid}{q}", timeout_sec=950.0 if wait else 15.0)
    return await daemon_request("GET", "/queue", timeout_sec=15.0)


@mcp.tool()
async def chatgpt_login_browser() -> Dict[str, Any]:
    """
    Abre na tela o Chrome isolado do ChatGPT (porta 9363, perfil ~/.chatgpt-image-profile) para o usuario
    fazer login uma unica vez. Devolve `logged_in` e `account_email`. Depois do login, chame `chatgpt_hide_browser`.
    """
    return await daemon_request("POST", "/browser/login", timeout_sec=90.0)


@mcp.tool()
async def chatgpt_show_browser() -> Dict[str, Any]:
    """Traz a janela do Chrome do ChatGPT para a tela (X=120, Y=90) para acompanhar a geracao ao vivo."""
    return await daemon_request("POST", "/browser/show", timeout_sec=90.0)


@mcp.tool()
async def chatgpt_hide_browser() -> Dict[str, Any]:
    """Esconde a janela do Chrome do ChatGPT fora da tela (X=-2400, Y=0). Ela continua ativa, sem minimizar."""
    return await daemon_request("POST", "/browser/hide", timeout_sec=90.0)


@mcp.tool()
async def chatgpt_diagnose(take_screenshot: bool = True) -> Dict[str, Any]:
    """
    [AUTO-HEALING] Inspeciona a pagina aberta do ChatGPT: botoes, editores, inputs de arquivo, imagens,
    ultimos turnos da conversa, data-testids, alertas, requisicoes de imagem recentes e screenshot
    (`diagnostics/last_diagnostic_screenshot.png`). Use para descobrir qual seletor mudou.
    """
    return await daemon_request("POST", "/diagnose", {"take_screenshot": take_screenshot}, timeout_sec=90.0)


@mcp.tool()
async def chatgpt_update_selectors(updates: Dict[str, Any]) -> Dict[str, Any]:
    """
    [AUTO-HEALING] Atualiza `selectors.json` na hora, sem reiniciar o daemon. Exemplo:
    `{"selectors": {"send_btn": "button[data-testid=\\"novo-id\\"]"}}`. Tambem aceita `image_url_patterns`,
    `prompt_templates`, `aspect_hints` e `urls`.
    """
    return await daemon_request("POST", "/selectors", updates, timeout_sec=20.0)


@mcp.tool()
async def chatgpt_reload_daemon() -> Dict[str, Any]:
    """[AUTO-HEALING] Recarrega `chatgptapi.py`, `config.json` e `selectors.json` no daemon, sem derrubar a fila."""
    return await daemon_request("POST", "/reload", {}, timeout_sec=20.0)


if __name__ == "__main__":
    mcp.run()
