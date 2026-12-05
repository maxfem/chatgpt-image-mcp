---
name: chatgpt-image
description: Gera e edita imagens no ChatGPT (gerador de imagens da conta logada, sem API da OpenAI e sem custo por imagem) direto do chat, pelo MCP `chatgpt-image`. Fila Central Única (porta 9364) compartilhada entre projetos, Chrome isolado fora da tela (porta 9363, perfil ~/.chatgpt-image-profile), imagens de referência anexadas, ajuste na mesma conversa, proporção, fundo transparente, comandos de visibilidade (/showbrowser, /hidebrowser, /loginbrowser) e protocolo de Auto-Healing. Use quando pedirem imagem "no ChatGPT", "pelo GPT", "GPT Image", "/chatgpt-image", ou quando quiserem gerar imagem sem gastar crédito de API.
---

# ChatGPT Image (MCP + Fila Central Única + Auto-Healing)

Gera imagens no **ChatGPT** (`https://chatgpt.com/`) usando a conta que está logada num Google Chrome isolado. Não usa a API da OpenAI: o servidor digita o prompt na interface, clica em enviar, espera a imagem e baixa o arquivo.

Código: `~/mcp-servers/chatgpt-image-mcp` (motor `chatgptapi.py`, fila `chatgpt_queue_daemon.py`, MCP `chatgpt_mcp_server.py`).

---

## 1. Instalação e primeiro login

1. Na pasta do repositório: `python3 setup_mcp.py` (cria a `.venv`, instala dependências, registra o MCP e esta skill).
2. Chame `chatgpt_login_browser`. O Chrome isolado abre na tela; peça para o usuário entrar na conta do ChatGPT (uma vez só, o perfil guarda a sessão).
3. Quando ele confirmar, chame `chatgpt_hide_browser` (janela vai para `X=-2400, Y=0`) e confira `logged_in: true` e `account_email` na resposta.

Imagem só é gerada com conta logada. Sem login, o job falha com a mensagem de login e a janela aparece na tela sozinha.

---

## 2. Ferramentas do MCP (`chatgpt-image`)

- **`chatgpt_generate_image`**: gera 1 imagem e salva em `output_path`.
  - `prompt` (str): descrição da imagem. O servidor já acrescenta "gere direto, sem perguntas".
  - `output_path` (str): arquivo `.png`, `.jpg` ou `.webp`, ou uma pasta. Caminho relativo vale dentro de `workspace`. Vazio = `imagens_geradas/` do repositório.
  - `proporcao` (str): `"1:1"`, `"2:3"`, `"3:2"`, `"9:16"`, `"16:9"`, `"4:5"`, `"3:4"`, `"4:3"`. O ChatGPT entrega 1024x1024, 1024x1536 ou 1536x1024; as demais ele aproxima. Confira `width`/`height` no retorno e recorte se precisar da proporção exata.
  - `referencias` (list[str] | str): caminhos locais de imagens anexadas (produto, rosto, estilo, imagem a editar).
  - `conversation_url` (str): `conversation_url` devolvido por um job anterior. Com ele o pedido vai para a MESMA conversa, e o ChatGPT edita a imagem que já fez ("deixe o fundo mais claro"). Vazio = conversa nova.
  - `fundo_transparente` (bool): pede PNG com alfa.
  - `prompt_bruto` (bool): manda o prompt sem o texto de apoio.
  - `wait` (bool): `False` devolve o `job_id` na hora.
  - Retorno: `ok`, `status`, `file_path`, `files` (se vier mais de uma), `width`, `height`, `conversation_url`, `response_text`, `error`, `diagnostics`.
- **`chatgpt_generate_batch`**: `items=[{...}, {...}]` com os mesmos campos. Roda um por vez, com pausa aleatória entre os jobs.
- **`chatgpt_queue_status`**: fila inteira, ou um `job_id` (`wait=True` espera; `cancel=True` cancela job ainda na fila).
- **`chatgpt_login_browser` / `chatgpt_show_browser` / `chatgpt_hide_browser`**: abre para login, mostra (`X=120, Y=90`) ou esconde (`X=-2400, Y=0`) o Chrome isolado.
- **`chatgpt_diagnose` / `chatgpt_update_selectors` / `chatgpt_reload_daemon`**: Auto-Healing.

Sem o MCP carregado na sessão, use o CLI: `~/mcp-servers/chatgpt-image-mcp/.venv/bin/python ~/mcp-servers/chatgpt-image-mcp/chatgpt_image.py "prompt" -o saida.png -p 4:5 -r ref.png`.

### Como usar bem

