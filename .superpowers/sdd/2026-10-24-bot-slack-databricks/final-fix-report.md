# Final fix report

Los 8 puntos aplicados. Tests: `pytest tests/slackbot` verde.
Notas: Cancelar necesita el id, asi que ahora su boton lleva el mismo `value` que Ejecutar (slack.py). `responder` se extrajo a `enviar_slack` para poder testearlo. El `requirements.txt` de la raiz ya existia (dependencias locales del pipeline): se fusionaron las cotas del bot en el, en vez de reemplazarlo.
