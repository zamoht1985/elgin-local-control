"""Run locally with python -m elgin_control.setup_ewelink [--channels]."""

import argparse
import json
import subprocess
import webbrowser
from getpass import getpass

from .config import ALWAYSDATA_ORIGIN, Settings
from .ewelink import CALLBACK


def post(path, payload=None):
    token = Settings.from_env().api_token
    if not token or not token.isascii() or not token.isprintable():
        raise SystemExit("Configure ELGIN_API_TOKEN no .env local.")
    # Keep both the authorization header and OAuth credentials out of process arguments.
    config = f'header = {json.dumps("Authorization: Bearer " + token)}\n'
    config += f'data-raw = {json.dumps(json.dumps(payload))}\n'
    result = subprocess.run(
        ["curl", "-q", "--silent", "--show-error", "--fail", "--max-time", "45",
         "--header", "Content-Type: application/json", "--config", "-",
         ALWAYSDATA_ORIGIN + "/api/ewelink/" + path],
        input=config, capture_output=True, text=True, encoding="utf-8",
    )
    if result.returncode:
        raise SystemExit("Falha no AlwaysData. Confira o acesso e a autorização eWeLink.")
    return json.loads(result.stdout)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--channels", action="store_true", help="Editar apenas a seleção de luzes")
    args = parser.parse_args()
    if not args.channels:
        print("URL de retorno para cadastrar no eWeLink:", ALWAYSDATA_ORIGIN + CALLBACK)
        credentials = {"app_id": input("App ID: ").strip(), "secret": getpass("App Secret: ").strip()}
        url = post("oauth/start", credentials)["url"]
        if not url.startswith("https://c2ccdn.coolkit.cc/oauth/index.html?") or not webbrowser.open(url):
            raise SystemExit("Não foi possível abrir a página oficial de autorização.")
        input("Autorize no navegador. Quando aparecer 'eWeLink conectado', pressione Enter. ")
    inventory = post("channels")
    channels = inventory["channels"]
    if not channels:
        raise SystemExit("Nenhum interruptor compatível encontrado na casa atual do eWeLink.")
    for index, channel in enumerate(channels, 1):
        active = "*" if channel["endpoint_id"] in inventory["selected"] else " "
        print(index, active, "".join(c for c in channel["name"] if c.isprintable()))
    raw = input("Selecione somente luzes por número, separados por espaço. Enter cancela. ").strip()
    if not raw:
        return
    choices = raw.split()
    if any(not n.isdecimal() or not 1 <= int(n) <= len(channels) for n in choices):
        raise SystemExit("Seleção inválida. Tente novamente com --channels.")
    selected = [channels[int(n) - 1]["endpoint_id"] for n in choices]
    result = post("channels", selected)
    print(len(result["selected"]), "luzes configuradas.")


if __name__ == "__main__":
    main()
