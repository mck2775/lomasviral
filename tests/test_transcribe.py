from scripts import transcribe


def test_agrupa_respetando_pausa():
    palabras = [{"inicio": 0.0, "fin": 0.3, "texto": "uno"},
                {"inicio": 0.3, "fin": 0.6, "texto": "dos"},
                {"inicio": 2.0, "fin": 2.3, "texto": "tres"}]
    chunks = transcribe.agrupar_chunks(palabras)
    assert len(chunks) == 2
    assert chunks[0]["texto"] == "uno dos"


def test_palabra_unica_entre_pausas_se_emite():
    palabras = [{"inicio": 0.0, "fin": 0.2, "texto": "solo"},
                {"inicio": 5.0, "fin": 5.2, "texto": "otra"}]
    chunks = transcribe.agrupar_chunks(palabras)
    assert [c["texto"] for c in chunks] == ["solo", "otra"]


def test_chunks_respetan_maximo():
    palabras = [{"inicio": i * 0.3, "fin": i * 0.3 + 0.3, "texto": f"p{i}"} for i in range(12)]
    chunks = transcribe.agrupar_chunks(palabras)
    assert all(len(c["texto"].split()) <= 5 for c in chunks)


def test_verificar_duracion_avisa_por_desvio():
    assert transcribe.verificar_duracion(60.0, 61.0) is None
    assert transcribe.verificar_duracion(60.0, 30.0) is not None


def test_generar_ass_contiene_dialogos():
    ass = transcribe.generar_ass([{"inicio": 0.0, "fin": 1.5, "texto": "hola"}])
    assert "[Events]" in ass and "Dialogue:" in ass and "hola" in ass
