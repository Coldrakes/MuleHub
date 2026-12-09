# MuleHub

Aplicación de escritorio para Windows que consulta películas y series en TMDB y envía el archivo elegido a la cola de descargas de aMule.

## Puesta en marcha

En PowerShell, desde la raíz del proyecto y con Python 3.10 o posterior:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

1. Obtén el **token de lectura de la API** en la configuración de tu cuenta de [TMDB](https://developer.themoviedb.org/docs/authentication-application).
2. Usa [aMule 3.1.0 o posterior con amuleapi](https://amule-org.github.io/docs/manual/interfaces/amuleapi). Activa las conexiones externas y configura el acceso del servicio al núcleo de aMule. Define una contraseña de administrador para el servicio web e inicia aMule y amuleapi. Conecta aMule a eD2k o Kad antes de buscar.
3. En MuleHub, abre **Ajustes**, introduce el token de lectura y la contraseña de administrador de **amuleapi**, y pulsa **Guardar**. La URL local predeterminada es `http://127.0.0.1:4713`. Para una instalación remota, indica la URL HTTPS del servicio.

## Ajustes

En **Ajustes** puedes guardar la URL, la red de aMule, el idioma y la resolución preferidos y el modo de descarga. Windows conserva los ajustes por usuario y el Administrador de credenciales guarda el token de TMDB y la contraseña de amuleapi. Para quitar una credencial guardada, borra su campo y pulsa **Guardar**.

Cuando un campo está vacío, MuleHub usa `TMDB_READ_TOKEN`, `AMULE_PASSWORD` o `AMULE_URL` del entorno, si están definidas. Los valores del entorno se usan durante la sesión.

## Buscar y descargar

**Descubrir** reúne las tendencias semanales de TMDB, películas populares, series populares, películas de acción y series de comedia. Las secciones **Películas** y **Series** incluyen carruseles por género y acotan la búsqueda por título. Usa las flechas de cada carrusel para ver más pósteres. Selecciona un póster para abrir la ficha y pulsa **Volver al catálogo** para regresar al mismo carrusel o a los resultados de búsqueda.

Al estrechar la ventana, el menú lateral se reduce a iconos, las tarjetas se reducen y la ficha coloca el póster encima de la información. Los carruseles conservan el desplazamiento horizontal y la ficha se puede recorrer verticalmente.

**Solicitudes** muestra las búsquedas automáticas en segundo plano y la cola de aMule con su estado y progreso. Pulsa **Actualizar** para consultar aMule en ese momento.

## Biblioteca local

En **Ajustes**, configura por separado **Carpeta de películas** y **Carpeta de series** con **Examinar…**. Abre **Biblioteca** en el menú lateral para escanear ambas rutas y sus subcarpetas. Pulsa **Escanear** después de añadir archivos manualmente. Si tenías una única ruta guardada, MuleHub seguirá mostrándola en la biblioteca hasta que configures las nuevas carpetas. Solo las nuevas carpetas sirven como destinos automáticos.

MuleHub deduce títulos, años y episodios a partir de los nombres. Por ejemplo, reconoce `Películas/Alien (1979).mkv`, `Series/Friends/Friends.S01E02.mkv` y `Series/Friends/Temporada 1/02 - El del sonograma.mkv`. Los episodios se agrupan por serie y temporada. **Por revisar** reúne archivos de vídeo cuyo título o episodio no se ha podido deducir. La carpeta se guarda entre sesiones. El escaneo lee los nombres y los mantiene en el equipo, sin subir archivos a TMDB ni modificar la biblioteca.

El catálogo y las fichas muestran **Descargada** si una película coincide con un archivo local por título y, cuando se conoce en ambos lados, por año. Una serie local figura como **Completa** si tienes todos sus episodios emitidos en temporadas regulares, o **Incompleta** si falta alguno. Los especiales, episodios futuros y episodios sin fecha de emisión quedan fuera del cálculo. Para una serie local que todavía aparece como **Sin comprobar**, selecciona su nombre en **Biblioteca** y pulsa **Comprobar serie** para consultar su título en TMDB.

## Organización para Plex

Cuando envías una película o un episodio desde MuleHub al aMule de este equipo, la aplicación recuerda la selección entre sesiones. Mientras MuleHub está abierto, consulta aMule y mueve los archivos que confirma como finalizados al destino correspondiente. El año se incluye cuando TMDB lo proporciona:

- Películas: `Alien (1979)/Alien (1979) [1080p].mkv`.
- Series: `Friends (1994)/Season 01/Friends (1994) - S01E02 [720p].mkv`.

Si el nombre de origen incluye una resolución reconocible, MuleHub la añade entre corchetes. La ficha de la película o del episodio muestra las resoluciones disponibles en la biblioteca, incluidas las de archivos incorporados manualmente con esa etiqueta.

El seguimiento se aplica a solicitudes nuevas hechas desde MuleHub. MuleHub conserva el archivo de origen si falta el destino, no puede identificar la descarga finalizada o ya existe un archivo con ese nombre. Los errores aparecen en **Solicitudes**.

Al completar un traslado, MuleHub vuelve a escanear las carpetas y actualiza la biblioteca y las fichas. El botón **Escanear** también solicita una comprobación inmediata de las descargas pendientes en aMule.

Los fallos de acceso y traslado se registran en `%LOCALAPPDATA%\MuleHub\mulehub.log`. Si MuleHub no puede escribir en esa carpeta, envía el diagnóstico a la terminal desde la que se inició.

La ficha de película reúne la imagen panorámica, el póster, el resumen, el reparto y las recomendaciones, según los datos disponibles en TMDB. Desde la cabecera puedes buscar el archivo en aMule y abrir el tráiler en el navegador cuando esté disponible.

La ficha de serie muestra la panorámica, el póster y el resumen. Abre una temporada para consultar sus episodios, ordenados de más reciente a más antiguo. Cada episodio incluye la fecha, la sinopsis y una imagen cuando TMDB proporciona esos datos. Pulsa **Buscar en aMule** en el episodio que te interese.

El modo `global` usa eD2k y `kad` usa Kad. El modo `all` requiere que el núcleo admita la búsqueda combinada.

MuleHub busca usando los títulos traducido y original cuando se distinguen. Para una película con año conocido, exige el título seguido del año en el nombre del archivo. Para una serie, busca primero por título y episodio. Si esa consulta no encuentra candidatos con fuentes completas, amplía la búsqueda al título y comprueba el episodio en los nombres recibidos. Reconoce formatos como `S01E02`, `1x02`, `T01C02` y `Temporada 1 Episodio 2`, incluso si hay un año o una etiqueta de idioma entre el título y el episodio. También comprueba los nombres alternativos agrupados por aMule.

Prioriza archivos con alguna fuente completa, luego el idioma y la resolución preferidos y, por último, el número de fuentes completas y totales. El idioma y la resolución se estiman a partir del nombre.

Con la descarga automática desactivada, la búsqueda también se realiza en segundo plano. En **Solicitudes**, selecciona la búsqueda y pulsa **Revisar resultados** para comparar hasta cinco candidatos antes de confirmar. Para pasar directamente a la descarga, activa **Descargar el mejor resultado sin confirmación** en **Ajustes**. Las solicitudes automáticas se guardan entre sesiones. Al desactivar el ajuste, las solicitudes automáticas pendientes quedan en pausa.

Con el modo automático disponible puedes usar **Solicitar serie completa** desde la cabecera de una serie o **Solicitar temporada** junto a una temporada. MuleHub busca los episodios emitidos, omite los que ya detecta en la biblioteca y evita solicitudes duplicadas. Las series completas abarcan las temporadas regulares. En **Solicitudes** puedes ver qué episodios están pendientes, cuáles se enviaron a aMule y cuáles no devolvieron resultados. aMule gestiona la transferencia.

## Créditos

This product uses the TMDB API but is not endorsed or certified by TMDB.

Logotipo de TMDB por Travis Bell, obtenido de [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Tmdb.new.logo.svg) bajo [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
