"""Lo mínimo de ABI para eth_call: selectores fijos (keccak256 de la firma, verificados contra la cadena) y palabras de 32 bytes.

Solo se codifican llamadas de LECTURA (`view`). Aquí no hay firma, ni llaves, ni `eth_sendTransaction`.
"""

from __future__ import annotations

from decimal import Decimal

# Curve (pool twocrypto-ng de Twin: get_dy usa uint256, no int128; el selector int128 revierte en estos pools)
COINS = "0xc6610657"                    # coins(uint256)
GET_DY = "0x556d6e9f"                   # get_dy(uint256,uint256,uint256)
DECIMALS = "0x313ce567"                 # decimals()
# Morpho Vault V2
ADAPTERS_LENGTH = "0x5aa22bc8"          # adaptersLength()
ADAPTERS = "0x4ef501ac"                 # adapters(uint256)
TOTAL_ASSETS = "0x01e1d114"             # totalAssets()
PERFORMANCE_FEE = "0x87788782"          # performanceFee()  (WAD)
MANAGEMENT_FEE = "0xa6f7f5d6"           # managementFee()   (WAD por segundo)
MAX_RATE = "0xece1d6e5"                 # maxRate()         (WAD por segundo)
# Adaptador MorphoMarketV1 del vault
ADAPTER_MORPHO = "0xd8fbc833"           # morpho()
MARKET_IDS_LENGTH = "0xace48b45"        # marketIdsLength()
MARKET_IDS = "0x779a9683"               # marketIds(uint256)
# Morpho Blue
ID_TO_MARKET_PARAMS = "0x2c3c9157"      # idToMarketParams(bytes32)
MARKET = "0x5c60e39a"                   # market(bytes32)
POSITION = "0x93c52062"                 # position(bytes32,address)
BORROW_RATE_VIEW = "0x8c00bf6b"         # borrowRateView(MarketParams,Market) de la IRM


def word(value: int) -> str:
    if value < 0 or value >= 1 << 256:
        raise ValueError("fuera de rango")
    return f"{value:064x}"


def addr_word(value: str) -> str:
    return value.lower().removeprefix("0x").rjust(64, "0")


def uint(data: str, index: int = 0) -> int:
    """La palabra `index` de una respuesta como entero."""
    raw = data.removeprefix("0x")
    chunk = raw[index * 64:(index + 1) * 64]
    if len(chunk) != 64:
        raise ValueError("respuesta corta")
    return int(chunk, 16)


def address(data: str, index: int = 0) -> str:
    return "0x" + word(uint(data, index))[-40:]


def wad(value: int) -> Decimal:
    return Decimal(value) / Decimal(10) ** 18
