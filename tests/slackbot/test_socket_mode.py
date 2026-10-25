from unittest.mock import MagicMock

import logging

import pytest

from slackbot.socket_mode import (_Vistos, crear_procesador,
                                  ejecutar_con_reconexion, traducir)


def _ev(**kw):
    ev = {"type": "app_mention", "text": "estado", "channel": "C1", "ts": "1.0"}
    ev.update(kw)
    return {"type": "events_api", "payload": {"event": ev}}


def _correr(sobre, vistos=None):
    n = MagicMock()
    traducir(sobre["type"], sobre["payload"], n, vistos)
    return n


def test_mencion_llama_atender_con_texto_y_canal():
    n = _correr(_ev())
    n.atender.assert_called_once_with("estado", "C1")


def test_message_llama_atender():
    n = _correr(_ev(type="message"))
    n.atender.assert_called_once_with("estado", "C1")


def test_propio_bot_y_subtype_no_llaman_nada():
    for extra in ({"bot_id": "B1"}, {"subtype": "bot_message"},
                  {"subtype": "message_changed"}):
        n = _correr(_ev(**extra))
        assert not n.method_calls


def test_mencion_y_message_duplicados_se_atienden_una_vez():
    v, n = _Vistos(), MagicMock()
    for tipo in ("app_mention", "message"):
        s = _ev(type=tipo)
        traducir(s["type"], s["payload"], n, v)
    n.atender.assert_called_once()


def _accion(action_id, valor='{"id":"x"}'):
    return {"type": "interactive", "payload": {
        "type": "block_actions", "channel": {"id": "C9"},
        "actions": [{"action_id": action_id, "value": valor}]}}


def test_block_actions_despacha_por_action_id():
    n = _correr(_accion("ejecutar"))
    n.ejecutar.assert_called_once_with('{"id":"x"}', "C9")
    n.cancelar.assert_not_called()
    n = _correr(_accion("cancelar"))
    n.cancelar.assert_called_once_with('{"id":"x"}', "C9")
    n.ejecutar.assert_not_called()


def test_action_id_desconocido_no_llama_nada():
    assert not _correr(_accion("otro")).method_calls


def test_sobres_malformados_no_lanzan():
    n = MagicMock()
    for tipo, p in [("events_api", None), ("events_api", {}), ("events_api", {"event": "x"}),
                    ("events_api", {"event": {"type": "message"}}),
                    ("interactive", {"actions": "x"}),
                    ("interactive", {"type": "block_actions", "actions": [1]}),
                    ("desconocido", {}), (None, None)]:
        traducir(tipo, p, n)
    assert not n.method_calls


def test_fallo_del_nucleo_no_propaga_ni_filtra(caplog):
    n = MagicMock()
    n.atender.side_effect = RuntimeError("secreto")
    s = _ev()
    with caplog.at_level(logging.DEBUG):
        traducir(s["type"], s["payload"], n)
    assert "secreto" not in caplog.text
    assert "RuntimeError" in caplog.text


def test_fallo_de_una_accion_no_salta_las_demas():
    n = MagicMock()
    n.ejecutar.side_effect = RuntimeError("x")
    payload = {"type": "block_actions", "channel": {"id": "C9"}, "actions": [
        {"action_id": "ejecutar", "value": "a"},
        {"action_id": "cancelar", "value": "b"}]}
    traducir("interactive", payload, n)
    n.cancelar.assert_called_once_with("b", "C9")


def test_actions_vacio_o_no_lista():
    for acciones in ([], "x"):
        n = MagicMock()
        traducir("interactive", {"type": "block_actions", "channel": {"id": "C"},
                                 "actions": acciones}, n)
        assert not n.method_calls


def test_block_actions_sin_channel_usa_container():
    p = _accion("ejecutar")["payload"]
    del p["channel"]
    p["container"] = {"channel_id": "C7"}
    n = MagicMock()
    traducir("interactive", p, n)
    n.ejecutar.assert_called_once_with('{"id":"x"}', "C7")


