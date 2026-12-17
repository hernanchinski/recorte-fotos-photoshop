// HCH_recorte_automatico.jsx
// Recorte automatico de fotos de pacientes
// Procesa TODAS las fotos abiertas en Photoshop: detecta la vista, endereza y recorta.
// Los cambios quedan en los documentos abiertos (no guarda nada). Cada foto queda
// como un solo paso en el Historial, asi se puede deshacer con Ctrl/Cmd+Z.
// (2026-12-14: muestra una barra de progreso mientras trabaja.)
#target photoshop
app.bringToFront();

HCHConBarra("Recorte automatico", function () {
    var t0 = new Date().getTime();
    var ANALISIS_PX = 1600;   // ancho de la copia que se analiza

    function leer(f) {
        if (!f.exists) return "";
        f.open("r"); var t = f.read(); f.close(); return t;
    }
    function copiarCarpeta(origen, destino) {
        if (!destino.exists && !destino.create()) return false;
        var items = origen.getFiles();
        for (var k = 0; k < items.length; k++) {
            var it = items[k];
            if (it instanceof Folder) {
                if (!copiarCarpeta(it, Folder(destino + "/" + it.name))) return false;
            } else if (it.name !== "version.txt" && !it.copy(destino + "/" + it.name)) return false;
        }
        return true;
    }
    function copiaLocal(base) {
        try {
            var origen = Folder(base + "/RecorteFotos/win");
            var raiz = Folder(Folder.userData + "/HCH_RecorteFotos");
            var dest = Folder(raiz + "/win");
            var vOrigen = leer(File(origen + "/version.txt"));
            var exeLocal = File(dest + "/recorte.exe");
            if (!vOrigen) return null;   // sin version no se copia: usa el de la carpeta
            if (!exeLocal.exists || leer(File(dest + "/version.txt")) !== vOrigen) {
                var marca = File(dest + "/version.txt");
                if (marca.exists) marca.remove();
                if (!raiz.exists) raiz.create();
                if (!copiarCarpeta(origen, dest)) return null;
                File(origen + "/version.txt").copy(dest + "/version.txt");   // al final: copia completa
            }
            var aj = File(base + "/RecorteFotos/ajustes.json");
            if (aj.exists) aj.copy(raiz + "/ajustes.json");
            // criterio de recorte actualizable (archivo de texto chico)
            var lg = File(base + "/RecorteFotos/recorte_logica.py"), lgLocal = File(raiz + "/recorte_logica.py");
            if (lg.exists) lg.copy(lgLocal); else if (lgLocal.exists) lgLocal.remove();
            return exeLocal.exists ? exeLocal : null;
        } catch (e) { return null; }
    }

    var esWin = $.os.indexOf("Windows") !== -1;
    var carpeta = File($.fileName).parent;
    var exe = esWin ? File(carpeta + "/RecorteFotos/win/recorte.exe")
                    : File(carpeta + "/RecorteFotos/mac/recorte");
    if (!exe.exists) {
        alert("No encuentro el programa de analisis:\n" + exe.fsName +
              "\n\nLa carpeta RecorteFotos tiene que estar junto a este script.");
        return;
    }
    // En Windows el programa se copia al disco de la PC (AppData) y se usa esa copia:
    // desde una carpeta de red o de Dropbox tarda mucho o no llega a arrancar.
    // Se vuelve a copiar solo si cambia la version (RecorteFotos/win/version.txt).
    if (esWin) { var local = copiaLocal(carpeta); if (local) exe = local; }
    if (app.documents.length === 0) { alert("No hay fotos abiertas."); return; }

    // Barra de progreso: preparar cada foto + analizar + aplicar en cada foto
    var N = app.documents.length;
    var prog = HCHProgreso("Recorte automatico", 2 * N + 2);
    try {

    var unidades = app.preferences.rulerUnits;
    app.preferences.rulerUnits = Units.PIXELS;
    var dialogos = app.displayDialogs;
    app.displayDialogs = DialogModes.NO;

    var tmp = Folder(Folder.temp + "/recorte_fotos");
    if (!tmp.exists) tmp.create();
    var docs = [], entradas = [], i;
    for (i = 0; i < app.documents.length; i++) docs.push(app.documents[i]);

    // 1) Para cada foto: usar el archivo original si no tiene cambios (rapido);
    //    si no, exportar una copia chica.
    var jpg = new JPEGSaveOptions(); jpg.quality = 10; jpg.embedColorProfile = false;
    function exportar(i) {
        app.activeDocument = docs[i];
        var d = docs[i].duplicate("recorte_tmp", true);
        try {
            if (d.mode !== DocumentMode.RGB) d.changeMode(ChangeMode.RGB);
            if (d.bitsPerChannel !== BitsPerChannelType.EIGHT) d.bitsPerChannel = BitsPerChannelType.EIGHT;
            if (d.width.as("px") > ANALISIS_PX) d.resizeImage(UnitValue(ANALISIS_PX, "px"), null, null, ResampleMethod.BILINEAR);
            var f = File(tmp + "/foto_" + i + ".jpg");
            d.saveAs(f, jpg, true, Extension.LOWERCASE);
            return f;
        } finally {
            d.close(SaveOptions.DONOTSAVECHANGES);
        }
    }
    for (i = 0; i < docs.length; i++) {
        var orig = null;
        try {
            if (docs[i].saved && /\.(jpe?g|png|tiff?)$/i.test(docs[i].fullName.name) && docs[i].fullName.exists)
                orig = docs[i].fullName;
            // En Windows, app.system no pasa bien letras con tilde o enie en la ruta
            // (una carpeta con "anio" con enie llegaba mal y el programa no encontraba la foto).
            // Si la ruta no es ASCII puro, se usa una copia con nombre simple en la carpeta temporal.
            if (orig && /[^\x20-\x7E]/.test(orig.fsName)) {
                var ext = orig.name.replace(/^.*(\.[^\.]+)$/, "$1").toLowerCase();
                var cp = File(tmp + "/copia_" + i + ext);
                if (cp.exists) cp.remove();
                orig = orig.copy(cp) ? cp : null;
            }
        } catch (e) { orig = null; }
        prog.paso(i, "Preparando foto " + (i + 1) + " de " + N + "...");
        entradas.push(orig || exportar(i));
    }

    // 2) Analizar todas juntas (una sola llamada al programa)
    var salida = File(tmp + "/resultado.json");
    var q = function (s) { return '"' + s + '"'; };
    function analizar(lista) {
        if (salida.exists) salida.remove();
        var cmd = q(exe.fsName) + " " + q(salida.fsName);
        for (var k = 0; k < lista.length; k++) cmd += " " + q(lista[k].fsName);
        if (esWin) cmd = '"' + cmd + '"';   // cmd.exe quita el primer y ultimo par de comillas
        else {
            // En Mac el programa tardaba ~25 s: matplotlib le pide a la Mac la lista de
            // fuentes (system_profiler) en cada ejecucion. Se usa una version vacia.
            var sinFuentes = Folder(carpeta + "/RecorteFotos/mac/sinfuentes");
            if (sinFuentes.exists) {
                try { app.system("chmod +x " + q(sinFuentes.fsName + "/system_profiler")); } catch (e) {}
                cmd = "PATH=" + q(sinFuentes.fsName) + ':"$PATH" ' + cmd;
            }
        }
        app.system(cmd);
        if (!salida.exists) return null;
        salida.encoding = "UTF-8"; salida.open("r"); var txt = salida.read(); salida.close();
        var r = eval("(" + txt + ")");
        return (r instanceof Array) ? r : [r];
    }
    prog.paso(N, "Analizando " + (N === 1 ? "la foto" : "las " + N + " fotos") + " (puede tardar unos segundos)...");
    var res = analizar(entradas);
    if (!res) {
        prog.cerrar();
        restaurar();
        alert("El programa de analisis no devolvio resultados.\n" + exe.fsName);
        return;
    }
    // Si alguna foto no coincide con lo que se ve en Photoshop (p. ej. archivo girado), se reanaliza una copia
    var rehacer = [];
    for (i = 0; i < docs.length; i++) {
        var rr = res[i];
        if (!rr || !rr.ok) continue;
        var asp = docs[i].width.as("px") / docs[i].height.as("px");
        if (Math.abs(rr.ancho / rr.alto - asp) > 0.01 && entradas[i].name.indexOf("foto_") !== 0) rehacer.push(i);
    }
    if (rehacer.length) {
        prog.paso(N, "Reanalizando " + rehacer.length + " foto(s) girada(s)...");
        var lista = [];
        for (i = 0; i < rehacer.length; i++) { entradas[rehacer[i]] = exportar(rehacer[i]); lista.push(entradas[rehacer[i]]); }
        var res2 = analizar(lista);
        for (i = 0; i < rehacer.length; i++) res[rehacer[i]] = res2 ? res2[i] : { ok: false, error: "sin resultado" };
    }

    // 3) Aplicar giro y recorte en cada documento
    var resumen = [], errores = [];
    for (i = 0; i < docs.length; i++) {
        var r = res[i], doc = docs[i];
        if (!r || !r.ok) { errores.push(doc.name + ": " + (r ? r.error : "sin resultado")); continue; }
        prog.paso(N + 1 + i, "Enderezando y recortando foto " + (i + 1) + " de " + N + "...");
        app.activeDocument = doc;
        try {
            RECORTE_DOC = doc; RECORTE_RES = r;
            doc.suspendHistory("Recorte automatico (" + r.vista + ")", "aplicar(RECORTE_DOC, RECORTE_RES)");
            // Zoom "Encajar en pantalla" para ver la foto recortada completa
            try { app.runMenuItem(charIDToTypeID("FtOn")); } catch (eZoom) {}
            resumen.push(doc.name + ": " + r.vista + ", giro " + (Math.round(r.giro * 10) / 10) + " grados");
        } catch (e) {
            errores.push(doc.name + ": " + e);
        }
    }
    for (i = 0; i < entradas.length; i++) if (/^(foto|copia)_/.test(entradas[i].name)) entradas[i].remove();
    prog.paso(2 * N + 2, "Listo.");
    prog.cerrar();
    restaurar();

    // Solo avisa si alguna foto no se pudo procesar
    if (errores.length) alert("No se pudieron procesar:\n" + errores.join("\n"));

    } catch (errGeneral) {
        prog.cerrar();
        restaurar();
        alert("Recorte automatico: " + errGeneral + (errGeneral.line ? "\nLinea: " + errGeneral.line : ""));
        return;
    }

    function restaurar() {
        app.preferences.rulerUnits = unidades;
        app.displayDialogs = dialogos;
    }
});

