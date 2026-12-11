"""JSON-RPC client for the Evrmore Core node."""
import aiohttp


class RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class Rpc:
    def __init__(self, host: str, port: int, user: str, password: str):
        self.url = f"http://{host}:{port}/"
        self.auth = aiohttp.BasicAuth(user, password)
        self.session: aiohttp.ClientSession | None = None

    async def call(self, method: str, *params, timeout: float = 30):
        if self.session is None:
            self.session = aiohttp.ClientSession(auth=self.auth)
        body = {"jsonrpc": "1.0", "id": 1, "method": method, "params": list(params)}
        try:
            async with self.session.post(self.url, json=body, timeout=aiohttp.ClientTimeout(total=timeout)) as res:
                if res.status == 401:
                    raise RpcError("auth", "The node refused the RPC credentials.")
                try:
                    reply = await res.json(content_type=None)
                except ValueError:
                    raise RpcError("http", f"RPC answered with HTTP {res.status}.")
        except (aiohttp.ClientError, TimeoutError) as e:
            raise RpcError("unreachable", f"The node is not answering ({e.__class__.__name__}).")
        if reply.get("error"):
            raise RpcError(reply["error"].get("code"), reply["error"].get("message"))
        return reply.get("result")

    async def close(self):
        if self.session:
            await self.session.close()