def test_block_actions_sin_canal_alguno_se_descarta():
    p = _accion("ejecutar")["payload"]
    del p["channel"]
    n = MagicMock()
    traducir("interactive", p, n)
    assert not n.method_calls


def test_message_deleted_y_view_submission_se_ignoran():
    assert not _correr(_ev(subtype="message_deleted")).method_calls
    assert not _correr({"type": "interactive",
                        "payload": {"type": "view_submission"}}).method_calls


def test_mismo_ts_en_dos_canales_se_atiende_en_ambos():
    v, n = _Vistos(), MagicMock()
    for canal in ("C1", "C2"):
        s = _ev(channel=canal)
        traducir(s["type"], s["payload"], n, v)
    assert n.atender.call_count == 2


def test_sin_ts_no_se_deduplica():
    v, n = _Vistos(), MagicMock()
    for _ in range(2):
        s = _ev(ts=None)
        traducir(s["type"], s["payload"], n, v)
    assert n.atender.call_count == 2


def test_ack_antes_del_nucleo():
    orden = []
    client = MagicMock()
    client.send_socket_mode_response.side_effect = lambda r: orden.append(("ack", r.envelope_id))
    n = MagicMock()
    n.atender.side_effect = lambda *a: orden.append(("nucleo",))
    req = MagicMock(envelope_id="E1", type="events_api", payload=_ev()["payload"])
    crear_procesador(n)(client, req)
    assert orden == [("ack", "E1"), ("nucleo",)]


def test_si_el_ack_falla_traducir_sigue():
    client = MagicMock()
    client.send_socket_mode_response.side_effect = OSError("caido")
    n = MagicMock()
    req = MagicMock(envelope_id="E1", type="events_api", payload=_ev()["payload"])
    crear_procesador(n)(client, req)
    n.atender.assert_called_once_with("estado", "C1")


class _SocketFalso:
    """is_connected() solo pasa a True tras `conecta_en` intentos; connect_to_new_endpoint
    no lanza ante fallo de red (como el SDK real)."""

    def __init__(self, conecta_en=None, error=None):
        self.intentos, self.conecta_en, self.error = 0, conecta_en, error

    def is_connected(self):
        return self.conecta_en is not None and self.intentos >= self.conecta_en

    def connect_to_new_endpoint(self):
        self.intentos += 1
        if self.error:
            raise self.error


def test_reconexion_con_espera_creciente_sin_excepciones():
    c = _SocketFalso(conecta_en=None)
    esperas, vueltas = [], iter([True] * 4 + [False])
    ejecutar_con_reconexion(c, dormir=esperas.append, seguir=lambda: next(vueltas))
    assert esperas == [1.0, 2.0, 4.0, 8.0]
    assert c.intentos == 4


def test_reconexion_resetea_espera_al_conectar():
    c = _SocketFalso(conecta_en=3)
    esperas, vueltas = [], iter([True] * 4 + [False])
    ejecutar_con_reconexion(c, sondeo=5.0, dormir=esperas.append,
                            seguir=lambda: next(vueltas))
    assert esperas == [1.0, 2.0, 5.0, 5.0]


def test_espera_tiene_tope():
    c = _SocketFalso(conecta_en=None)
    esperas, vueltas = [], iter([True] * 10 + [False])
    ejecutar_con_reconexion(c, dormir=esperas.append, seguir=lambda: next(vueltas))
    assert max(esperas) == 60.0


@pytest.mark.parametrize("codigo", ["invalid_auth", "not_allowed_token_type"])
def test_error_de_autenticacion_no_se_reintenta(codigo):
    err = RuntimeError("x")
    err.response = {"error": codigo}
    c = _SocketFalso(error=err)
    with pytest.raises(SystemExit):
        ejecutar_con_reconexion(c, dormir=lambda s: None)
    assert c.intentos == 1
