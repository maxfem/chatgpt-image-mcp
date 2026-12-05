#!/usr/bin/env python3
"""
Instalador do ChatGPT Image MCP + Skill + Auto-Healing (Windows, macOS, Linux).

  python3 setup_mcp.py

Cria a .venv, instala as dependencias e registra o servidor MCP `chatgpt-image` e a skill
`chatgpt-image` no Claude Code, Cursor e Antigravity, com os caminhos reais desta maquina.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
NOME = "chatgpt-image"
MCP_SERVER_SCRIPT = str(BASE_DIR / "chatgpt_mcp_server.py")
SKILL_SRC = BASE_DIR / ".agents" / "skills" / NOME / "SKILL.md"
VENV_DIR = BASE_DIR / ".venv"
VENV_PY = VENV_DIR / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def ensure_venv_and_dependencies() -> str:
    print("[1/4] Ambiente Python (.venv) e dependencias (mcp, playwright, aiohttp, pillow)...")
    if not VENV_PY.exists():
        subprocess.check_call([sys.executable, "-m", "venv", str(VENV_DIR)])
    subprocess.check_call([str(VENV_PY), "-m", "pip", "install", "-q", "-r", str(BASE_DIR / "requirements.txt")])
    print(f"      [OK] {VENV_PY}")
    return str(VENV_PY)


def merge_mcp_json(file_path: Path, python_exe: str, criar=True):
    """Adiciona ou atualiza a entrada do servidor sem apagar os outros MCPs do arquivo."""
    if not file_path.exists() and not criar:
        return
    file_path.parent.mkdir(parents=True, exist_ok=True)
    data = {}
    if file_path.exists():
        try:
            content = file_path.read_text(encoding="utf-8").strip()
            data = json.loads(content) if content else {}
        except Exception:
            print(f"      [!] {file_path} nao e um JSON valido; deixei como esta.")
            return
    if not isinstance(data, dict):
        return
    data.setdefault("mcpServers", {})[NOME] = {"command": python_exe, "args": [MCP_SERVER_SCRIPT]}
    file_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"      [OK] MCP registrado em: {file_path}")


def registrar_claude_code(python_exe: str):
    """Usa o proprio `claude mcp` quando existe: editar ~/.claude.json com o Claude aberto pode ser sobrescrito."""
    claude = shutil.which("claude")
    if claude:
        subprocess.run([claude, "mcp", "remove", "--scope", "user", NOME], capture_output=True)
        r = subprocess.run(
            [claude, "mcp", "add", "--scope", "user", NOME, "--", python_exe, MCP_SERVER_SCRIPT],
            capture_output=True,
            text=True,
        )
        if r.returncode == 0:
            print("      [OK] MCP registrado no Claude Code (escopo do usuario).")
            return
        print(f"      [!] `claude mcp add` falhou ({r.stderr.strip()[:120]}); gravando ~/.claude.json direto.")
    merge_mcp_json(Path.home() / ".claude.json", python_exe, criar=False)


def configure_all_agents(python_exe: str):
    print(f"[2/4] Registrando o servidor MCP '{NOME}' nos agentes de IA...")
    home = Path.home()
    registrar_claude_code(python_exe)
    merge_mcp_json(home / ".cursor" / "mcp.json", python_exe, criar=(home / ".cursor").exists())
    merge_mcp_json(home / ".gemini" / "config" / "mcp_config.json", python_exe, criar=(home / ".gemini").exists())
    merge_mcp_json(home / ".gemini" / "antigravity" / "mcp_config.json", python_exe, criar=(home / ".gemini" / "antigravity").exists())

    print(f"[3/4] Instalando a skill '{NOME}' (com protocolo de Auto-Healing)...")
    destinos = [home / ".claude" / "skills" / NOME]
    if (home / ".gemini").exists():
        destinos += [home / ".gemini" / "config" / "skills" / NOME, home / ".gemini" / "antigravity" / "skills" / NOME]
    for dest_dir in destinos:
        dest_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SKILL_SRC, dest_dir / "SKILL.md")
        print(f"      [OK] Skill instalada em: {dest_dir / 'SKILL.md'}")


def check_chrome_and_login():
    print("[4/4] Google Chrome e login inicial...")
    sys.path.insert(0, str(BASE_DIR))
    import chatgptapi

    try:
        print(f"      [OK] Google Chrome: {chatgptapi.detectar_executavel_chrome()}")
    except Exception as e:
        print(f"      [!] {e}")
        return
    print(f"      [OK] Perfil isolado: {chatgptapi.CHROME_PROFILE_DIR} (CDP {chatgptapi.CHROME_PORT})")
    if chatgptapi.ja_fez_login_inicial():
        print("      [OK] Login ja feito neste perfil. O navegador roda fora da tela.")
    else:
        print("      [i] Primeiro uso: chame a tool `chatgpt_login_browser` (ou `python chatgpt_image.py --login`)")
        print("          e entre na conta do ChatGPT uma unica vez na janela que abrir.")


if __name__ == "__main__":
    print("=" * 62)
    print("  INSTALADOR - CHATGPT IMAGE MCP + SKILL + AUTO-HEALING")
    print("=" * 62)
    py = ensure_venv_and_dependencies()
    configure_all_agents(py)
    check_chrome_and_login()
    print("\n[SUCESSO] Pronto. Reinicie o agente (ou /mcp no Claude Code) para carregar as tools.")
