from apoyo.belo.paste import parse_pasted


def test_safari_copia_sin_http_y_se_acepta():
    got = parse_pasted("127.0.0.1:8765/callback?code=abc&state=xyz")
    assert (got.code, got.state) == ("abc", "xyz")


def test_otro_host_sin_esquema_sigue_rechazado():
    import pytest
    from apoyo.belo.paste import PasteError
    with pytest.raises(PasteError):
        parse_pasted("evil.com:8765/callback?code=abc&state=xyz")
