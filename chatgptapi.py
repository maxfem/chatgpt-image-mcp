"""
Motor Playwright do ChatGPT Image MCP.

Controla um Google Chrome isolado (porta CDP 9363, perfil ~/.chatgpt-image-profile) logado na conta
do ChatGPT do usuario e gera imagens pela interface web (https://chatgpt.com/), sem API da OpenAI.

Tudo que depende da interface do ChatGPT (seletores, padroes de URL de imagem, textos do prompt)
fica em `selectors.json`, recarregado a cada uso (Auto-Healing sem reiniciar o daemon).
"""
import asyncio
import base64
import io
import json
import os
import platform
import re
import shutil
import subprocess
import time
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SELECTORS_PATH = os.path.join(BASE_DIR, "selectors.json")
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
DIAGNOSTICS_DIR = os.path.join(BASE_DIR, "diagnostics")
PASTA_SAIDA_PADRAO = os.path.join(BASE_DIR, "imagens_geradas")

# ==========================================
# PERFIL ISOLADO MULTIPLATAFORMA E PORTA CDP
# ==========================================
CHROME_PORT = int(os.environ.get("CHATGPT_CHROME_PORT", "9363"))
JANELA_LARGURA = 1280
JANELA_ALTURA = 860


def obter_diretorio_perfil() -> str:
    env_dir = os.environ.get("CHATGPT_PROFILE_DIR")
    if env_dir:
        return env_dir
    if os.name == "nt" and os.path.exists(r"C:\chatgpt-mcp-profile"):
        return r"C:\chatgpt-mcp-profile"
    return os.path.join(os.path.expanduser("~"), ".chatgpt-image-profile")


CHROME_PROFILE_DIR = obter_diretorio_perfil()
LOGIN_MARKER_FILE = os.path.join(CHROME_PROFILE_DIR, ".login_completed")


def ja_fez_login_inicial() -> bool:
    return os.path.exists(LOGIN_MARKER_FILE)


def marcar_login_concluido():
    os.makedirs(CHROME_PROFILE_DIR, exist_ok=True)
    with open(LOGIN_MARKER_FILE, "w", encoding="utf-8") as f:
        f.write(datetime.now().isoformat())


def detectar_executavel_chrome() -> str:
    """Detecta o executavel do Google Chrome (Windows, macOS ou Linux)."""
    env_chrome = os.environ.get("CHATGPT_CHROME_EXE")
    if env_chrome and os.path.exists(env_chrome):
        return env_chrome

    sistema = platform.system().lower()
    candidatos = []
    if sistema == "windows":
        local_app = os.environ.get("LOCALAPPDATA", "")
        prog_files = os.environ.get("PROGRAMFILES", r"C:\Program Files")
        prog_x86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        candidatos = [
            os.path.join(prog_files, r"Google\Chrome\Application\chrome.exe"),
            os.path.join(prog_x86, r"Google\Chrome\Application\chrome.exe"),
            os.path.join(local_app, r"Google\Chrome\Application\chrome.exe"),
        ]
    elif sistema == "darwin":
        candidatos = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            os.path.expanduser("~/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            "/Applications/Google Chrome Beta.app/Contents/MacOS/Google Chrome Beta",
        ]
    else:
        for cmd in ("google-chrome", "google-chrome-stable", "chromium-browser", "chromium"):
            achado = shutil.which(cmd)
            if achado:
                candidatos.append(achado)

    for c in candidatos:
        if c and os.path.exists(c):
            return c
    raise FileNotFoundError(
        "Google Chrome nao encontrado automaticamente. Defina a variavel de ambiente CHATGPT_CHROME_EXE."
    )


