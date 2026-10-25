from unittest.mock import MagicMock

from slackbot.socket_mode import _Vistos, ejecutar_con_reconexion, traducir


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


def test_fallo_del_nucleo_no_propaga():
    n = MagicMock()
    n.atender.side_effect = RuntimeError("secreto")
    s = _ev()
    traducir(s["type"], s["payload"], n)


def test_reconexion_con_espera_creciente():
    c = MagicMock()
    c.is_connected.return_value = False
    c.connect.side_effect = [OSError(), OSError(), OSError(), None]
    esperas, vueltas = [], iter([True] * 4 + [False])
    ejecutar_con_reconexion(c, dormir=esperas.append, seguir=lambda: next(vueltas))
    assert esperas[:3] == [1.0, 2.0, 4.0]
