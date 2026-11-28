"""Escritor de belo: el único camino por el que Elo puede depositar en una alcancía propia (ADR-0002).

Solo `apoyo.vault_moves` importa este paquete (test AST en `tests/test_import_boundaries.py`). Ni la API, ni el LLM, ni
Telegram, ni el lector `apoyo.belo` lo alcanzan: por eso no se reexporta nada aquí, cada módulo se importa por su nombre.
"""
