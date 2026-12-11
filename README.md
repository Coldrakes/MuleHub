# MuleHub

Aplicación de escritorio para Windows que consulta películas y series en TMDB y envía el archivo elegido a la cola de descargas de aMule.

## Puesta en marcha

En Windows x64, abre el instalador de MuleHub publicado en [GitHub Releases](https://github.com/Coldrakes/MuleHub/releases). Si no detecta una instalación de aMule, ofrece instalar la versión oficial que incluye la API y la interfaz web. En una instalación nueva, abre **Preferencias → Controles remotos** de aMule, activa las conexiones externas y el inicio de **amuleapi**, configura las contraseñas de conexión externa y de administrador de la API, conserva la dirección `127.0.0.1` y reinicia aMule. Luego guarda la contraseña de administrador en MuleHub. Desde **Ajustes → General → Abrir interfaz web de aMule** puedes acceder al navegador.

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

## Actualizaciones

En **Ajustes → Actualizaciones**, selecciona **Alpha** para recibir versiones de prueba y estables, o **Estable** para ver solo las estables. MuleHub también comprueba en segundo plano al abrirse y muestra un aviso cuando encuentra un instalador más reciente. Puedes leer las novedades y abrir la descarga oficial en tu navegador. Ejecuta el instalador para actualizar MuleHub. Los datos de usuario y las credenciales se guardan fuera del directorio del programa. La instalación de aMule existente se gestiona por separado.

### Generar un instalador de Windows

Con Python x64 e Inno Setup 6.3 o posterior, ejecuta desde la raíz:

```powershell
python -m venv .build-venv
.\.build-venv\Scripts\python.exe -m pip install -r requirements.txt "PyInstaller>=6.16,<7"
.\packaging\build-windows.ps1 -Python .\.build-venv\Scripts\python.exe -InnoSetup "C:\ruta\a\ISCC.exe"
```

El instalador se genera en `dist`. Para que aparezca en el comprobador de actualizaciones, publica en GitHub una versión con una etiqueta igual a la versión de `version.py` (con prefijo `v` opcional) y adjunta el archivo `MuleHub-<versión>-Windows-x64-Setup.exe`. El instalador descarga aMule desde su publicación oficial y comprueba su SHA-256 cuando se elige ese componente.

## Buscar y descargar

**Descubrir** reúne las tendencias semanales de TMDB, películas populares, series populares, películas de acción y series de comedia. Las secciones **Películas** y **Series** incluyen carruseles por género y acotan la búsqueda por título. Usa las flechas de cada carrusel para ver más pósteres. Selecciona un póster para abrir la ficha y pulsa **Volver al catálogo** para regresar al mismo carrusel o a los resultados de búsqueda.

Al estrechar la ventana, el menú lateral se reduce a iconos, las tarjetas se reducen y la ficha coloca el póster encima de la información. Los carruseles conservan el desplazamiento horizontal y la ficha se puede recorrer verticalmente.

**Solicitudes** muestra primero las búsquedas pendientes y después las descargas activas de aMule. La tabla de descargas incluye tamaño, progreso, velocidad, fuentes y estado. Los errores aparecen en rojo, las tareas pendientes en ámbar y las activas en verde. La cola se consulta cada minuto mientras la página está abierta. Pulsa **Actualizar** para consultarla en ese momento. Las búsquedas resueltas y las descargas completadas se retiran de la vista. Si borras un archivo de la biblioteca, puedes volver a solicitarlo cuando ya no haya una descarga activa.

Si aMule indica que todas las fuentes conocidas de una descarga están bloqueadas por ID baja en ambos extremos, MuleHub lo muestra en **Solicitudes** y evita recomendar ese archivo de nuevo durante cinco minutos. aMule solo proporciona este estado para fuentes de archivos en cola.

Con el modo automático, si una descarga solicitada por MuleHub sigue sin fuentes durante un minuto y aMule confirma que no ha recibido ningún byte, MuleHub la cancela antes de buscar una alternativa. Esta comprobación también cubre las descargas de MuleHub que aMule conserva al reiniciar. Si no encuentra otra, la solicitud queda como **Sin resultados**. Para otros bloqueos, MuleHub espera a que aMule acepte un reemplazo antes de cancelar el archivo anterior. Los archivos completados se conservan.

## Biblioteca local

En **Ajustes → General**, configura por separado **Carpeta de películas** y **Carpeta de series** con **Examinar…**. En **Ajustes → Escaneo de la biblioteca** puedes consultar los archivos detectados y pulsar **Escanear** después de añadir archivos manualmente. Si tenías una única ruta guardada, MuleHub seguirá mostrándola en la biblioteca hasta que configures las nuevas carpetas. Solo las nuevas carpetas sirven como destinos automáticos.

MuleHub deduce títulos, años y episodios a partir de los nombres. Por ejemplo, reconoce `Películas/Alien (1979).mkv`, `Series/Friends/Friends.S01E02.mkv` y `Series/Friends/Temporada 1/02 - El del sonograma.mkv`. Los episodios se agrupan por serie y temporada. **Por revisar** reúne archivos de vídeo cuyo título o episodio no se ha podido deducir. La carpeta se guarda entre sesiones. El escaneo lee los nombres y los mantiene en el equipo, sin subir archivos a TMDB ni modificar la biblioteca.

El catálogo y las fichas muestran **Descargada** si una película coincide con un archivo local por título y, cuando se conoce en ambos lados, por año. Una serie local figura como **Completa** si tienes todos sus episodios emitidos en temporadas regulares, o **Incompleta** si falta alguno. Los especiales, episodios futuros y episodios sin fecha de emisión quedan fuera del cálculo. Para una serie local que todavía aparece como **Sin comprobar**, selecciona su nombre en **Biblioteca** y pulsa **Comprobar serie** para consultar su título en TMDB.

En **Biblioteca**, usa el selector **Películas / Series** para ver los títulos locales. Los totales de ambos tipos aparecen encima de los pósteres. En Series se incluyen tanto las completas como las que tienen algún episodio. El buscador filtra la selección actual.

## Organización para Plex

Cuando envías una película o un episodio desde MuleHub al aMule de este equipo, la aplicación recuerda la selección entre sesiones. Mientras MuleHub está abierto, consulta aMule y mueve los archivos que confirma como finalizados al destino correspondiente. El año se incluye cuando TMDB lo proporciona:

- Películas: `Alien (1979)/Alien (1979) [1080p].mkv`.
- Series: `Friends (1994)/Season 01/Friends (1994) - S01E02 [720p].mkv`.

Si el nombre de origen incluye una resolución reconocible, MuleHub la añade entre corchetes. La ficha de la película o del episodio muestra las resoluciones disponibles en la biblioteca, incluidas las de archivos incorporados manualmente con esa etiqueta.

El seguimiento se aplica a solicitudes nuevas hechas desde MuleHub. MuleHub conserva el archivo de origen si falta el destino, no puede identificar la descarga finalizada o ya existe un archivo con ese nombre. Los errores aparecen en **Solicitudes**.

Al iniciar, MuleHub revisa aMule y escanea la biblioteca en paralelo. **Solicitudes → Descargas** muestra los archivos que se están moviendo, el progreso de copia y el tiempo restante estimado cuando hay datos suficientes. Después de cada traslado, MuleHub incorpora el archivo nuevo al índice y actualiza las marcas de películas, series y episodios. El botón **Escanear** permite revisar todas las carpetas y solicitar una comprobación inmediata de aMule.

Los vídeos descargados directamente en aMule aparecen como **Completa · Sin asignar** mientras aMule los conserve en su lista de descargas. Selecciona uno y pulsa **Escanear fichero** para buscar su título en TMDB. Si eliges una serie, confirma temporada y episodio. MuleHub renombra el archivo y lo mueve a la carpeta de películas o de series configurada en Ajustes.

Los fallos de acceso y traslado se registran en `%LOCALAPPDATA%\MuleHub\mulehub.log`. Si MuleHub no puede escribir en esa carpeta, envía el diagnóstico a la terminal desde la que se inició.

La ficha de película reúne la imagen panorámica, el póster, el resumen, el reparto y las recomendaciones, según los datos disponibles en TMDB. Desde la cabecera puedes buscar el archivo en aMule y abrir el tráiler en el navegador cuando esté disponible.

La ficha de serie muestra la panorámica, el póster y el resumen. Abre una temporada para consultar sus episodios, ordenados de más reciente a más antiguo. Cada episodio incluye la fecha, la sinopsis y una imagen cuando TMDB proporciona esos datos. Pulsa **Buscar en aMule** en el episodio que te interese.

El modo `global` usa eD2k y `kad` usa Kad. El modo `all` requiere que el núcleo admita la búsqueda combinada.

MuleHub busca usando los títulos traducido y original cuando se distinguen. Para una película con año conocido, comprueba el año en los nombres de archivo aunque amplíe la consulta al título. Para una serie, busca primero por título y episodio. Si hace falta, prueba la grafía `1x02` por separado y después amplía la consulta al título. Reconoce formatos como `T01C02` y `Temporada 1 Episodio 2`, incluso si hay un año o una etiqueta de idioma entre el título y el episodio. También comprueba los nombres alternativos agrupados por aMule.

Prioriza el idioma preferido, la presencia de fuentes completas y la resolución. En descargas automáticas y reemplazos exige una etiqueta del idioma elegido y usa español si el ajuste está vacío. El idioma y la resolución se estiman a partir del nombre.

Con la descarga automática desactivada, la búsqueda también se realiza en segundo plano. En **Solicitudes**, selecciona la búsqueda y pulsa **Revisar resultados** para comparar hasta cinco candidatos antes de confirmar. Para pasar directamente a la descarga, activa **Descargar el mejor resultado sin confirmación** en **Ajustes**. Las peticiones de búsqueda duran solo durante la sesión. Al desactivar el ajuste, las solicitudes automáticas pendientes quedan en pausa. aMule conserva por separado las descargas que ya recibió.

Con el modo automático disponible puedes usar **Solicitar serie completa** desde la cabecera de una serie o **Solicitar temporada** junto a una temporada. MuleHub busca los episodios emitidos, omite los que ya detecta en la biblioteca y evita solicitudes duplicadas. Las series completas abarcan las temporadas regulares. En **Solicitudes** puedes ver qué episodios están pendientes, cuáles se enviaron a aMule y cuáles no devolvieron resultados. aMule gestiona la transferencia.

## Créditos

This product uses the TMDB API but is not endorsed or certified by TMDB.

Logotipo de TMDB por Travis Bell, obtenido de [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Tmdb.new.logo.svg) bajo [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
