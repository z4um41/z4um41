"""Start a being's inside:  python -m inside.run beings/<being>/inside.json

Secrets come from systemd credentials: `matrix-token` and `inside-key`. State (the Matrix sync position, the
open session) is kept in STATE_DIRECTORY.
"""
import asyncio
import json
import logging
import os
import sys
from pathlib import Path

from client.client import BeingClient, MemoryClient, ModelClient
from inside.matrix import Matrix
from inside.runtime import Inside
from inside.github import GitHubClient


def model_client(cfg, creds):
    if 'zaum_api' in cfg:
        if 'model_api' in cfg:
            raise ValueError('choose zaum_api or legacy model_api explicitly, never both')
        from client.zaum_model import ZaumModelClient
        import runtime_config
        return ZaumModelClient(cfg['zaum_api'], matrix_token=(creds / 'matrix-token').read_text().strip(),
                               timeout_s=float(runtime_config.installation()['model_api']['client_timeout_s']))
    # Other insides remain on their existing explicit configuration during migration.
    return ModelClient(cfg['model_api'], private_key_pem=(creds / 'inside-key').read_bytes())


def memory_client(cfg, creds):
    if 'zaum_api' in cfg:
        if 'memory_api' in cfg:
            raise ValueError('Zaum context and memory run without a legacy memory endpoint')
        from client.zaum_memory import ZaumMemoryClient
        import runtime_config
        return ZaumMemoryClient(cfg['zaum_api'], matrix_token=(creds / 'matrix-token').read_text().strip(),
                                timeout_s=float(runtime_config.installation()['model_api']['client_timeout_s']))
    return MemoryClient(cfg['memory_api'], private_key_pem=(creds / 'inside-key').read_bytes())


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    cfg = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    creds = Path(os.environ["CREDENTIALS_DIRECTORY"])
    key = (creds / "inside-key").read_bytes()
    matrix = Matrix(cfg["homeserver"], (creds / "matrix-token").read_text().strip(), cfg["matrix_id"])
    being = BeingClient(cfg["being_api"], private_key_pem=key)
    model = model_client(cfg, creds)
    state = Path(os.environ["STATE_DIRECTORY"]) / "state.json"
    memory = memory_client(cfg, creds)
    github = None
    if "github" in cfg:
        if type(cfg["github"]["poll_s"]) is not int or cfg["github"]["poll_s"] < 30:
            raise ValueError("github.poll_s must be an integer of at least 30 seconds")
        github = GitHubClient(cfg["github"]["api_url"], private_key_pem=key)
    async def start():
        await matrix.verify_identity()
        if "dialogue" in cfg and cfg["dialogue"]["transport"] == "matrix":
            cfg["dialogue"] = await asyncio.to_thread(memory.dialogue)
        await Inside(cfg, matrix, being, model, state, memory, github).run()
    asyncio.run(start())


if __name__ == "__main__":
    main()