// ---- Barra de progreso ----
// 2026-12-15: usa la barra NATIVA de Photoshop (app.doProgress), que se ve en Mac y
// Windows aunque el script este ocupado. La ventanita flotante (palette) no se dibujaba
// en Photoshop 2027 de Mac; queda solo como plan B si la version no tiene doProgress.
// Si algo falla al dibujarla, el script sigue igual sin barra.
var HCH_EN_DOPROGRESS = false;
function HCHConBarra(titulo, tarea) {
    if (typeof app.doForcedProgress === "function" || typeof app.doProgress === "function") {
        $.global.__hchTarea = tarea;
        $.global.__hchError = null;
        HCH_EN_DOPROGRESS = true;
        try {
            if (typeof app.doForcedProgress === "function") { app.doForcedProgress(titulo, "try { $.global.__hchTarea(); } catch (e) { $.global.__hchError = e; }"); } else { app.doProgress(titulo, "try { $.global.__hchTarea(); } catch (e) { $.global.__hchError = e; }"); }
        } finally {
            HCH_EN_DOPROGRESS = false;
        }
        if ($.global.__hchError) throw $.global.__hchError;
    } else {
        tarea();
    }
}
function HCHProgreso(titulo, total) {
    var w = null, barra = null, texto = null, tot = Math.max(1, total);
    if (!HCH_EN_DOPROGRESS) {
        try {
            w = new Window("palette", titulo);
            w.orientation = "column"; w.alignChildren = "fill"; w.margins = 14; w.spacing = 8;
            texto = w.add("statictext", undefined, "Empezando...");
            texto.characters = 48;
            barra = w.add("progressbar", undefined, 0, tot);
            barra.preferredSize = [380, 14];
            w.show(); w.update();
        } catch (e) { w = null; }
    }
    return {
        paso: function (valor, mensaje) {
            if (HCH_EN_DOPROGRESS) {
                try {
                    if (mensaje) app.changeProgressText(mensaje);
                    if (valor !== null && valor !== undefined) app.updateProgress(Math.min(tot, valor), tot);
                } catch (e0) {}
                return;
            }
            if (!w) return;
            try {
                if (valor !== null && valor !== undefined) barra.value = Math.min(barra.maxvalue, valor);
                if (mensaje) texto.text = mensaje;
                w.update();
            } catch (e) {}
        },
        total: function (t) { tot = Math.max(1, t); if (w) try { barra.maxvalue = tot; } catch (e) {} },
        ocultar: function () { if (w) try { w.hide(); } catch (e) {} },
        mostrar: function () { if (w) try { w.show(); w.update(); } catch (e) {} },
        cerrar: function () { if (w) try { w.close(); } catch (e) {} w = null; }
    };
}

