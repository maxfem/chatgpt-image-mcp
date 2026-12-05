# ChatGPT Image MCP

![ChatGPT Image MCP: agente de IA, servidor MCP, fila única, Chrome logado, imagem.png](docs/banner.png)

Servidor MCP + skill para gerar e editar imagens no **ChatGPT** direto do chat do agente (Claude Code, Cursor, Antigravity, Codex), usando a conta logada no navegador. **Não usa a API da OpenAI** e não tem custo por imagem: vale o limite do plano da conta.

Mesma arquitetura do [flow-studio-mcp](https://github.com/NicolasCoder/flow-studio-mcp): MCP fino, daemon de fila central única, Chrome isolado fora da tela e Auto-Healing por `selectors.json`.

```
Agente (Claude Code / Cursor / ...)
        │  tools MCP (stdio)
        ▼
chatgpt_mcp_server.py ──HTTP──▶ chatgpt_queue_daemon.py  (127.0.0.1:9364, fila única + SQLite)
                                        │  Playwright sobre CDP
                                        ▼
                                Google Chrome isolado     (127.0.0.1:9363, ~/.chatgpt-image-profile)
                                        │
                                        ▼
                                https://chatgpt.com/  (digita o prompt, clica, espera, baixa a imagem)
```

## Instalação

Requisitos: Python 3.10+, Google Chrome instalado, conta no ChatGPT.

```bash
cd ~/mcp-servers/chatgpt-image-mcp
python3 setup_mcp.py
```

O instalador cria a `.venv`, instala `mcp`, `playwright`, `aiohttp` e `pillow`, registra o servidor `chatgpt-image` (Claude Code, Cursor, Antigravity) e copia a skill para `~/.claude/skills/chatgpt-image/`. Não baixa navegador: usa o Chrome do sistema.

### Primeiro login (uma vez)

1. No agente, chame `chatgpt_login_browser` (ou `.venv/bin/python chatgpt_image.py --login`).
2. Entre na conta do ChatGPT na janela que abriu.
3. Chame `chatgpt_hide_browser` (ou `--hide`). A partir daí o Chrome fica fora da tela.

## Tools

| Tool | Para quê |
|---|---|
| `chatgpt_generate_image` | 1 imagem: `prompt`, `output_path`, `proporcao`, `referencias`, `conversation_url`, `fundo_transparente`, `prompt_bruto`, `wait` |
| `chatgpt_generate_batch` | várias imagens na fila (`items=[...]`) |
| `chatgpt_queue_status` | fila inteira, um job, esperar ou cancelar |
| `chatgpt_login_browser` / `chatgpt_show_browser` / `chatgpt_hide_browser` | visibilidade do Chrome isolado |
| `chatgpt_diagnose` / `chatgpt_update_selectors` / `chatgpt_reload_daemon` | Auto-Healing |

Exemplo de chamada:

```json
{
  "prompt": "Pote de suplemento rosa sobre bancada de mármore, luz de janela, foto de produto",
  "output_path": "output/criativos/pote_bancada.png",
  "proporcao": "2:3",
  "referencias": ["/caminho/produto.png"]
}
```

Retorno:

```json
{
  "ok": true,
  "status": "completed",
  "file_path": "/.../output/criativos/pote_bancada.png",
  "width": 1024,
  "height": 1536,
  "conversation_url": "https://chatgpt.com/c/...",
  "capture_source": "context_request"
}
```

Para ajustar a mesma imagem, repita com `conversation_url` do retorno e o pedido de alteração no `prompt`.

## CLI

```bash
.venv/bin/python chatgpt_image.py "gato de massinha, fundo rosa" -o saida/gato.png -p 1:1
.venv/bin/python chatgpt_image.py "troque o fundo por azul" -r produto.png -o saida/azul.png
.venv/bin/python chatgpt_image.py --status
.venv/bin/python chatgpt_image.py --login | --show | --hide | --diagnose
```

## Arquivos

| Arquivo | Papel |
|---|---|
| `chatgpt_mcp_server.py` | servidor MCP (`FastMCP("chatgpt-image")`); sobe o daemon se ele não estiver no ar |
| `chatgpt_queue_daemon.py` | fila única (`asyncio.PriorityQueue` + SQLite), dono do Chrome, API HTTP local |
| `chatgptapi.py` | motor Playwright: Chrome, login, prompt, espera, download, diagnóstico |
| `chatgpt_image.py` | CLI sobre a mesma fila |
| `selectors.json` | seletores, padrões de URL de imagem e textos de apoio (recarregado a cada uso) |
| `config.json` | ritmo, timeouts e padrões |
| `setup_mcp.py` | instalador |
| `SKILL.md` / `.agents/skills/chatgpt-image/SKILL.md` | skill com uso e protocolo de Auto-Healing |
| `CLAUDE.md` / `AGENTS.md` | instruções para agentes que abrirem este repositório |
| `diagnostics/` | último relatório e screenshot (fora do git) |
| `imagens_geradas/` | saída padrão quando não há `output_path` (fora do git) |

Fora do repositório: `~/.chatgpt-image-profile/` guarda o perfil do Chrome (sessão), `chatgpt_queue.db` (histórico) e `chatgpt_daemon.log`.

## Configuração (`config.json`)

| Chave | Padrão | Efeito |
|---|---|---|
| `espera_minima` / `espera_maxima` | 4 / 10 | pausa aleatória (s) entre jobs |
| `modo_invisivel` | `true` | Chrome fora da tela |
| `proporcao_padrao` | `""` | proporção quando o job não informa |
| `modelo_url` | `""` | valor de `?model=` na URL da conversa nova |
| `usar_ferramenta_imagem` | `false` | tenta ligar "Criar imagem" no menu do compositor antes de enviar |
| `chat_temporario` | `false` | abre a conversa como chat temporário |
| `timeout_geracao_seg` | 420 | tempo máximo esperando a imagem |
| `estabilidade_seg` | 8 | tempo com a imagem parada antes de baixar (evita prévia parcial) |
| `tolerancia_sem_imagem_seg` | 90 | resposta só em texto por esse tempo = falha com o texto |
| `lado_minimo_px` | 256 | ignora miniaturas |

Variáveis de ambiente: `CHATGPT_CHROME_PORT`, `CHATGPT_DAEMON_PORT`, `CHATGPT_PROFILE_DIR`, `CHATGPT_CHROME_EXE`.

## API HTTP do daemon (`127.0.0.1:9364`)

`GET /health`, `POST /enqueue`, `GET /queue`, `GET /jobs/{id}[?wait=1]`, `POST /jobs/{id}/cancel`, `POST /browser/login|show|hide`, `POST /diagnose`, `POST /selectors`, `POST /reload`.

## Limites e cuidados

- Depende do plano da conta: o ChatGPT limita imagens por janela de tempo. Ao estourar, o job falha com o texto do aviso.
- Tamanhos nativos: 1024x1024, 1024x1536, 1536x1024. Outras proporções são aproximadas.
- Automação de interface pode quebrar quando o ChatGPT muda a página: é para isso que existe o Auto-Healing (ver `SKILL.md`).
- Uso automatizado da interface pode contrariar os termos de uso do ChatGPT. Mantenha um job por vez e o ritmo padrão; use com a sua própria conta.
- O daemon nunca lê nem grava cookie, token ou senha: a sessão fica só no perfil do Chrome.