# ==========================================
# HOT-RELOAD DE SELETORES (AUTO-HEALING)
# ==========================================
DEFAULT_SELECTORS = {
    "urls": {
        "home": "https://chatgpt.com/",
        "session_api": "/api/auth/session",
    },
    "selectors": {
        "prompt_editor": '#prompt-textarea, div.ProseMirror[contenteditable="true"], textarea[data-testid="prompt-textarea"], textarea#mobile-composer-prompt, form textarea',
        "send_btn": 'button[data-testid="send-button"], #composer-submit-button, button[aria-label="Send prompt"], button[aria-label="Enviar prompt"], button[type="submit"][aria-label^="Enviar"], button[type="submit"][aria-label^="Send"], form:has([contenteditable="true"], textarea) button[type="submit"]',
        "stop_btn": 'button[data-testid="stop-button"], button[aria-label^="Stop"], button[aria-label^="Interromper"], button[aria-label^="Parar"]',
        "file_input": 'input[type="file"]',
        "assistant_message": '[data-response-body], [data-message-author-role="assistant"], li[data-message-role="assistant"]',
        "user_message": '[data-user-message-bubble], [data-message-author-role="user"], li[data-message-role="user"]',
        "turn_container": '[data-turn-key], article, [data-testid^="conversation-turn-"], li[data-message-role]',
        # Imagem gerada (alem dos padroes de URL): na interface logada o src e um blob:.
        "generated_img": '[data-testid="generated-image-gallery"] img, [data-testid="generated-image-preview"] img',
        # Turno concluido: o proprio turno casa com `turn_done_self` ou contem `turn_done_marker`.
        "turn_done_self": 'li[data-message-complete]',
        "turn_done_marker": '[data-conversation-role="assistant"][data-final-response], [data-testid="copy-turn-action-button"], [data-testid="good-response-turn-action-button"]',
        "login_btn": '[data-testid="login-button"], a[href*="/auth/login"], button:has-text("Log in"), button:has-text("Entrar")',
        "profile_btn": '[data-testid="accounts-profile-button"], [data-testid="profile-button"]',
        "tools_btn": '#system-hint-button, button[data-testid="composer-plus-btn"], button[aria-label="Choose tool"], button[aria-label="Escolher ferramenta"]',
        "tool_create_image": '[role="menuitemradio"]:has-text("Create image"), [role="menuitemradio"]:has-text("Criar imagem"), [role="menuitem"]:has-text("Create image"), [role="menuitem"]:has-text("Criar imagem")',
        "alerts": '[role="alert"], [data-testid*="error"], .text-token-text-error',
    },
    # Trechos de URL que identificam uma imagem gerada/hospedada pelo ChatGPT.
    "image_url_patterns": [
        "/backend-api/estuary/content",
        "/backend-api/files/",
        "oaiusercontent.com",
    ],
    # Texto que embrulha o prompt do usuario. {proporcao}, {extras} e {prompt} sao substituidos.
    "prompt_templates": {
        "nova": (
            "Gere uma imagem agora com a ferramenta de criação de imagens. "
            "Não responda com texto e não faça perguntas: gere direto.{proporcao}{extras}\n\n{prompt}"
        ),
        "continuar": (
            "Gere uma nova versão da imagem com a alteração abaixo. "
            "Não responda com texto e não faça perguntas: gere direto.{proporcao}{extras}\n\n{prompt}"
        ),
        "referencias": " Use as imagens anexadas como referência.",
        "fundo_transparente": " Fundo transparente (PNG com canal alfa).",
    },
    "aspect_hints": {
        "1:1": " Proporção quadrada 1:1 (1024x1024).",
        "2:3": " Proporção vertical 2:3 (1024x1536).",
        "3:4": " Proporção vertical 3:4.",
        "4:5": " Proporção vertical 4:5.",
        "9:16": " Proporção vertical 9:16.",
        "3:2": " Proporção horizontal 3:2 (1536x1024).",
        "4:3": " Proporção horizontal 4:3.",
        "16:9": " Proporção horizontal 16:9.",
    },
    # Sinais de texto de que a pagina e um desafio/bloqueio e nao o ChatGPT.
    "challenge_titles": ["Just a moment", "Um momento", "Attention Required"],
}


def carregar_seletores() -> dict:
    """Recarrega selectors.json a cada chamada (Auto-Healing sem reiniciar processos)."""
    dados = json.loads(json.dumps(DEFAULT_SELECTORS))
    if os.path.exists(SELECTORS_PATH):
        try:
            with open(SELECTORS_PATH, "r", encoding="utf-8") as f:
                custom = json.load(f)
            for k, v in custom.items():
                if isinstance(v, dict) and isinstance(dados.get(k), dict):
                    dados[k].update(v)
                else:
                    dados[k] = v
        except Exception as e:
            print(f"[!] Aviso ao ler selectors.json: {e}")
    return dados


def atualizar_seletores(novos_dados: dict) -> dict:
    atual = carregar_seletores()
    for k, v in (novos_dados or {}).items():
        if isinstance(v, dict) and isinstance(atual.get(k), dict):
            atual[k].update(v)
        else:
            atual[k] = v
    with open(SELECTORS_PATH, "w", encoding="utf-8") as f:
        json.dump(atual, f, indent=2, ensure_ascii=False)
    return atual


