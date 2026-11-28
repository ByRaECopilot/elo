"""El HTML de la app lleva una CSP (la del backend solo cubre el JSON) y esa CSP deja pasar todo lo que la app carga."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _csp() -> dict[str, list[str]]:
    caddy = (ROOT / "Caddyfile").read_text(encoding="utf-8")
    match = re.search(r'header Content-Security-Policy "([^"]+)"', caddy)
    assert match, "el Caddyfile no pone Content-Security-Policy al HTML"
    out: dict[str, list[str]] = {}
    for part in match.group(1).split(";"):
        name, *values = part.split()
        out[name] = values
    return out


def test_la_csp_del_html_cierra_lo_peligroso():
    csp = _csp()
    assert csp["default-src"] == ["'self'"]
    assert csp["object-src"] == ["'none'"] and csp["frame-ancestors"] == ["'none'"]
    assert "'unsafe-inline'" not in csp["script-src"] and "'unsafe-eval'" not in csp["script-src"]
    assert "*" not in csp["script-src"] and "*" not in csp["connect-src"]


def test_la_csp_deja_pasar_lo_que_la_app_carga():
    csp = _csp()
    html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    origins = {m.group(0) for m in re.finditer(r"https://[a-z.]+", html)}
    assert {"https://fonts.googleapis.com", "https://fonts.gstatic.com"} <= origins
    assert "https://fonts.googleapis.com" in csp["style-src"] and "https://fonts.gstatic.com" in csp["font-src"]
    for font_host in ("https://fonts.googleapis.com", "https://fonts.gstatic.com"):
        assert font_host in csp["connect-src"]             # el service worker las vuelve a pedir para su caché
    assert {"https://identitytoolkit.googleapis.com", "https://securetoken.googleapis.com"} <= set(csp["connect-src"])
    assert "https://apis.google.com" in csp["script-src"]  # gapi, para el popup de acceso de Firebase
    assert csp["worker-src"] == ["'self'"] and "data:" in csp["img-src"]
    assert any(v.startswith("https://") and "firebaseapp.com" in v for v in csp["frame-src"])


def test_ninguna_capa_anuncia_su_version():
    assert re.search(r"^\s*header -Server\s*$", (ROOT / "Caddyfile").read_text(encoding="utf-8"), re.M)
    assert "server_tokens off;" in (ROOT / "frontend" / "nginx.conf").read_text(encoding="utf-8")
    assert "--no-server-header" in (ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")


def test_las_sondas_de_salud_siguen_apuntando_a_rutas_publicas_que_responden_200(app):
    """El healthcheck de compose usa /api/health y el del host /api/v1/health: ambos responden 200 sin sesión ni token."""
    from fastapi.testclient import TestClient

    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    host = (ROOT / "deploy" / "host" / "elo-healthcheck.sh").read_text(encoding="utf-8")
    assert "/api/health" in compose and "/api/v1/health" in host and "%{http_code}" in host
    with TestClient(app, base_url="http://testserver") as c:
        assert c.get("/api/health").status_code == 200
        assert c.get("/api/v1/health").status_code == 200
