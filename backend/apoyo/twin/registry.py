"""Direcciones de Twin Stablecoins en Arbitrum, con su fuente. Una sola tabla: ningún otro módulo lleva direcciones sueltas.

Fuente: https://twinfinance.notion.site/hackathon-belo-twin-stablecoins (página oficial de Twin, leída el 2026-11-28).
Los pools (Curve) y los vaults (Morpho) son de protocolos de terceros que operan de forma independiente de Twin. Los deploys
no son determinísticos: una dirección vale solo junto con su chain (aquí, siempre Arbitrum One, chainId 42161).
"""

from __future__ import annotations

from dataclasses import dataclass

SOURCE_URL = "https://twinfinance.notion.site/hackathon-belo-twin-stablecoins"
CHAIN_ID = 42161
# USDT0 en Arbitrum: la moneda con la que cada pool está pareado. Es la que `coins(i)` de cada pool debe devolver; si no
# coincide, no se cotiza (un pool cambiado no se lee como si fuera el de Twin). Dirección verificada en la lectura on-chain.
USDT0 = "0xfd086bc7cd5c481dcc9c85ebe478a1c0b69fcbb9"


@dataclass(frozen=True)
class TwinMarket:
    token: str            # ticker de Twin: ARGt, PERt…
    currency: str         # moneda local 1:1 (código ISO)
    token_address: str    # ERC-20 de 18 decimales en Arbitrum
    pool: str             # pool de Curve token/USDT0 en Arbitrum
    vault: str            # vault de Morpho («<token> Prime») en Arbitrum
    price_pair: str       # par de la API pública de belo con el que se compara: cuántos token por 1 USDT


def _m(token: str, currency: str, token_address: str, pool: str, vault: str) -> TwinMarket:
    return TwinMarket(token, currency, token_address.lower(), pool.lower(), vault.lower(), f"USDT/{token}")


TWIN_MARKETS: dict[str, TwinMarket] = {m.token: m for m in (
    _m("ARGt", "ARS", "0x59863989d080B22476DB95656d0C3CC18be92214", "0x356d349da9add7efb56a35fab939a2c6d852f853",
       "0x9Dd3F844747AB78d616BF76DB92756E17A064aDD"),
    _m("BRAt", "BRL", "0xC4ed6Aba5373D78E160F4df39e011F078Be54df8", "0xeef48df5f1c509cd9730774b4e8a4464626ef8d5",
       "0x207396cbe2f6f50670eaa69584c9f723924c7fe9"),
    _m("COLt", "COP", "0xa16d5DB80A45157E0e451750B81FF0CC0b61d558", "0x7d2dffa9e903b8377c96196da424c7965b06bcc3",
       "0x596FD4C6cAb1aeBCe2a847773Ca87F24349D0c56"),
    _m("PERt", "PEN", "0x899438713f62B04d6CD8e8709986F7256fB6E3d9", "0x41af8cc0811dd07f167752b821cf5b11dba7ca85",
       "0x5eD1aeFACb3B6CCC3F924B1d8915754Ed780266F"),
    _m("MEXt", "MXN", "0xb96aA6babCcD738d6644ADd4912fE5eFbEBF5a25", "0x6edbf3ada7b6d9524c3248955538d573aae449cf",
       "0x3046bc254bD2269eC5C3478692be619441Bb11A5"),
    _m("CHLt", "CLP", "0xe8dbC4680235cCAeFf48e4C0B0EaceeBb89E5e17", "0xa087f05ecd245476d7844f6eab28d98724696ac2",
       "0xb5cd19e8e884e8e0e6dD8eDF54C172BD865A7BAd"),
    _m("BOLt", "BOB", "0x1edF5E61B6a4Fe19FEf3A695328F61aAa07728eA", "0x9c7809c813bcc67e288c56d5ce5e0225996bfcd2",
       "0x8dE92AFea0266A67c451b5AD1318bc0A9d834a7E"),
)}
