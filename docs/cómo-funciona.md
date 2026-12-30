# Cómo funciona por dentro, sin saber programar

Burn Control hace cuatro cosas: **reúne** lo que quieres grabar, **mide** si cabe, lo **graba** y lo **vuelve a leer**
para asegurarse. Cada archivo se encarga de una sola parte, como las personas de un taller.

| Archivo | Su trabajo, en una frase |
|---|---|
| `drives.py` | Mira qué grabadora hay y qué disco tiene dentro. |
| `discs.py` | Diccionario de discos: cuánto cabe en cada uno y si se puede volver a usar. |
| `project.py` | La lista de lo que vas a grabar: la mide y la reparte si no cabe. |
| `engine.py` | El que graba, copia, borra y comprueba. |
| `sectors.py` | Lee un disco trozo a trozo. |
| `requirements.py` | Al abrir, comprueba que están todas las herramientas y que funcionan. |
| `power.py` | Impide que el equipo se suspenda mientras se graba. |
| `config.py` | Recuerda tus ajustes, tu lista y los informes. |
| `i18n.py` | El traductor: español o inglés. |
| `app.py` | La ventana, el menú y la tarjeta de la grabadora. |
| `page_data.py`, `page_music.py`, `page_tools.py` | Las secciones del menú. |
| `runner.py` | La pantalla que se ve mientras se graba. |
| `page.py`, `widgets.py` | Piezas que comparten las secciones, como el dibujo del disco. |

## Qué pasa cuando pulsas «Grabar disco»

1. Calcula el tamaño exacto. Si no cabe, se detiene aquí: el disco sigue vacío.
2. Si el disco es regrabable y tiene algo, pregunta y lo borra.
3. Manda los datos a la grabadora. Al pasar, anota una «huella» de cada trozo: un número que cambia si cambia un solo
   dato.
4. Cierra el disco.
5. Lo lee entero, calcula otra vez las huellas y las compara. Si una no coincide, te avisa.

Mientras tanto el equipo no se suspende. Si cierras la ventana, pregunta antes de cancelar.
