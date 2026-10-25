import hashlib
import hmac

from slackbot.firma import firma_valida

SECRETO = "8f14e45fceea167a5a36dedd4bea2543"
CUERPO = b'{"type":"event_callback"}'
AHORA = 1_800_000_000.0


def firmar(ts: str, cuerpo: bytes) -> str:
    base = f"v0:{ts}:".encode() + cuerpo
    return "v0=" + hmac.new(SECRETO.encode(), base, hashlib.sha256).hexdigest()


def test_firma_correcta_y_reciente_pasa():
    ts = str(int(AHORA))
    assert firma_valida(SECRETO, ts, CUERPO, firmar(ts, CUERPO), ahora=AHORA)


def test_firma_con_cuerpo_distinto_falla():
    ts = str(int(AHORA))
    assert not firma_valida(SECRETO, ts, b"otro", firmar(ts, CUERPO), ahora=AHORA)


def test_firma_con_secreto_distinto_falla():
    ts = str(int(AHORA))
    base = f"v0:{ts}:".encode() + CUERPO
    ajena = "v0=" + hmac.new(b"otro", base, hashlib.sha256).hexdigest()
    assert not firma_valida(SECRETO, ts, CUERPO, ajena, ahora=AHORA)


def test_timestamp_viejo_falla_aunque_el_hmac_sea_correcto():
    # Review Focus #5: fuera de la ventana de 5 minutos no vale.
    ts = str(int(AHORA - 301))
    assert not firma_valida(SECRETO, ts, CUERPO, firmar(ts, CUERPO), ahora=AHORA)


def test_timestamp_del_futuro_falla():
    # Reloj adelantado no debe abrir una ventana indefinida.
    ts = str(int(AHORA + 301))
    assert not firma_valida(SECRETO, ts, CUERPO, firmar(ts, CUERPO), ahora=AHORA)


def test_firma_ausente_o_mal_formada_falla():
    ts = str(int(AHORA))
    assert not firma_valida(SECRETO, ts, CUERPO, "", ahora=AHORA)
    assert not firma_valida(SECRETO, ts, CUERPO, "v0=zzz", ahora=AHORA)
    assert not firma_valida(SECRETO, "no-numero", CUERPO, firmar(ts, CUERPO), ahora=AHORA)
