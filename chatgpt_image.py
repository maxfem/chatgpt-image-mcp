#!/usr/bin/env python3
"""
CLI do ChatGPT Image MCP: mesma fila central do MCP (porta 9364), pelo terminal.

  python chatgpt_image.py "um pote de vidro em massinha, fundo rosa" -o saida/pote.png -p 4:5
  python chatgpt_image.py "troque o fundo por azul" -r produto.png -o saida/azul.png
  python chatgpt_image.py --status
  python chatgpt_image.py --login | --show | --hide | --diagnose
"""
import argparse
import asyncio
import json
import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import chatgpt_mcp_server as srv


def main():
    ap = argparse.ArgumentParser(description="Gera imagens no ChatGPT pela conta logada (sem API da OpenAI).")
    ap.add_argument("prompt", nargs="?", default="", help="Descricao da imagem")
    ap.add_argument("-o", "--output", default="", help="Arquivo (.png/.jpg/.webp) ou pasta de destino")
    ap.add_argument("-p", "--proporcao", default="", help='"1:1", "2:3", "3:2", "9:16", "16:9", "4:5"...')
    ap.add_argument("-r", "--ref", action="append", default=[], help="Imagem de referencia (pode repetir)")
    ap.add_argument("-c", "--conversa", default="", help="conversation_url de um job anterior (ajuste na mesma conversa)")
    ap.add_argument("--transparente", action="store_true", help="Pede fundo transparente")
    ap.add_argument("--bruto", action="store_true", help="Envia o prompt sem o texto de apoio")
    ap.add_argument("--no-wait", action="store_true", help="So enfileira e devolve o job_id")
    ap.add_argument("--status", nargs="?", const="", default=None, metavar="JOB_ID", help="Fila inteira ou um job")
    ap.add_argument("--login", action="store_true", help="Abre o Chrome isolado na tela para login")
    ap.add_argument("--show", action="store_true", help="Mostra a janela do Chrome")
    ap.add_argument("--hide", action="store_true", help="Esconde a janela fora da tela")
    ap.add_argument("--diagnose", action="store_true", help="Diagnostico da pagina (Auto-Healing)")
    args = ap.parse_args()

    if args.login:
        coro = srv.chatgpt_login_browser()
    elif args.show:
        coro = srv.chatgpt_show_browser()
    elif args.hide:
        coro = srv.chatgpt_hide_browser()
    elif args.diagnose:
        coro = srv.chatgpt_diagnose()
    elif args.status is not None:
        coro = srv.chatgpt_queue_status(job_id=args.status)
    elif args.prompt:
        coro = srv.chatgpt_generate_image(
            prompt=args.prompt,
            output_path=args.output,
            proporcao=args.proporcao,
            referencias=[os.path.abspath(r) for r in args.ref],
            conversation_url=args.conversa,
            fundo_transparente=args.transparente,
            prompt_bruto=args.bruto,
            workspace=os.getcwd(),
            wait=not args.no_wait,
        )
    else:
        ap.print_help()
        return 2

    res = asyncio.run(coro)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
