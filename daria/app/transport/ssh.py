"""SSH-транспорт DARIA: только «выполни команды, забери вывод», без интерактива.

ScrapliSshTransport — нативный asyncio через scrapli + asyncssh (платформы ядра/community).
GenericSshTransport — asyncssh shell + prompt из профиля для вендоров без платформы.
Импорт scrapli/asyncssh ленивый: тесты профилей/нормализации работают без них.
"""
import asyncio
import logging
import re
from typing import List, Optional, Protocol

logger = logging.getLogger(__name__)


class SshTransport(Protocol):
    async def exec_commands(self, commands: List[str]) -> List[str]:
        ...


class ScrapliSshTransport:
    def __init__(self, host: str, platform: str, username: str, password: str,
                 port: int = 22, timeout_transport: float = 15.0, timeout_ops: float = 60.0):
        self.host = host
        self.platform = platform
        self.username = username
        self.password = password
        self.port = port
        self.timeout_transport = timeout_transport
        self.timeout_ops = timeout_ops

    async def exec_commands(self, commands: List[str]) -> List[str]:
        from scrapli import AsyncScrapli

        conn = AsyncScrapli(
            host=self.host, port=self.port, platform=self.platform, transport="asyncssh",
            auth_username=self.username, auth_password=self.password, auth_strict_key=False,
            timeout_transport=self.timeout_transport, timeout_ops=self.timeout_ops,
        )
        await conn.open()
        try:
            outputs = []
            for cmd in commands:
                response = await conn.send_command(cmd)
                outputs.append(response.result)
            return outputs
        finally:
            await conn.close()


class GenericSshTransport:
    """Для вендоров без scrapli-платформы: shell-сессия, читаем до промпта."""

    def __init__(self, host: str, username: str, password: str, port: int = 22,
                 prompt: str = r"[>#]\s*$", paging: Optional[str] = None,
                 timeout: float = 60.0):
        self.host = host
        self.username = username
        self.password = password
        self.port = port
        self.prompt = re.compile(prompt)
        self.paging = paging
        self.timeout = timeout

    async def _read_until_prompt(self, proc) -> str:
        buffer = ""
        while True:
            chunk = await asyncio.wait_for(proc.stdout.read(4096), self.timeout)
            if not chunk:
                break
            buffer += chunk
            if self.prompt.search(buffer[-200:]):
                break
        return buffer

    @staticmethod
    def _strip_echo(output: str, command: str) -> str:
        lines = output.splitlines()
        if lines and command in lines[0]:
            lines = lines[1:]
        if lines and re.search(r"[>#]\s*$", lines[-1]):
            lines = lines[:-1]
        return "\n".join(lines).strip()

    async def exec_commands(self, commands: List[str]) -> List[str]:
        import asyncssh

        async with asyncssh.connect(
            self.host, port=self.port, username=self.username, password=self.password,
            known_hosts=None,
        ) as conn:
            async with conn.create_process(term_type="vt100", encoding="utf-8") as proc:
                await self._read_until_prompt(proc)
                if self.paging:
                    proc.stdin.write(self.paging + "\n")
                    await self._read_until_prompt(proc)
                outputs = []
                for cmd in commands:
                    proc.stdin.write(cmd + "\n")
                    output = await self._read_until_prompt(proc)
                    outputs.append(self._strip_echo(output, cmd))
                return outputs