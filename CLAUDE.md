# CLAUDE.md — ChatGPT Image MCP

Servidor MCP + daemon de fila única que gera imagens no **ChatGPT** (`https://chatgpt.com/`) pela conta logada num Chrome isolado, sem API da OpenAI. Arquitetura espelhada no flow-studio-mcp.

## Instalar

1. `python3 setup_mcp.py` (cria `.venv`, instala dependências, registra o MCP `chatgpt-image` e a skill).
2. Tool `chatgpt_login_browser` (ou `.venv/bin/python chatgpt_image.py --login`), o usuário entra na conta do ChatGPT.
3. Tool `chatgpt_hide_browser`.

## Arquitetura

- `chatgpt_mcp_server.py`: tools `chatgpt_generate_image`, `chatgpt_generate_batch`, `chatgpt_queue_status`, `chatgpt_login_browser`, `chatgpt_show_browser`, `chatgpt_hide_browser`, `chatgpt_diagnose`, `chatgpt_update_selectors`, `chatgpt_reload_daemon`. Só fala HTTP com o daemon e o inicia se preciso.
- `chatgpt_queue_daemon.py`: `http://127.0.0.1:9364`, uma fila global (`asyncio.PriorityQueue` + SQLite em `~/.chatgpt-image-profile/chatgpt_queue.db`), único dono do Chrome.
- `chatgptapi.py`: motor Playwright sobre CDP (`127.0.0.1:9363`, perfil `~/.chatgpt-image-profile`).
- `selectors.json`: seletores, padrões de URL e textos de apoio, relidos a cada uso. `DEFAULT_SELECTORS` em `chatgptapi.py` é a reserva; mantenha os dois iguais.

## Fluxo de um job (`gerar_imagem_chatgpt`)

abrir conversa (nova ou `conversation_url`) → anexar referências (`set_input_files`) → digitar o prompt → clicar em enviar → sondar `ler_estado` a cada 2 s até haver imagem nova, carregada, sem botão de interromper e estável → baixar (cookies do contexto → cache de rede → fetch na página → screenshot do elemento) → gravar no formato da extensão pedida.

## Regras

- Nunca gerar por `fetch()` no backend do ChatGPT; sempre digitar e clicar.
- Nunca `--headless` nem minimizar; janela `normal` em `X=-2400`.
- Nunca registrar, devolver ou copiar cookie, `accessToken` ou senha.
- Um job por vez e pausa entre jobs.
- Mudou `chatgptapi.py` ou `selectors.json`: `chatgpt_reload_daemon`. Mudou `chatgpt_queue_daemon.py`: `pkill -f chatgpt_queue_daemon.py` (o Chrome segue logado).
- Protocolo de Auto-Healing completo: `SKILL.md`, seção 3.

## Testar

```bash
.venv/bin/python chatgpt_image.py --status
.venv/bin/python chatgpt_image.py "um limão de massinha, fundo rosa" -o /tmp/teste.png -p 1:1
```
