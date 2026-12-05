# AGENTS.md — ChatGPT Image MCP (Codex / Cursor / Windsurf / Antigravity / Claude Code)

Gera imagens no ChatGPT pela interface web com a conta logada (sem API da OpenAI).

## Setup

1. `python3 setup_mcp.py`
2. Tool MCP `chatgpt_login_browser` → o usuário faz login → `chatgpt_hide_browser`.

## Tools do MCP `chatgpt-image`

- `chatgpt_generate_image(prompt, output_path, proporcao, referencias, conversation_url, fundo_transparente, prompt_bruto, wait)` → `file_path`, `width`, `height`, `conversation_url`, `error`, `diagnostics`.
- `chatgpt_generate_batch(items)`; `chatgpt_queue_status(job_id, wait, cancel)`.
- `chatgpt_show_browser` / `chatgpt_hide_browser` / `chatgpt_login_browser`.
- `chatgpt_diagnose` / `chatgpt_update_selectors` / `chatgpt_reload_daemon`.

## Auto-Healing

1. `chatgpt_diagnose()`; leia `diagnostics/last_diagnostic_report.json` e `diagnostics/last_diagnostic_screenshot.png`.
2. Compare `current_selectors` com `dom_snapshot` (botões, editores, inputs de arquivo, últimos turnos, imagens).
3. Corrija com `chatgpt_update_selectors` (ou edite `chatgptapi.py` + `chatgpt_reload_daemon`) e rode o job de novo.
4. Nunca chame o backend do ChatGPT por `fetch()`, nunca use headless, nunca exponha cookie ou token. Detalhes em `SKILL.md`.