- Uma geração leva de 30 s a 3 min. Para várias imagens, use `chatgpt_generate_batch` com `wait=False` e acompanhe pela fila.
- **Sempre abra a imagem gerada (Read) antes de entregar**: confira texto escrito, mãos, produto e proporção.
- Texto dentro da imagem: escreva o texto exato entre aspas no prompt e diga o idioma.
- Para manter um produto fiel, anexe a foto real em `referencias` e peça "mantenha o rótulo e a embalagem exatamente como na referência".
- Ajuste fino = mesmo `conversation_url`. Ideia nova = conversa nova.
- O plano da conta tem limite de imagens por janela de tempo. Quando estoura, o job falha com o texto do ChatGPT em `error` dizendo quando libera: avise o usuário, não fique repetindo.
- Recusa de conteúdo também volta em `error` com o texto da recusa. Reescreva o prompt; não insista com o mesmo.

---

## 3. Protocolo de Auto-Healing

O ChatGPT muda a interface com frequência. Se um job falhar por causa da página (seletor não encontrado, timeout com a imagem visível, download falhou), conserte você mesmo:

### Passo 1: ver a página
1. O job que falha já devolve `diagnostics` com `report_path` e `screenshot_path`.
2. Chame `chatgpt_diagnose()` e leia `diagnostics/last_diagnostic_report.json` e `diagnostics/last_diagnostic_screenshot.png`.

### Passo 2: achar o que mudou
Tudo que depende da interface está em `selectors.json`:

| Chave | O que é | Onde olhar no diagnóstico |
|---|---|---|
| `selectors.prompt_editor` | campo do prompt | `dom_snapshot.editors` |
| `selectors.send_btn` / `stop_btn` | enviar / interromper | `dom_snapshot.buttons` (`ariaLabel`, `testid`) |
| `selectors.file_input` | upload das referências | `dom_snapshot.file_inputs` |
| `selectors.assistant_message` / `user_message` / `turn_container` | turnos da conversa | `dom_snapshot.last_turns` |
| `selectors.turn_done_self` / `turn_done_marker` | sinal de resposta concluída | `dom_snapshot.last_turns`, `data_testids` |
| `selectors.generated_img` / `image_url_patterns` | como reconhecer a imagem gerada (seletor e trechos de URL) | `dom_snapshot.images`, `recent_image_requests` |
| `prompt_templates` / `aspect_hints` | texto de apoio do prompt | `state.texto_resposta` (se o ChatGPT pergunta em vez de gerar) |

O ChatGPT tem hoje (dez/2026) três interfaces, e `selectors.json` cobre as três:
- **Logada (validada em 05/12/2026):** `div.ProseMirror`, `button[type=submit][aria-label="Enviar"]`, turno `[data-turn-key]` com `[data-user-message-bubble]` e `[data-response-body]` no mesmo turno, fim da resposta em `h4[data-conversation-role="assistant"][data-final-response]`, imagem em `[data-testid="generated-image-gallery"] img` com `src` **blob:** (baixada por fetch dentro da página, `capture_source: "page_fetch"`).
- **Deslogada ("octane"):** `textarea#mobile-composer-prompt`, `li[data-message-role]`, `li[data-message-complete]`.
- **Antiga:** `#prompt-textarea`, `data-testid="send-button"`, `data-message-author-role`.

### Passo 3: corrigir sem derrubar a fila
- Seletor, padrão de URL ou texto de apoio: `chatgpt_update_selectors({"selectors": {"send_btn": "novo seletor"}})`. Vale na hora.
- Lógica em `chatgptapi.py`: edite e chame `chatgpt_reload_daemon()`.
- Mudança em `chatgpt_queue_daemon.py`: precisa reiniciar o daemon (`pkill -f chatgpt_queue_daemon.py`; a próxima tool sobe de novo). O Chrome continua aberto e logado.
- Rode o job de novo para confirmar.

### Regras que não podem ser quebradas
- **Nunca** gerar chamando o backend do ChatGPT por `fetch()` (`/backend-api/conversation`). O anti-bot bloqueia e pode derrubar a conta. Sempre digitar no campo e clicar no botão.
- **Nunca** `--headless` nem janela minimizada. Sempre `windowState: "normal"`, fora da tela em `X=-2400`.
- **Nunca** copiar, registrar ou devolver cookie, token de sessão (`accessToken`) ou senha do perfil.
- Um job por vez (`processos_simultaneos: 1`) e pausa entre jobs (`espera_minima`/`espera_maxima` em `config.json`). Não reduza: ritmo de robô chama bloqueio.
- Tela de verificação da Cloudflare: `chatgpt_show_browser`, o usuário resolve na janela, depois `chatgpt_hide_browser`.

---

## 4. Portas e convivência

| Serviço | Chrome (CDP) | Fila |
|---|---|---|
| flow-studio | 9333 | 9334 |
| aistudio-voice | 9353 | 9354 |
| **chatgpt-image** | **9363** | **9364** |

Cada um tem perfil próprio; rodam em paralelo sem conflito. Log do daemon: `~/.chatgpt-image-profile/chatgpt_daemon.log`. Histórico de jobs: `~/.chatgpt-image-profile/chatgpt_queue.db`.