CONFIG_PADRAO = {
    "processos_simultaneos": 1,
    "espera_minima": 4,
    "espera_maxima": 10,
    "modo_invisivel": True,
    "proporcao_padrao": "",
    "modelo_url": "",
    "usar_ferramenta_imagem": False,
    "chat_temporario": False,
    "timeout_geracao_seg": 420,
    "estabilidade_seg": 8,
    "tolerancia_sem_imagem_seg": 150,
    "lado_minimo_px": 256,
}


def carregar_config() -> dict:
    cfg = dict(CONFIG_PADRAO)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg.update(json.load(f))
        except Exception:
            pass
    return cfg


def resolver_caminho_midia(caminho, workspace=""):
    """Resolve o caminho de uma imagem de referencia (absoluto, relativo ao workspace ou a pasta de saida)."""
    if not caminho:
        return None
    caminho = os.path.expanduser(str(caminho).strip().strip('"').strip("'"))
    if os.path.isabs(caminho):
        return caminho
    for base in (workspace, os.getcwd(), PASTA_SAIDA_PADRAO):
        if base:
            cand = os.path.join(base, caminho)
            if os.path.exists(cand):
                return os.path.abspath(cand)
    return os.path.abspath(caminho)


def montar_prompt(item: dict) -> str:
    """Embrulha o prompt do usuario com a instrucao de gerar imagem, proporcao e extras."""
    prompt = (item.get("prompt") or "").strip()
    if item.get("prompt_bruto"):
        return prompt
    sels = carregar_seletores()
    tpl = sels["prompt_templates"]
    prop = (item.get("proporcao") or "").strip()
    dica_prop = sels["aspect_hints"].get(prop, f" Proporção {prop}." if prop else "")
    extras = ""
    if item.get("referencias"):
        extras += tpl.get("referencias", "")
    if item.get("fundo_transparente"):
        extras += tpl.get("fundo_transparente", "")
    base = tpl["continuar"] if item.get("conversation_url") else tpl["nova"]
    return base.replace("{proporcao}", dica_prop).replace("{extras}", extras).replace("{prompt}", prompt)


