// HCH_recorte_automatico.jsx
// Recorte automatico de fotos de pacientes
// Procesa TODAS las fotos abiertas en Photoshop: detecta la vista, endereza y recorta.
// Los cambios quedan en los documentos abiertos (no guarda nada). Cada foto queda
// como un solo paso en el Historial, asi se puede deshacer con Ctrl/Cmd+Z.
#target photoshop
app.bringToFront();

(function () {
    var t0 = new Date().getTime();
    var ANALISIS_PX = 1600;   // ancho de la copia que se analiza

    var esWin = $.os.indexOf("Windows") !== -1;
    var carpeta = File($.fileName).parent;
    var exe = esWin ? File(carpeta + "/RecorteFotos/win/recorte.exe")
                    : File(carpeta + "/RecorteFotos/mac/recorte");
    if (!exe.exists) {
        alert("No encuentro el programa de analisis:\n" + exe.fsName +
              "\n\nLa carpeta RecorteFotos tiene que estar junto a este script.");
        return;
    }
    if (app.documents.length === 0) { alert("No hay fotos abiertas."); return; }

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
        } catch (e) { orig = null; }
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
        app.system(cmd);
        if (!salida.exists) return null;
        salida.encoding = "UTF-8"; salida.open("r"); var txt = salida.read(); salida.close();
        var r = eval("(" + txt + ")");
        return (r instanceof Array) ? r : [r];
    }
    var res = analizar(entradas);
    if (!res) {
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
        app.activeDocument = doc;
        try {
            RECORTE_DOC = doc; RECORTE_RES = r;
            doc.suspendHistory("Recorte automatico (" + r.vista + ")", "aplicar(RECORTE_DOC, RECORTE_RES)");
            resumen.push(doc.name + ": " + r.vista + ", giro " + (Math.round(r.giro * 10) / 10) + "°");
        } catch (e) {
            errores.push(doc.name + ": " + e);
        }
    }
    for (i = 0; i < entradas.length; i++) if (entradas[i].name.indexOf("foto_") === 0) entradas[i].remove();
    restaurar();

    var msg = "Fotos procesadas: " + resumen.length + " de " + docs.length + "\n\n" + resumen.join("\n");
    if (errores.length) msg += "\n\nNo se pudieron procesar:\n" + errores.join("\n");
    msg += "\n\nTiempo: " + Math.round((new Date().getTime() - t0) / 1000) + " s";
    msg += "\n\nRevisalas y guardalas. Para deshacer una: Ctrl/Cmd+Z en esa foto.";
    alert(msg);

    function restaurar() {
        app.preferences.rulerUnits = unidades;
        app.displayDialogs = dialogos;
    }
})();

var RECORTE_DOC, RECORTE_RES;
function aplicar(doc, r) {
    var W0 = doc.width.as("px");
    var f = W0 / r.ancho;                       // escala analisis -> original
    if (Math.abs(r.giro) > 0.05) {
        if (r.fondo) {                          // las esquinas nuevas, del color del fondo
            var c = new SolidColor();
            c.rgb.red = r.fondo[0]; c.rgb.green = r.fondo[1]; c.rgb.blue = r.fondo[2];
            app.backgroundColor = c;
        }
        doc.rotateCanvas(r.giro);               // positivo = horario
    }
    // Ajuste fino por redondeo del tamano del lienzo de Photoshop
    var fx = doc.width.as("px") / (r.ancho_rotado * f);
    var fy = doc.height.as("px") / (r.alto_rotado * f);
    var b = r.recorte;
    var l = Math.max(0, b[0] * f * fx), t = Math.max(0, b[1] * f * fy);
    var rr = Math.min(doc.width.as("px"), b[2] * f * fx), bb = Math.min(doc.height.as("px"), b[3] * f * fy);
    doc.crop([UnitValue(Math.round(l), "px"), UnitValue(Math.round(t), "px"),
              UnitValue(Math.round(rr), "px"), UnitValue(Math.round(bb), "px")]);
}
