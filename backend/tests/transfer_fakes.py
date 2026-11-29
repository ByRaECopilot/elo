"""Un belo falso a nivel MCP para las transferencias: sirve el `tools/list` REAL (los esquemas descubiertos con el dueño, en
`docs/belo-mcp-tools.json`) y responde con la forma que belo documenta: la cotización con `id`, `amount`, `fee`,
`exchangeRate`, `expiresAt` y `debits`; el `confirm` que NO ejecuta (`awaiting_approval` en la cuenta propia o un enlace de
belo en otra) y `belo_get_transaction` con `approval` (`awaiting`, `approved`, `rejected`, `expired`).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from apoyo.belo_write.mcp_adapter import RawToolResult, ToolDescriptor

CATALOG_PATH = Path(__file__).resolve().parents[2] / "docs" / "belo-mcp-tools.json"


def catalog() -> dict:
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def real_schemas() -> dict[str, dict]:
    return {t["name"]: t["inputSchema"] for t in catalog()["tools"]}


def _iso(dt) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeBelo:
    """Estado de belo + fábrica de sesiones (`factory(token)`). Registra cada llamada y cada token usado."""

    def __init__(self, clock, *, own_account: bool = True, fee: str = "0", ttl: timedelta = timedelta(minutes=2)) -> None:
        self.clock, self.own_account, self.fee, self.ttl = clock, own_account, fee, ttl
        self.calls: list[tuple[str, dict]] = []
        self.tokens: list[str] = []
        self.sessions = 0
        self.txs: dict[str, dict] = {}
        self.schemas = real_schemas()
        self.amount_override: str | None = None
        self.debits_override: list | None = None
        self.gate: asyncio.Event | None = None      # si existe, `confirm` espera a que se abra (un confirm «en el aire»)
        self.fail: dict[str, str] = {}        # nombre de herramienta -> raise | timeout | error | garbage | html
        self.review_url = "https://app.belo.app/review/abc123"
        self.swap_rate = Decimal("3.45")        # PERt por USDT
        self.swap_shape = "from_to"             # from_to | legs | flat: tres formas plausibles de mostrar las dos patas
        self.swap_price_override: str | None = None
        self.swap_reverse_labels = False
        self.swap_legs_override: dict | None = None

    # ------------------------------------------------------------------ fábrica de sesiones
    def __call__(self, token: str):
        self.tokens.append(token)
        self.sessions += 1
        return self._open()

    @asynccontextmanager
    async def _open(self):
        yield _Session(self)

    def count(self, name: str) -> int:
        return sum(1 for n, _ in self.calls if n == name)

    def args_of(self, name: str) -> list[dict]:
        return [a for n, a in self.calls if n == name]

    # ------------------------------------------------------------------ lo que hace el titular en la app de belo
    def approve(self, tx_id: str) -> None:
        self.txs[tx_id].update(status="pending", approval="approved")

    def settle(self, tx_id: str) -> None:
        self.txs[tx_id].update(status="success")

    def reject(self, tx_id: str) -> None:
        self.txs[tx_id].update(status="failed", approval="rejected")

    def expire(self, tx_id: str) -> None:
        self.txs[tx_id].update(status="failed", approval="expired")

    # ------------------------------------------------------------------ las herramientas
    def handle(self, name: str, args: dict) -> RawToolResult:
        mode = self.fail.get(name)
        if mode == "raise":
            raise ConnectionResetError("se cayó")
        if mode == "timeout":
            raise asyncio.TimeoutError
        if mode == "error":
            return RawToolResult(True, json.dumps({"error": "SERVER_ERROR"}))
        if mode == "garbage":
            return RawToolResult(False, "esto no es json")
        if name == "belo_preview_transfer":
            return self._preview(args)
        if name == "belo_preview_swap":
            return self._preview_swap(args)
        if name in ("belo_confirm_transfer", "belo_confirm_swap"):
            return self._confirm(args)
        if name == "belo_get_transaction":
            return self._status(args)
        return RawToolResult(True, json.dumps({"error": "UNKNOWN_TOOL"}))

    def _preview(self, args: dict) -> RawToolResult:
        tx_id = str(uuid.uuid4())
        amount = self.amount_override or args["quoteAmount"]
        expires = self.clock() + self.ttl
        self.txs[tx_id] = {"status": "preview", "approval": None, "amount": args["quoteAmount"]}
        body = {"id": tx_id, "amount": amount, "fee": self.fee, "exchangeRate": "1", "expiresAt": _iso(expires),
                "debits": self.debits_override if self.debits_override is not None
                else [{"currency": "USDT", "amount": amount}]}
        return RawToolResult(False, json.dumps(body))

    def _preview_swap(self, args: dict) -> RawToolResult:
        tx_id = str(uuid.uuid4())
        amount = Decimal(args["quoteAmount"])
        if args["quoteCurrency"] == "USDT":
            usdt, pen = amount, (amount * self.swap_rate).quantize(Decimal("0.0001"))
        else:
            pen, usdt = amount, (amount / self.swap_rate).quantize(Decimal("0.000001"))
        if self.swap_legs_override:
            usdt, pen = self.swap_legs_override["usdt"], self.swap_legs_override["pen"]
        self.txs[tx_id] = {"status": "preview", "approval": None, "amount": str(usdt)}
        give, get = ("USDT", "PERt") if args["type"] == "SELL" else ("PERt", "USDT")
        if self.swap_reverse_labels:                      # belo etiqueta al revés: entrega lo que debería recibir
            give, get = get, give
        amounts = {"USDT": str(usdt), "PERt": str(pen)}
        body = {"id": tx_id, "price": self.swap_price_override or str(self.swap_rate), "pairCode": args["pairCode"],
                "expiresAt": _iso(self.clock() + self.ttl)}
        if self.swap_shape == "from_to":
            body["from"] = {"currency": give, "amount": amounts[give]}
            body["to"] = {"currency": get, "amount": amounts[get]}
        elif self.swap_shape == "legs":
            body["legs"] = [{"currency": give, "amount": amounts[give], "side": "debit"},
                            {"currency": get, "amount": amounts[get], "side": "credit"}]
        elif self.swap_shape == "none":
            pass                                # una respuesta sin las patas: no se puede comprobar nada
        else:
            body.update({"baseCurrency": "USDT", "baseAmount": amounts["USDT"],
                         "quoteCurrency": "PERt", "quoteAmount": amounts["PERt"]})
        return RawToolResult(False, json.dumps(body))

    def _confirm(self, args: dict) -> RawToolResult:
        tx = self.txs.get(args["transactionId"])
        if tx is None:
            return RawToolResult(True, json.dumps({"error": "NOT_FOUND"}))
        if self.own_account:
            tx.update(status="awaiting_approval", approval="awaiting")
            return RawToolResult(False, json.dumps({
                "id": args["transactionId"], "status": "awaiting_approval",
                "approvalExpiresAt": _iso(self.clock() + timedelta(minutes=10))}))
        return RawToolResult(False, json.dumps({"id": args["transactionId"], "url": self.review_url}))

    def _status(self, args: dict) -> RawToolResult:
        tx = self.txs.get(args["transactionId"])
        if tx is None:
            return RawToolResult(True, json.dumps({"error": "NOT_FOUND"}))
        approval = None if tx["approval"] is None else {"status": tx["approval"]}
        return RawToolResult(False, json.dumps({"id": args["transactionId"], "status": tx["status"],
                                                "approval": approval, "amount": tx["amount"]}))


class _Session:
    def __init__(self, belo: FakeBelo) -> None:
        self._b = belo

    async def list_tools(self) -> list[ToolDescriptor]:
        return [ToolDescriptor(name, schema) for name, schema in self._b.schemas.items()]

    async def call_tool(self, name: str, arguments: dict) -> RawToolResult:
        self._b.calls.append((name, dict(arguments)))
        if name in ("belo_confirm_transfer", "belo_confirm_swap") and self._b.gate is not None:
            await self._b.gate.wait()
        return self._b.handle(name, arguments)
