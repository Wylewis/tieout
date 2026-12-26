# TieOut

**Un agente que responde preguntas sobre empresas que cotizan en Estados Unidos a partir de sus
reportes a la SEC, y comprueba cada cifra antes de mostrarla.** Cada número lleva una etiqueta
(*verificado en XBRL*, *encontrado en el texto* o *sin respaldo*) y un enlace a su fuente. Si la cifra
que responde la pregunta no tiene respaldo, no da respuesta.

[![La demo: se elige una pregunta sobre NVIDIA, la respuesta muestra la fuente de cada número, el mismo número aparece en el documento de la SEC, y una pregunta sin respaldo queda sin respuesta](docs/img/demo.gif)](https://tieout.botifyservice.workers.dev)

**[Prueba la demo](https://tieout.botifyservice.workers.dev)**

Este es un resumen. El [README completo](README.md) y el [artículo](docs/writeup.md) están en inglés.

## Resultados

Lo construí para demostrar que comprobar cada cifra reduce los números inventados y sube la
exactitud. Lo medí, y salió verdad a medias:

| 400 preguntas reservadas, 25 empresas | Exactitud (intervalo del 95%) | Respuestas con un número sin rastrear | Costo por pregunta |
| --- | --- | ---: | ---: |
| **Haiku 5.5, todo activado** | **99.5%** [98.8, 100.0] | **0.0%** | **$0.0010** |
| Haiku 5.5, sin verificador | 98.2% [97.0, 99.2] | 7.2% | $0.0010 |
| Haiku 5.5, sin calculadora | 96.0% [93.2, 98.2] | 0.2% | $0.0010 |
| Sonnet 5.5, todo activado | 100.0% [99.2, 100.0] | 0.0% | $0.0126 |

- **No había cifras inventadas que reducir.** Con estas herramientas, ningún modelo de Claude inventó
  una, con o sin verificador.
- **Las cifras quedaron rastreables.** En FinanceBench, las respuestas con algún número sin fuente
  rastreada bajaron de 37.6% a 2.4% con Haiku. Elegí esta medida después de ver las corridas, y que un
  número no esté rastreado no significa que sea falso.
- **La exactitud cambió poco:** +0.5 puntos [0.0, 1.2] en Haiku entre el primer borrador y la respuesta
  final, y nada en Sonnet.
- **Un modelo débil empeoró.** qwen3.5:9b, corriendo en una laptop, perdió 7.5 puntos [1.2, 15.4] en 80
  preguntas: al pedirle que corrigiera una cifra, arruinó más respuestas buenas de las que arregló.
- **El modelo barato alcanza:** medio punto menos que Sonnet por la doceava parte del costo.

## Cómo funciona

1. El modelo busca los datos con herramientas: documentos, secciones, valores XBRL y calculadora.
2. Escribe la respuesta sin números. Deja un marcador por cada cifra y la declara aparte, con su
   fuente.
3. El código, sin ningún modelo, compara cada cifra con lo que la empresa reportó. Se acepta media
   unidad del último dígito mostrado, nunca un porcentaje.
4. Lo que falla vuelve al modelo una sola vez. Si la cifra clave sigue sin respaldo, no hay respuesta.

Las preguntas en español se responden en español, con las cifras en formato español.

## Pruébalo

Necesitas [uv](https://docs.astral.sh/uv/) y una clave de la API de Anthropic, o un modelo local en
[Ollama](https://ollama.com).

```bash
git clone https://github.com/Wylewis/tieout && cd tieout
uv sync --extra agent && cp .env.example .env   # agrega tu nombre, correo (los pide la SEC) y clave
uv run tieout ask "¿Cuánto crecieron los ingresos de Apple en el ejercicio fiscal 2025?"
```

## Límites

- **Verificado no es lo mismo que correcto.** Se comprueba que la cifra sea cierta, no que responda la
  pregunta. En 26 de las 29 respuestas malas de qwen hay una cifra cierta en el lugar equivocado.
- **Las preguntas son fáciles para los modelos fuertes,** así que no sirven para separarlos.
- **75 de las 125 preguntas de FinanceBench no tienen exactitud aquí:** las califica un modelo que
  todavía no ha sido validado por una persona.

Licencia MIT. Los datos de SEC EDGAR son de dominio público. No es asesoría de inversión.
