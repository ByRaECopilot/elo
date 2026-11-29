"""Una cadena falsa para el adaptador de Twin: responde `eth_call` con valores fijos, sin red. También un keccak256 mínimo
para fijar que los selectores del código son los de las firmas reales."""

from __future__ import annotations

import json
from collections.abc import Callable

from apoyo.twin import abi
from apoyo.twin.registry import TWIN_MARKETS, USDT0

_RC = [0x1, 0x8082, 0x800000000000808A, 0x8000000080008000, 0x808B, 0x80000001, 0x8000000080008081, 0x8000000000008009,
       0x8A, 0x88, 0x80008009, 0x8000000A, 0x8000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
       0x8000000000008002, 0x8000000000000080, 0x800A, 0x800000008000000A, 0x8000000080008081, 0x8000000000008080,
       0x80000001, 0x8000000080008008]
_ROT = [[0, 36, 3, 41, 18], [1, 44, 10, 45, 2], [62, 6, 43, 15, 61], [28, 55, 25, 21, 56], [27, 20, 39, 8, 14]]
_M = (1 << 64) - 1


def _rol(x: int, n: int) -> int:
    n %= 64
    return ((x << n) | (x >> (64 - n))) & _M if n else x


def selector(signature: str) -> str:
    """Los 4 bytes de keccak256(firma), como «0x…»."""
    p = bytearray(signature.encode())
    p.append(1)
    while len(p) % 136:
        p.append(0)
    p[-1] |= 0x80
    a = [[0] * 5 for _ in range(5)]
    for off in range(0, len(p), 136):
        for i in range(17):
            a[i % 5][i // 5] ^= int.from_bytes(p[off + 8 * i:off + 8 * i + 8], "little")
        for rc in _RC:
            c = [a[x][0] ^ a[x][1] ^ a[x][2] ^ a[x][3] ^ a[x][4] for x in range(5)]
            d = [c[(x - 1) % 5] ^ _rol(c[(x + 1) % 5], 1) for x in range(5)]
            a = [[a[x][y] ^ d[x] for y in range(5)] for x in range(5)]
            b = [[0] * 5 for _ in range(5)]
            for x in range(5):
                for y in range(5):
                    b[y][(2 * x + 3 * y) % 5] = _rol(a[x][y], _ROT[x][y])
            a = [[b[x][y] ^ ((~b[(x + 1) % 5][y]) & b[(x + 2) % 5][y]) for y in range(5)] for x in range(5)]
            a[0][0] ^= rc
    return "0x" + b"".join(a[i % 5][i // 5].to_bytes(8, "little") for i in range(4))[:4].hex()


def w(n: int) -> str:
    return abi.word(n)


def aw(address: str) -> str:
    return abi.addr_word(address)


E18 = 10 ** 18
PERT = TWIN_MARKETS["PERt"]
ADAPTER = "0x" + "ad" * 20
MORPHO = "0x" + "b1" * 20
IRM = "0x" + "c3" * 20
MARKET_ID = "0x" + "11" * 32


class FakeChain:
    """Estado de un pool PERt/USDT0 y de un vault V2 con un adaptador y un mercado. `post` es el transporte que se inyecta."""

    def __init__(self, *, token_first: bool = True, dy: int = 350 * E18, lent: int = 500 * E18, total: int = 1000 * E18,
                 supply_assets: int = 1000 * E18, borrow_assets: int = 900 * E18, rate_wad: int = 1_500_000_000,
                 performance_fee: int = 0, max_rate_wad: int = 10 ** 11) -> None:
        self.dy, self.calls, self.methods, self.blocks = dy, [], [], []
        self.down = False
        self.dead_pool = False
        self.chain_id = 42161                       # Arbitrum One
        self.batches = 0
        self.vault_shape_ok = True
        coins = (PERT.token_address, USDT0) if token_first else (USDT0, PERT.token_address)
        r: dict[tuple[str, str], str] = {}
        pool = PERT.pool
        r[(pool, abi.COINS + w(0))] = "0x" + aw(coins[0])
        r[(pool, abi.COINS + w(1))] = "0x" + aw(coins[1])
        for c in coins:
            r[(c, abi.DECIMALS)] = "0x" + w(18 if c == PERT.token_address else 6)
        self.coins, self.token_index = coins, coins.index(PERT.token_address)
        v = PERT.vault
        r[(v, abi.ADAPTERS_LENGTH)] = "0x" + w(1)
        r[(v, abi.TOTAL_ASSETS)] = "0x" + w(total)
        r[(v, abi.PERFORMANCE_FEE)] = "0x" + w(performance_fee)
        r[(v, abi.MANAGEMENT_FEE)] = "0x" + w(0)
        r[(v, abi.MAX_RATE)] = "0x" + w(max_rate_wad)
        r[(v, abi.ADAPTERS + w(0))] = "0x" + aw(ADAPTER)
        r[(ADAPTER, abi.ADAPTER_MORPHO)] = "0x" + aw(MORPHO)
        r[(ADAPTER, abi.MARKET_IDS_LENGTH)] = "0x" + w(1)
        r[(ADAPTER, abi.MARKET_IDS + w(0))] = MARKET_ID
        params = "0x" + aw(PERT.token_address) + aw(USDT0) + aw("0x" + "99" * 20) + aw(IRM) + w(770_000_000_000_000_000)
        market_words = [supply_assets, supply_assets * 10 ** 6, borrow_assets, borrow_assets * 10 ** 6, 1, 0]
        r[(MORPHO, abi.ID_TO_MARKET_PARAMS + MARKET_ID[2:])] = params
        r[(MORPHO, abi.MARKET + MARKET_ID[2:])] = "0x" + "".join(w(x) for x in market_words)
        r[(MORPHO, abi.POSITION + MARKET_ID[2:] + aw(ADAPTER))] = "0x" + w(lent * 10 ** 6) + w(0) + w(0)
        r[(IRM, abi.BORROW_RATE_VIEW + params[2:2 + 320] + "".join(w(x) for x in market_words))] = "0x" + w(rate_wad)
        self.responses = r
        self.lent, self.total = lent, total

    def answer(self, to: str, data: str) -> str | None:
        to = to.lower()
        if self.dead_pool and to == PERT.pool:
            return None
        if not self.vault_shape_ok and to == PERT.vault:
            return None
        got = self.responses.get((to, data))
        if got is not None:
            return got
        if to == PERT.pool and data.startswith(abi.GET_DY):
            i, j = abi.uint("0x" + data[10:], 0), abi.uint("0x" + data[10:], 1)
            ok = {(1 - self.token_index, self.token_index), (self.token_index, 1 - self.token_index)}
            return "0x" + w(self.dy) if (i, j) in ok else None
        return None

    async def post(self, url: str, payload, timeout: float):
        if self.down:
            raise ConnectionError("sin red")
        out = []
        self.batches += 1
        for item in payload:
            self.methods.append(item["method"])
            if item["method"] == "eth_chainId":
                out.append({"jsonrpc": "2.0", "id": item["id"], "result": hex(self.chain_id)})
                continue
            self.blocks.append(item["params"][1])
            call = item["params"][0]
            self.calls.append((call["to"].lower(), call["data"]))
            res = self.answer(call["to"], call["data"])
            out.append({"jsonrpc": "2.0", "id": item["id"], "result": res} if res is not None
                       else {"jsonrpc": "2.0", "id": item["id"], "error": {"code": 3, "message": "execution reverted"}})
        return out


def belo_prices(pairs: dict[str, tuple[str, str]] | None = None) -> Callable:
    """La API pública de precios de belo, falsa: USDT/PERt con bid 3,4 y ask 3,6 (mid 3,5) por defecto."""
    table = pairs or {"USDT/PERt": ("3.4", "3.6"), "USDT/ARGt": ("1700", "1800")}
    body = [{"pairCode": p, "bid": b, "ask": a} for p, (b, a) in table.items()]

    async def get(url: str, timeout: float):
        return json.loads(json.dumps(body))

    return get
