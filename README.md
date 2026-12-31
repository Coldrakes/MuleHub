# MuleHub

Aplicación de escritorio para Windows que consulta películas y series en TMDB y envía el archivo elegido a la cola de descargas de aMule.

## Puesta en marcha

En Windows x64, abre el instalador de MuleHub publicado en [GitHub Releases](https://github.com/Coldrakes/MuleHub/releases). El instalador solicita permisos de administrador al iniciarse y propone `Archivos de programa\MuleHub`. Puedes elegir otra carpeta durante la instalación. Si no detecta aMule, ofrece instalar la versión oficial con la API y la interfaz web.

La opción **Configurar automáticamente la conexión local con aMule** está activada por defecto. Si todavía no hay una contraseña de administrador de **amuleapi**, el instalador te pide que la elijas y la guarda en el Administrador de credenciales de Windows. Habilita las conexiones externas y el inicio de **amuleapi** en `127.0.0.1`, y comprueba la conexión. Si aMule muestra su asistente inicial, complétalo para configurar las redes eD2k o Kad. En **Ajustes → Conexiones** puedes probar TMDB y aMule y abrir la interfaz web de aMule.

Para una instalación existente, MuleHub usa la contraseña del Administrador de credenciales de Windows. Si falta o aMule la rechaza, el instalador te pide la contraseña actual y la guarda tras comprobarla. Cuando aMule está abierto y requiere cambios, el instalador te permite cerrarlo y reintentar. Las instalaciones silenciosas solo usan las credenciales ya guardadas. Las configuraciones portables y las conexiones remotas se ajustan manualmente.

Al abrir MuleHub con una conexión local, se inicia aMule minimizado si está instalado y su núcleo aún no está en marcha.

En PowerShell, desde la raíz del proyecto y con Python 3.10 o posterior:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

1. Obtén el **token de lectura de la API** en la configuración de tu cuenta de [TMDB](https://developer.themoviedb.org/docs/authentication-application).
2. Usa [aMule 3.1.0 o posterior con amuleapi](https://amule-org.github.io/docs/manual/interfaces/amuleapi). Activa las conexiones externas y configura el acceso del servicio al núcleo de aMule. Define una contraseña de administrador para el servicio web e inicia aMule y amuleapi. Conecta aMule a eD2k o Kad antes de buscar.
3. En MuleHub, abre **Ajustes**, introduce el token de lectura y la contraseña de administrador de **amuleapi**, y pulsa **Guardar**. La URL local predeterminada es `http://127.0.0.1:4713`. Para una instalación remota, indica la URL HTTPS del servicio.

## Descubrir

Usa el selector de películas y series para cambiar los carruseles. El botón **Filtros** abre un panel lateral con opciones de género, año, idioma, país, valoración y ordenación. Las búsquedas y filtros cargan suficientes resultados para llenar la cuadrícula cuando los hay y solicitan más al acercarte al final. Cuando hay texto de búsqueda, los filtros se aplican sobre las páginas devueltas por TMDB y la ordenación abarca los resultados ya cargados.

En la ficha de una película, **Saga** aparece cuando TMDB incluye una colección en sus metadatos. Al pulsar su nombre, MuleHub carga las películas de esa colección y muestra el listado dentro de la aplicación.

## Ajustes

En **Ajustes** puedes guardar la URL, la red de aMule, el idioma y la resolución preferidos y el modo de descarga. Windows conserva los ajustes por usuario y el Administrador de credenciales guarda el token de TMDB y la contraseña de amuleapi. Para quitar una credencial guardada, borra su campo y pulsa **Guardar**.

Cuando un campo está vacío, MuleHub usa `TMDB_READ_TOKEN`, `AMULE_PASSWORD` o `AMULE_URL` del entorno, si están definidas. Los valores del entorno se usan durante la sesión.

## Actualizaciones

Desde **Abrir versiones en GitHub** también puedes consultar las publicaciones en el navegador.

En **Ajustes → Actualizaciones**, selecciona **Beta** para recibir betas, candidatas a versión estable y versiones estables, o **Estable** para ver solo las estables. MuleHub también comprueba en segundo plano al abrirse y muestra un aviso cuando encuentra un instalador más reciente. Puedes leer las novedades y abrir la descarga oficial en tu navegador. Ejecuta el instalador para actualizar MuleHub. Los datos de usuario y las credenciales se guardan fuera del directorio del programa. La instalación de aMule existente se gestiona por separado.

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

**Solicitudes** contiene tres tablas con desplazamiento independiente: **Búsquedas**, **Descargas** y **Traslados a la biblioteca**. Arrastra los separadores para dar más espacio a una tabla. Las descargas de aMule muestran tamaño, progreso, velocidad, fuentes y estado. Los errores aparecen en rojo, las tareas pendientes en ámbar y las activas en verde. La cola se consulta cada minuto. Pulsa **Actualizar** para consultarla en ese momento. Al completarse una descarga local, su fila pasa a **Traslados a la biblioteca** si queda por asignar o mover.

Si aMule indica que todas las fuentes conocidas de una descarga están bloqueadas por ID baja en ambos extremos, MuleHub lo muestra en **Solicitudes** y evita recomendar ese archivo de nuevo durante cinco minutos. aMule solo proporciona este estado para fuentes de archivos en cola.

MuleHub retira de aMule las búsquedas que crea cuando no encuentra ningún resultado compatible o cuando detecta que la descarga asociada ha terminado. Las búsquedas abiertas directamente en aMule y los resultados pendientes de revisar en MuleHub se conservan.

- [ ] Verificar la retirada de pestañas y medir la memoria de aMule antes y después con un lote representativo.

Con el modo automático, si una descarga solicitada por MuleHub sigue sin fuentes durante un minuto y aMule confirma que no ha recibido ningún byte, MuleHub la cancela antes de buscar una alternativa. Esta comprobación también cubre las descargas de MuleHub que aMule conserva al reiniciar. Si no encuentra otra, la solicitud queda como **Sin resultados**. Para otros bloqueos, MuleHub espera a que aMule acepte un reemplazo antes de cancelar el archivo anterior. Los archivos completados se conservan.

## Biblioteca local

En **Ajustes → Biblioteca**, configura por separado **Carpeta de películas** y **Carpeta de series** con **Examinar…**. Puedes comprobar el acceso a cada carpeta antes de guardar. **Escanear cambios** comprueba la fecha de modificación de las carpetas y reutiliza las entradas de las que siguen igual. Usa **Escaneo completo** para volver a enumerar todos los archivos, por ejemplo si el servidor de red no actualiza la fecha de sus carpetas. Si tenías una única ruta guardada, MuleHub seguirá mostrándola en la biblioteca hasta que configures las nuevas carpetas. Solo las nuevas carpetas sirven como destinos automáticos.

MuleHub deduce títulos, años y episodios a partir de los nombres. Por ejemplo, reconoce `Películas/Alien (1979).mkv`, `Series/Friends/Friends.S01E02.mkv` y `Series/Friends/Temporada 1/02 - El del sonograma.mkv`. Los episodios se agrupan por serie y temporada. **Por revisar** reúne archivos de vídeo cuyo título o episodio no se ha podido deducir. La carpeta se guarda entre sesiones. El escaneo lee los nombres y los mantiene en el equipo, sin subir archivos a TMDB ni modificar la biblioteca.

El catálogo muestra **Disponible** si una película coincide con un archivo local por título y, cuando se conoce en ambos lados, por año. Una serie local figura como **Completa** si tienes todos sus episodios emitidos en temporadas regulares, o **Incompleta** si falta alguno. Los especiales, episodios futuros y episodios sin fecha de emisión quedan fuera del cálculo. Para consultar en TMDB una serie local que todavía aparece como **Sin comprobar**, selecciona su nombre en **Ajustes → Biblioteca** y pulsa **Comprobar serie**.

En el menú lateral, **Películas** y **Series** muestran los títulos disponibles en la biblioteca local, ordenados por título de forma predeterminada. El total de la sección activa aparece encima de los pósteres. En **Series** se incluyen las completas y las que tienen algún episodio. El buscador filtra los títulos locales de la sección activa. En **Descubrir** puedes explorar el catálogo de TMDB.

El botón **Filtros** también está disponible en **Películas** y **Series**. Los filtros y la ordenación se aplican al catálogo local de cada sección y utilizan los metadatos de la biblioteca.

MuleHub guarda el índice en `library-index.json` dentro de su carpeta de datos local. Al arrancar, reutiliza el índice si coincide con las carpetas configuradas y comprueba en segundo plano si hay cambios. El índice se actualiza al terminar el escaneo y al incorporar archivos.

Para los títulos de la biblioteca identificados en TMDB, MuleHub guarda la ficha, la carátula y el fondo en una subcarpeta `.mulehub` junto a los archivos. Los episodios se guardan en archivos por temporada al abrirla o al comprobar en segundo plano si la serie está completa. La última temporada de una serie en emisión se vuelve a consultar cuando su copia lleva al menos 24 horas guardada. Si falla la conexión, MuleHub usa los datos locales disponibles. Los metadatos de versiones anteriores se pueden seguir leyendo.

Si una subcarpeta queda inaccesible durante un escaneo, MuleHub conserva sus entradas registradas y actualiza las subcarpetas que sí pudo revisar. **Ajustes → Biblioteca** muestra las rutas con acceso incompleto, el progreso del escaneo y el resultado de la última pasada.

Al iniciar con un índice existente, MuleHub carga primero la biblioteca guardada, incluidos los metadatos y pósteres accesibles en las carpetas configuradas. Después inicia el escaneo por cambios en segundo plano. Si todavía no hay un índice, realiza el primer escaneo al arrancar. Mientras la aplicación esté abierta, vuelve a escanear los cambios cada seis horas.

Al incorporar una descarga solicitada o asignada manualmente, MuleHub usa el identificador de TMDB asociado a esa solicitud para guardar los metadatos tras el traslado.

## Organización para Plex

Cuando envías una película o un episodio desde MuleHub al aMule de este equipo, la aplicación recuerda la selección entre sesiones. Mientras MuleHub está abierto, consulta aMule y mueve los archivos que confirma como finalizados al destino correspondiente. El año se incluye cuando TMDB lo proporciona:

- Películas: `Alien (1979)/Alien (1979) [1080p].mkv`.
- Series: `Friends (1994)/Season 01/Friends (1994) - S01E02 [720p].mkv`.

Si el nombre de origen incluye una resolución reconocible, MuleHub la añade entre corchetes. La ficha de la película o del episodio muestra las resoluciones disponibles en la biblioteca, incluidas las de archivos incorporados manualmente con esa etiqueta.

El seguimiento se aplica a solicitudes nuevas hechas desde MuleHub. MuleHub conserva el archivo de origen si falta el destino, no puede identificar la descarga finalizada o ya existe un archivo con ese nombre. Los errores aparecen en **Solicitudes**.

Al iniciar, MuleHub revisa aMule en segundo plano. **Solicitudes → Traslados a la biblioteca** muestra los archivos pendientes, el progreso de copia y el tiempo restante estimado cuando hay datos suficientes. Después de cada traslado, MuleHub incorpora el archivo nuevo al índice y actualiza las marcas de películas, series y episodios.

Los vídeos sin identificar de la carpeta de descargas completadas del aMule local aparecen como **Falta referencia** en **Traslados a la biblioteca**, aunque ya no estén en la cola de aMule. Selecciona uno y pulsa **Asignar película o episodio** para buscar su título en TMDB. Si eliges una serie, indica temporada y episodio. MuleHub renombra el archivo, lo mueve a la carpeta configurada en Ajustes y añade la referencia de TMDB a la biblioteca.

MuleHub reinicia dos registros al arrancar en `%LOCALAPPDATA%\MuleHub`. Ambos contienen solo los eventos de la sesión más reciente.

- `mulehub.log` registra errores de la aplicación con información técnica.
- `mulehub-solicitudes.log` registra búsquedas manuales y automáticas, resultados, cambios de estado de las descargas, sustituciones y traslados a la biblioteca. Los avances observados al actualizar Solicitudes se agrupan en tramos de 5 puntos porcentuales.

Los registros omiten credenciales, URLs y rutas de los archivos multimedia. Si MuleHub no puede escribir en esa carpeta, envía el diagnóstico a la terminal desde la que se inició.

El registro de solicitudes incluye el tiempo y el número de resultados de cada variante de búsqueda de aMule.

Activa **Ajustes → Descargas → Guardar resultados de búsquedas** para crear `mulehub-resultados-busqueda.log` en la misma carpeta. El registro opcional guarda cada consulta manual, automática o de sustitución, sus resultados, el orden de los candidatos y el archivo elegido. Cada línea es un objeto JSON y un identificador común enlaza los eventos de una búsqueda. Se puede abrir desde **Ajustes → Diagnóstico**. Incluye nombres de archivo para depuración y se renueva en la primera búsqueda registrada de cada sesión.

Para ejecutar las pruebas de regresión desde el entorno virtual:

```powershell
python -m unittest discover -s tests -v
```

La ficha de película reúne la imagen panorámica, el póster, el resumen, el reparto y las recomendaciones, según los datos disponibles en TMDB. Desde la cabecera puedes buscar el archivo en aMule. En las fichas de películas y series, **Ver tráiler** abre el reproductor de YouTube dentro de MuleHub y empieza a reproducir el vídeo. Haz clic fuera del panel o pulsa **Esc** para cerrarlo.

En una película de la biblioteca, **Ver película** abre el archivo en el panel de reproducción integrado de MuleHub. Mueve el ratón sobre el vídeo para mostrar la barra de progreso, la pausa, el volumen y los selectores de audio y subtítulos. La barra se oculta tras unos segundos de inactividad mientras el vídeo se reproduce. Si hay varias copias, el reproductor ofrece un selector y empieza por la resolución preferida, si está disponible. Haz clic fuera del panel o pulsa **Esc** para cerrarlo.

En las fichas de series, **Reproducir capítulo** abre en el mismo reproductor el episodio que tengas en la biblioteca. El botón **Pantalla completa** amplía el vídeo a toda la pantalla. Pulsa **Esc** para volver al panel.

La ficha de serie muestra la panorámica, el póster y el resumen. Abre una temporada para consultar sus episodios, ordenados de más reciente a más antiguo. Cada episodio incluye la fecha, la sinopsis y una imagen cuando TMDB proporciona esos datos. Pulsa **Buscar en aMule** en el episodio que te interese.

El modo `global` usa eD2k y `kad` usa Kad. El modo `all` requiere que el núcleo admita la búsqueda combinada.
MuleHub prueba los títulos traducido y original. Para películas, busca primero por título y después añade el año si hace falta. Para episodios, busca por formatos como `S02E04` y `2x04` y amplía la consulta sin perder la comprobación del episodio exacto. Si en `global` no encuentra una alternativa adecuada con fuentes completas, prueba el modo combinado. Si el núcleo rechaza ese modo, intenta Kad por separado. Los filtros de selección se aplican a todos los resultados.

MuleHub busca usando los títulos traducido y original cuando se distinguen. Para una película con año conocido, comprueba el año en los nombres de archivo aunque amplíe la consulta al título. Para una serie, busca primero por título y episodio. Si hace falta, prueba la grafía `1x02` por separado y después amplía la consulta al título. Reconoce formatos como `T01C02` y `Temporada 1 Episodio 2`, incluso si hay un año o una etiqueta de idioma entre el título y el episodio. También comprueba los nombres alternativos agrupados por aMule.

Prioriza el idioma preferido, la presencia de fuentes completas y la resolución. En descargas automáticas y reemplazos exige una etiqueta del idioma elegido y usa español si el ajuste está vacío. El idioma y la resolución se estiman a partir del nombre.

Con la descarga automática desactivada, la búsqueda también se realiza en segundo plano. En **Solicitudes**, selecciona la búsqueda y pulsa **Revisar resultados** para comparar los candidatos antes de confirmar. Para pasar directamente a la descarga, activa **Descargar el mejor resultado sin confirmación** en **Ajustes**.

MuleHub guarda las solicitudes pendientes en `pending-requests.sqlite3`, dentro de su carpeta de datos. Al volver a abrirlo, continúa las solicitudes automáticas si la descarga automática está activada y vuelve a buscar los candidatos de las manuales pendientes, que siguen requiriendo confirmación. Las búsquedas canceladas se retiran y la cola de aMule se comprueba antes de añadir otro archivo.

Con el modo automático disponible puedes usar **Solicitar serie completa** desde la cabecera de una serie o **Solicitar temporada** junto a una temporada. MuleHub busca los episodios emitidos, omite los que ya detecta en la biblioteca y evita solicitudes duplicadas. Las series completas abarcan las temporadas regulares. En **Solicitudes** puedes ver qué episodios están pendientes, cuáles se enviaron a aMule y cuáles no devolvieron resultados. aMule gestiona la transferencia.

## Créditos

This product uses the TMDB API but is not endorsed or certified by TMDB.

Logotipo de TMDB por Travis Bell, obtenido de [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Tmdb.new.logo.svg) bajo [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