# ==========================================
# CONTROLE DO CHROME E JANELA OFF-SCREEN
# ==========================================
def iniciar_chrome_chatgpt(invisivel=True, porta=CHROME_PORT, profile_dir=CHROME_PROFILE_DIR):
    """Inicia o Google Chrome do sistema em perfil isolado. Nunca headless: o ChatGPT bloqueia."""
    chrome_exe = detectar_executavel_chrome()
    os.makedirs(profile_dir, exist_ok=True)
    home = carregar_seletores()["urls"]["home"]
    pos_arg = "--window-position=-2400,0" if invisivel else "--window-position=120,90"
    args_list = [
        f"--remote-debugging-port={porta}",
        f'--user-data-dir="{profile_dir}"' if os.name == "nt" else f"--user-data-dir={profile_dir}",
        f"--window-size={JANELA_LARGURA},{JANELA_ALTURA}",
        pos_arg,
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
        f'"{home}"' if os.name == "nt" else home,
    ]
    if os.name == "nt":
        cmd_str = f'"{chrome_exe}" ' + " ".join(args_list)
        ps_cmd = (
            f"Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
            f"-Arguments @{{CommandLine='{cmd_str}'}} | Out-Null"
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        subprocess.Popen(
            [chrome_exe] + args_list,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )


async def posicionar_janela_chrome(page, invisivel=True):
    """Move a janela para fora da tela (-2400, 0) ou para a tela (120, 90). Sempre windowState normal."""
    try:
        cdp = await page.context.new_cdp_session(page)
        win_info = await cdp.send("Browser.getWindowForTarget")
        await cdp.send(
            "Browser.setWindowBounds",
            {
                "windowId": win_info["windowId"],
                "bounds": {
                    "left": -2400 if invisivel else 120,
                    "top": 0 if invisivel else 90,
                    "width": JANELA_LARGURA,
                    "height": JANELA_ALTURA,
                    "windowState": "normal",
                },
            },
        )
        if not invisivel:
            try:
                await cdp.send("Page.bringToFront")
            except Exception:
                pass
        await cdp.detach()
        return True
    except Exception as e:
        print(f"[!] Aviso ao posicionar janela via CDP: {e}")
        return False


# ==========================================
# LOGIN E ESTADO DA PAGINA
# ==========================================
async def aguardar_desafio(page, timeout_seg=40) -> bool:
    """Espera a tela de verificacao (Cloudflare) sair. Retorna False se ela nao sair."""
    titulos = carregar_seletores().get("challenge_titles", [])
    fim = time.monotonic() + timeout_seg
    while time.monotonic() < fim:
        try:
            titulo = await page.title()
        except Exception:
            titulo = ""
        if not any(t.lower() in titulo.lower() for t in titulos):
            return True
        await asyncio.sleep(1.5)
    return False


async def verificar_login_chatgpt(page):
    """Retorna (logado, email). Usa /api/auth/session e cai para o DOM se a chamada falhar."""
    sels = carregar_seletores()
    try:
        dados = await page.evaluate(
            """async (path) => {
                try {
                    const r = await fetch(path, {credentials: 'include'});
                    if (!r.ok) return {status: r.status};
                    const j = await r.json();
                    return {status: 200, email: (j && j.user && j.user.email) || '', has_user: !!(j && j.user)};
                } catch (e) { return {status: 0, error: String(e)}; }
            }""",
            sels["urls"]["session_api"],
        )
        if dados.get("status") == 200:
            return bool(dados.get("has_user")), dados.get("email") or ""
    except Exception:
        pass

    s = sels["selectors"]
    try:
        if await page.locator(s["profile_btn"]).count() > 0:
            return True, ""
        if await page.locator(s["login_btn"]).count() > 0:
            return False, ""
        return await page.locator(s["prompt_editor"]).count() > 0, ""
    except Exception:
        return False, ""


JS_ESTADO = """(a) => {
    const chaveDe = (src) => { const m = src.match(/file[-_][A-Za-z0-9]{8,}/); return m ? m[0] : src.split('?')[0]; };
    const visivel = (el) => !!el && el.getClientRects().length > 0;
    const imagens = [];
    const vistos = new Set();
    for (const img of document.querySelectorAll('main img, article img')) {
        const src = img.currentSrc || img.src || '';
        if (!src || src.startsWith('data:')) continue;
        const alt = img.alt || '';
        let gerada = false;
        try { gerada = img.matches(a.generated_img); } catch (e) {}
        if (!gerada && !a.patterns.some(p => src.includes(p)) && !/generated|gerada/i.test(alt)) continue;
        if (img.closest('form')) continue;
        if (img.closest(a.user_message)) continue;
        const turno = img.closest(a.turn_container);
        if (turno && turno.querySelector(a.user_message) && !turno.querySelector(a.assistant_message) && !turno.matches(a.assistant_message)) continue;
        const chave = chaveDe(src);
        if (vistos.has(chave)) continue;
        vistos.add(chave);
        imagens.push({src, chave, alt, w: img.naturalWidth, h: img.naturalHeight, complete: img.complete});
    }
    const msgs = Array.from(document.querySelectorAll(a.assistant_message));
    const ultima = msgs[msgs.length - 1];
    const turnos = Array.from(document.querySelectorAll(a.turn_container));
    const ultimoTurno = turnos[turnos.length - 1];
    let stop = false, done = false, alertas = [];
    try { stop = Array.from(document.querySelectorAll(a.stop_btn)).some(visivel); } catch (e) {}
    try {
        const temResposta = !!ultimoTurno && (ultimoTurno.matches(a.assistant_message) || !!ultimoTurno.querySelector(a.assistant_message));
        const deUsuario = !!ultimoTurno && !temResposta && (ultimoTurno.matches(a.user_message) || !!ultimoTurno.querySelector(a.user_message));
        done = !!ultimoTurno && !deUsuario && (ultimoTurno.matches(a.turn_done_self) || !!ultimoTurno.querySelector(a.turn_done_marker));
    } catch (e) {}
    try { alertas = Array.from(document.querySelectorAll(a.alerts)).map(e => (e.innerText || '').trim()).filter(Boolean).slice(0, 5); } catch (e) {}
    return {
        url: location.href,
        imagens,
        qtd_respostas: msgs.length,
        texto_resposta: ultima ? (ultima.innerText || '').trim().slice(0, 1500) : '',
        texto_turno: ultimoTurno ? (ultimoTurno.innerText || '').trim().slice(0, 1500) : '',
        stop_visivel: stop,
        turno_concluido: done,
        alertas,
    };
}"""


async def ler_estado(page) -> dict:
    sels = carregar_seletores()
    s = sels["selectors"]
    return await page.evaluate(
        JS_ESTADO,
        {
            "patterns": sels["image_url_patterns"],
            "assistant_message": s["assistant_message"],
            "user_message": s["user_message"],
            "turn_container": s["turn_container"],
            "turn_done_marker": s["turn_done_marker"],
            "turn_done_self": s["turn_done_self"],
            "generated_img": s["generated_img"],
            "stop_btn": s["stop_btn"],
            "alerts": s["alerts"],
        },
    )


def chave_de_url(url: str) -> str:
    m = re.search(r"file[-_][A-Za-z0-9]{8,}", url or "")
    return m.group(0) if m else (url or "").split("?")[0]


def url_e_de_imagem(url: str) -> bool:
    return any(p in (url or "") for p in carregar_seletores()["image_url_patterns"])


# ==========================================
# DIAGNOSTICO AUTO-HEALING
# ==========================================
async def coletar_diagnostico_pagina(page, motivo="", recent_requests=None, take_screenshot=True) -> dict:
    """Snapshot da pagina (botoes, editores, imagens, alertas, screenshot) para o agente consertar seletores."""
    os.makedirs(DIAGNOSTICS_DIR, exist_ok=True)
    screenshot_path = os.path.join(DIAGNOSTICS_DIR, "last_diagnostic_screenshot.png")
    report_path = os.path.join(DIAGNOSTICS_DIR, "last_diagnostic_report.json")

    diag = {
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "reason": motivo,
        "selectors_file": SELECTORS_PATH,
        "api_file": os.path.abspath(__file__),
        "current_selectors": carregar_seletores(),
        "recent_image_requests": recent_requests or [],
        "page_url": None,
        "state": {},
        "dom_snapshot": {},
        "screenshot_path": None,
        "auto_healing_instructions": (
            "Se a interface do ChatGPT mudou: 1) compare `current_selectors.selectors` com `dom_snapshot.buttons`, "
            "`dom_snapshot.editors`, `dom_snapshot.file_inputs` e `dom_snapshot.images`; 2) veja `screenshot_path`; "
            "3) corrija com a tool `chatgpt_update_selectors` (ou edite `chatgptapi.py` e chame `chatgpt_reload_daemon`); "
            "4) rode o job de novo."
        ),
    }

    if not page or page.is_closed():
        diag["error"] = "Page is closed or unavailable"
        return diag

    try:
        diag["page_url"] = page.url
        try:
            diag["state"] = await ler_estado(page)
        except Exception as e:
            diag["state_error"] = str(e)
        diag["dom_snapshot"] = await page.evaluate("""() => {
            const vis = (el) => el.getClientRects().length > 0;
            const buttons = Array.from(document.querySelectorAll('button, [role="button"], [role="menuitem"], [role="menuitemradio"], [role="tab"], a[href*="auth"]'))
                .filter(vis)
                .map(el => ({
                    tag: el.tagName.toLowerCase(),
                    text: (el.innerText || '').trim().slice(0, 60),
                    ariaLabel: el.getAttribute('aria-label') || '',
                    testid: el.getAttribute('data-testid') || '',
                    id: el.id || '',
                    disabled: !!el.disabled,
                }))
                .filter(b => b.text || b.ariaLabel || b.testid || b.id);
            const editors = Array.from(document.querySelectorAll('[contenteditable="true"], textarea'))
                .map(el => ({
                    tag: el.tagName.toLowerCase(),
                    id: el.id || '',
                    classes: (el.className || '').toString().slice(0, 100),
                    placeholder: el.getAttribute('placeholder') || el.getAttribute('data-placeholder') || el.getAttribute('aria-label') || '',
                    visible: vis(el),
                }));
            const fileInputs = Array.from(document.querySelectorAll('input[type="file"]'))
                .map(el => ({id: el.id || '', accept: el.accept || '', multiple: el.multiple, testid: el.getAttribute('data-testid') || ''}));
            const images = Array.from(document.querySelectorAll('main img, article img'))
                .map(el => ({
                    src: (el.currentSrc || el.src || '').slice(0, 200),
                    alt: (el.alt || '').slice(0, 80),
                    w: el.naturalWidth, h: el.naturalHeight,
                    inForm: !!el.closest('form'),
                    role: (el.closest('[data-message-author-role]') || {getAttribute: () => ''}).getAttribute('data-message-author-role') || '',
                }));
            const turns = Array.from(document.querySelectorAll('article, [data-testid^="conversation-turn-"]'))
                .slice(-4)
                .map(el => ({
                    tag: el.tagName.toLowerCase(),
                    testid: el.getAttribute('data-testid') || '',
                    turn: el.getAttribute('data-turn') || '',
                    text: (el.innerText || '').trim().slice(0, 300),
                }));
            const testids = Array.from(new Set(Array.from(document.querySelectorAll('[data-testid]')).map(e => e.getAttribute('data-testid')))).slice(0, 150);
            const alerts = Array.from(document.querySelectorAll('[role="alert"], [role="dialog"]'))
                .map(e => (e.innerText || '').trim().slice(0, 400)).filter(Boolean);
            return {title: document.title, buttons: buttons.slice(0, 150), editors, file_inputs: fileInputs,
                    images: images.slice(-30), last_turns: turns, data_testids: testids, alerts_or_dialogs: alerts};
        }""")
        if take_screenshot:
            await page.screenshot(path=screenshot_path, full_page=False)
            diag["screenshot_path"] = screenshot_path
    except Exception as e:
        diag["collect_error"] = str(e)

    try:
        with open(report_path, "w", encoding="utf-8") as f:
            json.dump(diag, f, indent=2, ensure_ascii=False)
        diag["report_path"] = report_path
    except Exception:
        pass
    return diag


# ==========================================
# GERACAO DE IMAGEM
# ==========================================
async def _abrir_conversa(page, item, config):
    sels = carregar_seletores()
    destino = (item.get("conversation_url") or "").strip()
    if not destino:
        destino = sels["urls"]["home"]
        params = []
        if config.get("modelo_url"):
            params.append(f"model={config['modelo_url']}")
        if config.get("chat_temporario"):
            params.append("temporary-chat=true")
        if params:
            destino += "?" + "&".join(params)
    await page.goto(destino, wait_until="domcontentloaded")
    if not await aguardar_desafio(page):
        raise RuntimeError(
            "O ChatGPT ficou preso na tela de verificacao (Cloudflare). Chame chatgpt_show_browser, "
            "resolva a verificacao na janela e rode de novo."
        )
    editor = page.locator(sels["selectors"]["prompt_editor"]).first
    await editor.wait_for(state="visible", timeout=45000)
    await asyncio.sleep(1.2)
    return editor


async def _selecionar_ferramenta_imagem(page) -> bool:
    """Tenta ligar a ferramenta 'Criar imagem' do compositor. Opcional: o prompt ja pede a imagem."""
    s = carregar_seletores()["selectors"]
    try:
        btn = page.locator(s["tools_btn"]).first
        if await btn.count() == 0:
            return False
        await btn.click(timeout=4000)
        await asyncio.sleep(0.6)
        opcao = page.locator(s["tool_create_image"]).first
        if await opcao.count() == 0:
            await page.keyboard.press("Escape")
            return False
        await opcao.click(timeout=4000)
        await asyncio.sleep(0.5)
        return True
    except Exception:
        try:
            await page.keyboard.press("Escape")
        except Exception:
            pass
        return False


async def _anexar_referencias(page, caminhos):
    s = carregar_seletores()["selectors"]
    faltando = [c for c in caminhos if not os.path.exists(c)]
    if faltando:
        raise FileNotFoundError(f"Imagem de referencia nao encontrada: {', '.join(faltando)}")
    entrada = page.locator(s["file_input"])
    total = await entrada.count()
    if total == 0:
        raise RuntimeError("Campo de upload (input[type=file]) nao encontrado no compositor do ChatGPT.")
    # Prefere o input que aceita imagem; cai no primeiro se nenhum declarar.
    alvo = entrada.first
    for i in range(total):
        cand = entrada.nth(i)
        aceita = (await cand.get_attribute("accept")) or ""
        if "image" in aceita or not aceita:
            alvo = cand
            if "image" in aceita:
                break
    await alvo.set_input_files(caminhos)
    await asyncio.sleep(1.5)


async def _digitar_prompt(page, editor, texto: str):
    await editor.click()
    # Limpa rascunho que tenha sobrado no compositor.
    await page.keyboard.press("Meta+A" if platform.system() == "Darwin" else "Control+A")
    await page.keyboard.press("Backspace")
    linhas = texto.replace("\r\n", "\n").split("\n")
    for i, linha in enumerate(linhas):
        if linha:
            await page.keyboard.insert_text(linha)
        if i < len(linhas) - 1:
            await page.keyboard.press("Shift+Enter")
    await asyncio.sleep(0.5)


async def _enviar(page, editor, espera_upload_seg=20):
    """Clica no botao de enviar quando ele habilita (o upload das referencias segura o botao)."""
    s = carregar_seletores()["selectors"]
    botao = page.locator(s["send_btn"]).first
    fim = time.monotonic() + espera_upload_seg
    while time.monotonic() < fim:
        try:
            if await botao.count() > 0 and await botao.is_enabled():
                await botao.click()
                return "click"
        except Exception:
            pass
        await asyncio.sleep(1.0)
    await editor.click()
    await page.keyboard.press("Enter")
    return "enter"


def _detectar_formato(dados: bytes) -> str:
    if dados[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if dados[:3] == b"\xff\xd8\xff":
        return "jpg"
    if dados[:4] == b"RIFF" and dados[8:12] == b"WEBP":
        return "webp"
    if dados[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    return ""


async def _baixar_bytes(page, img: dict, cache_rede: dict):
    """Baixa a imagem por 4 caminhos, do mais fiel ao menos: cookies do contexto, cache de rede,
    fetch dentro da pagina e, por ultimo, captura do elemento."""
    src = img["src"]
    if not src.startswith("blob:"):
        try:
            resp = await page.context.request.get(src, timeout=60000)
            if resp.ok:
                corpo = await resp.body()
                if _detectar_formato(corpo):
                    return corpo, "context_request"
        except Exception:
            pass

    corpo = (cache_rede or {}).get(img["chave"])
    if corpo and _detectar_formato(corpo):
        return corpo, "network_sniffer"

    try:
        b64 = await page.evaluate(
            """async (src) => {
                const r = await fetch(src, {credentials: 'include'});
                if (!r.ok) return '';
                const buf = new Uint8Array(await r.arrayBuffer());
                let bin = '';
                for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
                return btoa(bin);
            }""",
            src,
        )
        if b64:
            corpo = base64.b64decode(b64)
            if _detectar_formato(corpo):
                return corpo, "page_fetch"
    except Exception:
        pass

    try:
        el = page.locator(f'img[src="{src}"]').first
        if await el.count() > 0:
            return await el.screenshot(type="png"), "element_screenshot"
    except Exception:
        pass
    return None, ""


def _salvar_imagem(dados: bytes, caminho: str) -> dict:
    """Grava no formato pedido pela extensao do caminho, convertendo se o ChatGPT entregou outro."""
    origem = _detectar_formato(dados) or "png"
    raiz, ext = os.path.splitext(caminho)
    pedido = ext.lower().lstrip(".").replace("jpeg", "jpg")
    if not pedido:
        pedido = origem
        caminho = f"{raiz}.{origem}"
    os.makedirs(os.path.dirname(caminho) or ".", exist_ok=True)

    largura = altura = 0
    try:
        from PIL import Image

        im = Image.open(io.BytesIO(dados))
        largura, altura = im.size
        if pedido != origem:
            if pedido == "jpg" and im.mode in ("RGBA", "LA", "P"):
                im = im.convert("RGB")
            im.save(caminho, format={"jpg": "JPEG", "png": "PNG", "webp": "WEBP"}.get(pedido, "PNG"))
            return {"file_path": caminho, "width": largura, "height": altura, "format": pedido, "converted_from": origem}
    except ImportError:
        if pedido != origem:
            caminho = f"{raiz}.{origem}"
    except Exception:
        if pedido != origem:
            caminho = f"{raiz}.{origem}"

    with open(caminho, "wb") as f:
        f.write(dados)
    return {"file_path": caminho, "width": largura, "height": altura, "format": origem}


async def gerar_imagem_chatgpt(page, item: dict, config: dict, output_path: str, cache_rede=None, ao_mudar_status=None) -> dict:
    """
    Fluxo completo: abre conversa (nova ou a informada), anexa referencias, digita o prompt, envia,
    espera a imagem ficar pronta e baixa em `output_path`.

    Sempre pela interface (digitar + clicar): chamar o backend por fetch dispara o bloqueio anti-bot.
    """
    def status(nome):
        if ao_mudar_status:
            try:
                ao_mudar_status(nome)
            except Exception:
                pass

    referencias = [resolver_caminho_midia(r, item.get("workspace", "")) for r in (item.get("referencias") or []) if r]
    texto = montar_prompt({**item, "referencias": referencias})
    if not texto.strip():
        raise ValueError("Prompt vazio.")

    editor = await _abrir_conversa(page, item, config)
    antes = await ler_estado(page)
    chaves_antes = {i["chave"] for i in antes["imagens"]}
    respostas_antes = antes["qtd_respostas"]

    ferramenta = False
    if config.get("usar_ferramenta_imagem") or item.get("usar_ferramenta_imagem"):
        ferramenta = await _selecionar_ferramenta_imagem(page)
    if referencias:
        status("uploading")
        await _anexar_referencias(page, referencias)
    await _digitar_prompt(page, editor, texto)
    modo_envio = await _enviar(page, editor, espera_upload_seg=180 if referencias else 20)
    status("generating")

    timeout = float(item.get("timeout") or config.get("timeout_geracao_seg", 420))
    estabilidade = float(config.get("estabilidade_seg", 6))
    tolerancia = float(config.get("tolerancia_sem_imagem_seg", 90))
    lado_min = int(config.get("lado_minimo_px", 256))

    inicio = time.monotonic()
    ultimas_chaves, estavel_desde = None, None
    ultimo_texto, texto_desde = None, time.monotonic()
    estado, prontas = antes, []

    while time.monotonic() - inicio < timeout:
        await asyncio.sleep(2.0)
        try:
            estado = await ler_estado(page)
        except Exception:
            continue
        agora = time.monotonic()
        novas = [i for i in estado["imagens"] if i["chave"] not in chaves_antes]
        prontas = [i for i in novas if i["complete"] and min(i["w"], i["h"]) >= lado_min]

        if prontas and not estado["stop_visivel"]:
            chaves = sorted(i["chave"] for i in prontas)
            if chaves != ultimas_chaves:
                ultimas_chaves, estavel_desde = chaves, agora
            parado = agora - estavel_desde
            # Com o turno marcado como concluido basta a estabilidade curta; sem o marcador,
            # espera mais para nao baixar uma previa parcial.
            if (estado["turno_concluido"] and parado >= estabilidade) or parado >= max(20.0, estabilidade * 3):
                break
            continue
        ultimas_chaves, estavel_desde = None, None

        if not novas and not estado["stop_visivel"] and estado["qtd_respostas"] > respostas_antes:
            t = estado["texto_resposta"]
            if t != ultimo_texto:
                ultimo_texto, texto_desde = t, agora
            limite = 20.0 if estado["turno_concluido"] else tolerancia
            if t and agora - texto_desde >= limite:
                raise RuntimeError(
                    "O ChatGPT respondeu sem gerar imagem (recusa, limite de uso ou pergunta de volta). "
                    f"Resposta: {t[:600]}"
                )
        else:
            texto_desde = agora
    else:
        raise TimeoutError(
            f"Tempo esgotado ({int(timeout)}s) esperando a imagem. "
            f"Ultimo texto do ChatGPT: {(estado.get('texto_turno') or '')[:400]}"
        )

    status("downloading")
    raiz, ext = os.path.splitext(output_path)
    arquivos, fontes = [], []
    for n, img in enumerate(prontas, start=1):
        dados, fonte = await _baixar_bytes(page, img, cache_rede or {})
        if not dados:
            continue
        destino = output_path if n == 1 else f"{raiz}_{n}{ext}"
        arquivos.append(_salvar_imagem(dados, destino))
        fontes.append(fonte)
    if not arquivos:
        raise RuntimeError("A imagem apareceu na conversa, mas o download falhou pelos 4 caminhos de captura.")

    return {
        "file_path": arquivos[0]["file_path"],
        "files": arquivos,
        "width": arquivos[0]["width"],
        "height": arquivos[0]["height"],
        "capture_source": fontes[0],
        "conversation_url": estado.get("url") or page.url,
        "response_text": estado.get("texto_resposta", ""),
        "prompt_enviado": texto,
        "send_mode": modo_envio,
        "image_tool_selected": ferramenta,
        "elapsed_seconds": round(time.monotonic() - inicio, 1),
    }