var RECORTE_DOC, RECORTE_RES;
function aplicar(doc, r) {
    // Para que sea rapido: primero se recorta un rectangulo apenas mas grande que el
    // resultado (en la foto sin girar), despues se gira ese pedazo chico y al final
    // se hace el recorte exacto. Girar la foto entera de 33 MP es lo que mas tarda.
    var W0 = doc.width.as("px"), H0 = doc.height.as("px");
    var f = W0 / r.ancho;                       // escala analisis -> original
    var t = r.giro * Math.PI / 180, c = Math.cos(t), s = Math.sin(t);
    var cx = r.ancho / 2, cy = r.alto / 2, cx2 = r.ancho_rotado / 2, cy2 = r.alto_rotado / 2;
    function aOriginal(x, y) {                  // punto del lienzo girado -> foto original (analisis)
        var dx = x - cx2, dy = y - cy2;
        return [c * dx + s * dy + cx, -s * dx + c * dy + cy];
    }
    var b = r.recorte;
    var esq = [aOriginal(b[0], b[1]), aOriginal(b[2], b[1]), aOriginal(b[2], b[3]), aOriginal(b[0], b[3])];
    var mid = aOriginal((b[0] + b[2]) / 2, (b[1] + b[3]) / 2);
    var x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
    for (var k = 0; k < 4; k++) {
        x0 = Math.min(x0, esq[k][0]); y0 = Math.min(y0, esq[k][1]);
        x1 = Math.max(x1, esq[k][0]); y1 = Math.max(y1, esq[k][1]);
    }
    var L = Math.max(0, Math.floor(x0 * f) - 4), T = Math.max(0, Math.floor(y0 * f) - 4);
    var R = Math.min(W0, Math.ceil(x1 * f) + 4), B = Math.min(H0, Math.ceil(y1 * f) + 4);
    doc.crop([UnitValue(L, "px"), UnitValue(T, "px"), UnitValue(R, "px"), UnitValue(B, "px")]);
    var pw = doc.width.as("px"), ph = doc.height.as("px");
    // centro del recorte final respecto del centro del pedazo
    var vx = mid[0] * f - (L + pw / 2), vy = mid[1] * f - (T + ph / 2);
    if (Math.abs(r.giro) > 0.05) {
        if (r.fondo) {                          // las esquinas nuevas, del color del fondo
            var col = new SolidColor();
            col.rgb.red = r.fondo[0]; col.rgb.green = r.fondo[1]; col.rgb.blue = r.fondo[2];
            app.backgroundColor = col;
        }
        doc.rotateCanvas(r.giro);               // positivo = horario
    }
    var Wd = doc.width.as("px"), Hd = doc.height.as("px");
    var mx = Wd / 2 + (c * vx - s * vy), my = Hd / 2 + (s * vx + c * vy);
    var w = (b[2] - b[0]) * f, h = (b[3] - b[1]) * f;
    var l = Math.max(0, mx - w / 2), tp = Math.max(0, my - h / 2);
    var rr = Math.min(Wd, mx + w / 2), bb = Math.min(Hd, my + h / 2);
    doc.crop([UnitValue(Math.round(l), "px"), UnitValue(Math.round(tp), "px"),
              UnitValue(Math.round(rr), "px"), UnitValue(Math.round(bb), "px")]);
}
