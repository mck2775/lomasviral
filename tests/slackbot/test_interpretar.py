import pytest

from slackbot.interpretar import ESQUEMA, interpretar, validar


def test_orden_completa_se_extrae():
    crudo = {
        "accion": "lanzar_lote",
        "parametros": {"cantidad": 3, "hashtags": ["motivacion"],
                       "min_likes": 100000, "top_n": None,
                       "usar_apify": None, "canales": ["tiktok", "youtube"]},
    }
    out = interpretar("lanza 3 videos con #motivacion y 100000 likes",
                      llamar_llm=lambda _t, _e: crudo)
    assert out["parametros"]["cantidad"] == 3
    assert out["parametros"]["min_likes"] == 100000
    # Review Focus: lo no mencionado queda en None, nunca inventado.
    assert out["parametros"]["top_n"] is None


def test_cantidad_como_string_se_rechaza():
    # Review Focus #2: no se trunca ni se convierte en silencio.
    with pytest.raises(ValueError, match="cantidad"):
        validar("lanzar_lote", {"cantidad": "10", "hashtags": ["a"], "canales": ["tiktok"]})


def test_cantidad_como_float_se_rechaza():
    with pytest.raises(ValueError, match="cantidad"):
        validar("lanzar_lote", {"cantidad": 10.0, "hashtags": ["a"], "canales": ["tiktok"]})


def test_cantidad_fuera_de_rango_se_rechaza():
    with pytest.raises(ValueError, match="cantidad"):
        validar("lanzar_lote", {"cantidad": 0, "hashtags": ["a"], "canales": ["tiktok"]})
    with pytest.raises(ValueError, match="cantidad"):
        validar("lanzar_lote", {"cantidad": 21, "hashtags": ["a"], "canales": ["tiktok"]})


def test_cantidad_booleana_se_rechaza():
    # isinstance(True, int) es True: sin este caso, un `true` del LLM se
    # convertiría en cantidad=1 sin que nadie lo pidiera.
    with pytest.raises(ValueError, match="cantidad"):
        validar("lanzar_lote", {"cantidad": True, "hashtags": ["a"], "canales": ["tiktok"]})


def test_min_likes_negativo_se_rechaza():
    with pytest.raises(ValueError, match="min_likes"):
        validar("lanzar_lote", {"cantidad": 1, "hashtags": ["a"],
                                "min_likes": -1, "canales": ["tiktok"]})


def test_hashtags_vacio_es_none_no_lista_vacia():
    # Review Focus #1: has_vacío no debe traducirse a "vaciar los del job".
    out = validar("lanzar_lote", {"cantidad": 1, "hashtags": [],
                                  "canales": ["tiktok"]})
    assert out["hashtags"] is None


def test_hashtags_se_normalizan_sin_almohadilla():
    out = validar("lanzar_lote", {"cantidad": 1, "hashtags": ["#motivacion ", "amor"],
                                  "canales": ["tiktok"]})
    assert out["hashtags"] == ["motivacion", "amor"]


def test_canal_invalido_se_rechaza():
    with pytest.raises(ValueError, match="canal"):
        validar("lanzar_lote", {"cantidad": 1, "hashtags": ["a"], "canales": ["instagram"]})


def test_sin_canales_se_rechaza():
    with pytest.raises(ValueError, match="canal"):
        validar("lanzar_lote", {"cantidad": 1, "hashtags": ["a"], "canales": []})


def test_respuesta_fuera_de_esquema_pide_aclaracion():
    out = interpretar("hola", llamar_llm=lambda _t, _e: {"accion": "inventada"})
    assert out["accion"] == "no_entendido"


def test_llm_caido_pide_aclaracion():
    def revienta(_t, _e):
        raise RuntimeError("timeout")
    out = interpretar("lanza videos", llamar_llm=revienta)
    assert out["accion"] == "no_entendido"


def test_el_esquema_declara_las_cuatro_acciones():
    nombres = set(ESQUEMA["properties"]["accion"]["enum"])
    assert {"lanzar_lote", "consultar_estado", "listar_pendientes",
            "estado_videos", "no_entendido"} == nombres


def test_valueerror_de_validar_se_propaga():
    # Requisito de la spec: un parametro fuera de rango no se convierte en
    # "no_entendido"; el llamador decide que responder.
    crudo = {"accion": "lanzar_lote",
             "parametros": {"cantidad": 999, "hashtags": ["a"], "canales": ["tiktok"]}}
    with pytest.raises(ValueError, match="cantidad"):
        interpretar("lanza 999 videos", llamar_llm=lambda _t, _e: crudo)


def test_parametros_none_no_revienta():
    out = interpretar("hola", llamar_llm=lambda _t, _e: {"accion": "no_entendido"})
    assert out == {"accion": "no_entendido", "parametros": {}}


def test_consulta_filtra_claves_inventadas():
    # additionalProperties: False es una promesa al modelo, no una garantia:
    # una clave inventada no debe llegar a la consulta de la tarea 5.
    crudo = {"accion": "estado_videos",
             "parametros": {"canal": "tiktok", "borrame": "DROP TABLE"}}
    out = interpretar("que se subio a tiktok", llamar_llm=lambda _t, _e: crudo)
    assert out["parametros"] == {"desde": None, "canal": "tiktok"}


def test_consulta_con_canal_ajeno_se_rechaza():
    crudo = {"accion": "estado_videos", "parametros": {"canal": "instagram"}}
    with pytest.raises(ValueError, match="canal"):
        interpretar("que se subio a instagram", llamar_llm=lambda _t, _e: crudo)


def test_listar_pendientes_con_max_booleano_se_rechaza():
    crudo = {"accion": "listar_pendientes", "parametros": {"max": True}}
    with pytest.raises(ValueError, match="max"):
        interpretar("lista pendientes", llamar_llm=lambda _t, _e: crudo)


def test_top_n_gigante_se_rechaza():
    crudo = {"accion": "lanzar_lote",
             "parametros": {"cantidad": 1, "hashtags": ["a"],
                            "canales": ["tiktok"], "top_n": 10**9}}
    with pytest.raises(ValueError, match="top_n"):
        interpretar("lanza uno", llamar_llm=lambda _t, _e: crudo)
