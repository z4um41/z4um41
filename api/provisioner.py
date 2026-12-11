"""The fixed host birth interface. No credentials, command or image crosses it."""
import asyncio
import json
from pydantic import BaseModel, ConfigDict, Field
from .problems import Failure


class Settings(BaseModel):
    model_config = ConfigDict(extra='forbid')
    socket: str = Field(pattern=r'^/')
    timeout_s: float = Field(gt=0, allow_inf_nan=False)


class Provisioner:
    def __init__(self, settings):
        self.settings = settings

    async def call(self, action, being, operation):
        writer = None
        try:
            async with asyncio.timeout(self.settings.timeout_s):
                reader, writer = await asyncio.open_unix_connection(self.settings.socket, limit=4096)
                writer.write((json.dumps({'action': action, 'being': being, 'operation': operation})+'\n').encode())
                await writer.drain()
                result = json.loads(await reader.readline())
                if set(result) != {'ok', 'result'} or result['ok'] is not True:
                    raise Failure(503, 'birth-provisioner', 'Provisioner refused; inspect its journal and retry the same birth')
                return result['result']
        except (OSError, TimeoutError, ValueError):
            raise Failure(503, 'birth-provisioner', 'Provisioner unavailable or outcome unknown; retry the same birth') from None
        finally:
            if writer is not None:
                writer.close()
                await writer.wait_closed()
