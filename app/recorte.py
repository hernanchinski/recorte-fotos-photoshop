"""Analiza una foto de paciente y calcula rotacion + recorte.

Uso: recorte <entrada.jpg> <salida.json>
La salida dice el tipo de vista, el angulo (grados, positivo = horario, como
Photoshop) y el rectangulo de recorte en coordenadas de la imagen YA rotada
con el lienzo expandido (igual que Imagen > Rotacion de imagen en Photoshop).
"""
import sys, os, json, math, traceback
import numpy as np
import cv2
# mediapipe importa matplotlib (solo para dibujar) y no se usa: se reemplaza por un
# modulo vacio para no incluirlo en el programa (menos archivos, arranque mas rapido).
import types
class _Vacio(types.ModuleType):
    def __getattr__(self, n):
        if n.startswith("__"): raise AttributeError(n)
        return _Vacio(n)
for _n in ("matplotlib", "matplotlib.pyplot"):
    sys.modules.setdefault(_n, _Vacio(_n))
import mediapipe as mp
from mediapipe.tasks.python import vision, BaseOptions

VERSION = "1.3.2"

def base_dir():
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))

def exe_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

# Ajustes por defecto (se pueden cambiar en ajustes.json junto al programa)
DEFAULTS = {
    # Encuadre: posicion de los ojos y menton como fraccion de la altura del recorte
    "frente":   {"ojos": 0.489, "menton": 0.935, "ancho_alto": 0.823},
    "tres_cuartos": {"ojos": 0.473, "menton": 0.909, "ancho_alto": 0.827, "nariz_x": 0.756},
    "superior": {"ojos": 0.612, "menton": 0.954, "ancho_alto": 0.765},
    "perfil":   {"ojos": 0.491, "menton": 0.879, "nariz_x": 0.825, "oreja_ojo_alto": 0.307, "ancho_alto": 0.785,
                  # Inclinacion de la linea tragus -> ojo con la cabeza en plano de Frankfort.
                  # Mas negativo = deja el menton mas arriba.
                  "angulo_objetivo": -10.0, "giro_maximo": 15.0,
                  # Espacio minimo detras del tragus, en distancias tragus-ojo (asistentes: mediana 0.49; Hernan: ~1 cm libre detras de la oreja)
                  "espacio_atras": 0.47},
    "basal":    {"margen_oreja": 0.025, "alto_ancho": 0.95},
    "giro_maximo_frente": 10.0,
}

def load_settings():
    s = json.loads(json.dumps(DEFAULTS))
    p = os.path.join(exe_dir(), "ajustes.json")
    if not os.path.exists(p):
        p = os.path.join(os.path.dirname(exe_dir()), "ajustes.json")
    if os.path.exists(p):
        try:
            u = json.load(open(p, encoding="utf-8"))
            for k, v in u.items():
                if isinstance(v, dict) and isinstance(s.get(k), dict):
                    s[k].update(v)
                else:
                    s[k] = v
        except Exception:
            pass
    return s

# ---------------------------------------------------------------- modelos
_lm = None
_fd = None
def landmarker():
    global _lm
    if _lm is None:
        _lm = vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=os.path.join(base_dir(), "models", "face_landmarker.task")),
            output_facial_transformation_matrixes=True,
            min_face_detection_confidence=0.3, min_face_presence_confidence=0.3, num_faces=1))
    return _lm

def detector():
    global _fd
    if _fd is None:
        _fd = vision.FaceDetector.create_from_options(vision.FaceDetectorOptions(
            base_options=BaseOptions(model_asset_path=os.path.join(base_dir(), "models", "face_detector.tflite")),
            min_detection_confidence=0.2))
    return _fd

def mpimg(rgb):
    return mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb))

def face_mesh(rgb):
    r = landmarker().detect(mpimg(rgb))
    if not r.face_landmarks:
        return None
    H, W = rgb.shape[:2]
    L = np.array([(p.x * W, p.y * H) for p in r.face_landmarks[0]])
    M = np.array(r.facial_transformation_matrixes[0])[:3, :3]
    yaw = math.degrees(math.atan2(-M[2, 0], math.hypot(M[0, 0], M[1, 0])))
    pitch = math.degrees(math.atan2(M[2, 1], M[2, 2]))
    return dict(L=L, yaw=yaw, pitch=pitch)

def face_mesh_crop(rgb, box):
    """La malla a veces no encuentra la cara en la vista superior (cabeza muy inclinada).
    Se reintenta sobre un recorte alrededor de la cara que encontro BlazeFace."""
    bx, by, bw, bh = box
    H, W = rgb.shape[:2]
    for s, dy in ((1.3, 0), (1.6, 0), (2.0, 0), (1.1, 0.15), (1.3, 0.15)):
        cx, cy, h = bx + bw / 2, by + bh / 2 + dy * bw, int(s * bw)
        x0, y0 = int(max(0, cx - h / 2)), int(max(0, cy - h / 2))
        c = np.ascontiguousarray(rgb[y0:min(H, y0 + h), x0:min(W, x0 + h)])
        m = face_mesh(c)
        if m is not None and abs(m["yaw"]) <= 50:
            m["L"] = m["L"] + (x0, y0)
            return m
    return None

def parece_superior(kp, box):
    """Sin malla: perfil o superior. En la superior se ven los dos ojos y las dos orejas,
    simetricos respecto de la nariz; en el perfil no."""
    bw = float(box[2]) or 1.0
    ojos = abs(kp[0][0] - kp[1][0]) / bw
    orejas = abs(kp[4][0] - kp[5][0]) / bw
    centro = abs(kp[2][0] - (kp[4][0] + kp[5][0]) / 2) / bw
    return ojos > 0.3 and orejas > 0.65 and centro < 0.15

def _det(rgb):
    r = detector().detect(mpimg(rgb))
    if not r.detections:
        return None
    d = max(r.detections, key=lambda d: d.categories[0].score)
    H, W = rgb.shape[:2]
    b = d.bounding_box
    return np.array([(k.x * W, k.y * H) for k in d.keypoints]), (b.origin_x, b.origin_y, b.width, b.height)

def face_kp(rgb):
    """Puntos de BlazeFace (ojo der, ojo izq, nariz, boca, tragus der, tragus izq),
    promediados con pequenas rotaciones y espejado para mas precision."""
    r = _det(rgb)
    if r is None:
        return None
    k0, (bx, by, bw, bh) = r
    H, W = rgb.shape[:2]
    cx, cy = bx + bw / 2, by + bh / 2
    s = max(bw, bh) * 1.8
    x0, y0 = int(max(0, cx - s / 2)), int(max(0, cy - s / 2))
    x1, y1 = int(min(W, cx + s / 2)), int(min(H, cy + s / 2))
    crop = rgb[y0:y1, x0:x1]
    ks = []
    for ang in (-6, -3, 0, 3, 6):
        for flip in (False, True):
            c = crop[:, ::-1] if flip else crop
            h, w = c.shape[:2]
            M = cv2.getRotationMatrix2D((w / 2, h / 2), ang, 1.0)
            cr = cv2.warpAffine(np.ascontiguousarray(c), M, (w, h), borderMode=cv2.BORDER_REPLICATE)
            rr = _det(cr)
            if rr is None:
                continue
            k = np.c_[rr[0], np.ones(6)] @ cv2.invertAffineTransform(M).T
            if flip:
                k[:, 0] = w - k[:, 0]
                k = k[[1, 0, 2, 3, 5, 4]]
            ks.append(k + (x0, y0))
    if len(ks) < 3:
        return k0
    return np.median(np.array(ks), 0)

# ---------------------------------------------------------------- utilidades
def skin_mask(bgr):
    y = cv2.cvtColor(bgr, cv2.COLOR_BGR2YCrCb)
    s = ((y[..., 1] > 136) & (y[..., 1] < 182) & (y[..., 2] > 80) & (y[..., 2] < 132) & (y[..., 0] > 50)).astype(np.uint8)
    return cv2.morphologyEx(s, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))

def ang_deg(p, q):
    """Angulo de la recta p->q respecto de la horizontal (grados, y hacia abajo)."""
    return math.degrees(math.atan2(q[1] - p[1], q[0] - p[0]))

def box_from(cx, top, w, h):
    return [cx - w / 2, top, cx + w / 2, top + h]

# ---------------------------------------------------------------- vistas
def classify(mesh, kp, superior=False):
    if superior:
        return "superior"
    if mesh is not None and abs(mesh["yaw"]) <= 50:
        y, p = mesh["yaw"], mesh["pitch"]
        L = mesh["L"]
        iod = float(np.hypot(*(L[33] - L[263]))) or 1.0
        nariz_ojos = (L[1][1] - (L[33][1] + L[263][1]) / 2) / iod
        # en la basal la punta nasal queda a la altura de los ojos o por encima
        if nariz_ojos < 0.25 or p < -40:
            return "basal"
        if abs(y) >= 14:
            return "tres_cuartos"
        # superior: cabeza inclinada hacia adelante y menton "acortado" (cerca de la nariz).
        # Solo con la inclinacion se confundia el frente con risa (la risa la aumenta).
        bajo = (L[152][1] - L[1][1]) / iod
        if (p > 9 and bajo < 0.78) or p > 16 or (p > 3 and bajo < 0.62):
            return "superior"
        return "frente"
    if kp is not None:
        return "perfil"
    return None

def eyes_mesh(L):
    if len(L) > 473:
        return L[468], L[473]          # centros de iris
    return L[33], L[263]

def plan_frontal(view, mesh, S, W, H):
    L = mesh["L"]
    a, b = eyes_mesh(L)
    if a[0] > b[0]:
        a, b = b, a
    roll = ang_deg(a, b)                       # >0: ojo derecho de la foto mas bajo
    if view == "superior":
        # en la vista superior los ojos miran hacia abajo: se nivelan las colas de las cejas
        c1, c2 = (L[46] + L[70]) / 2, (L[276] + L[300]) / 2
        if c1[0] > c2[0]:
            c1, c2 = c2, c1
        roll = ang_deg(c1, c2)
    rot = -roll                                # giro horario positivo en Photoshop: corrige
    lim = S["giro_maximo_frente"]
    rot = max(-lim, min(lim, rot))
    eye = (a + b) / 2
    chin = L[152]
    cfg = S[view]
    if view == "tres_cuartos":
        anchor_x = L[1][0]
        fx = cfg["nariz_x"] if mesh["yaw"] > 0 else 1 - cfg["nariz_x"]
    else:
        anchor_x = eye[0]
        fx = 0.5
    pts = dict(eye=eye, chin=chin, anchor=np.array((anchor_x, eye[1])))
    def frame(P):
        e, c, an = P["eye"], P["chin"], P["anchor"]
        h = (c[1] - e[1]) / (cfg["menton"] - cfg["ojos"])
        w = h * cfg["ancho_alto"]
        top = e[1] - cfg["ojos"] * h
        left = an[0] - fx * w
        return [left, top, left + w, top + h]
    return rot, pts, frame, dict(rodado=round(roll, 2), yaw=round(mesh["yaw"], 1))

def plan_superior_kp(kp, S):
    """Vista superior sin malla (poco frecuente): ojos y boca de BlazeFace."""
    a, b = kp[0], kp[1]
    if a[0] > b[0]:
        a, b = b, a
    roll = ang_deg(a, b)
    lim = S["giro_maximo_frente"]
    rot = max(-lim, min(lim, -roll))
    eye = (a + b) / 2
    chin = kp[3] + (kp[3] - eye) * 0.35
    cfg = S["superior"]
    def frame(P):
        e, c = P["eye"], P["chin"]
        h = (c[1] - e[1]) / (cfg["menton"] - cfg["ojos"])
        w = h * cfg["ancho_alto"]
        top = e[1] - cfg["ojos"] * h
        return [e[0] - w / 2, top, e[0] + w / 2, top + h]
    return rot, dict(eye=eye, chin=chin), frame, dict(rodado=round(roll, 2), sin_malla=True)

def plan_profile(kp, S, bgr):
    re, le, nose, mouth, rear, lear = kp
    eye = (re + le) / 2
    right = nose[0] > eye[0]
    ear = rear if abs(rear[0] - nose[0]) > abs(lear[0] - nose[0]) else lear
    dx, dy = eye - ear
    th = math.degrees(math.atan2(dy, abs(dx)))
    cfg = S["perfil"]
    corr = th - cfg["angulo_objetivo"]           # >0: menton bajo (ojo bajo respecto del tragus)
    # mirando a la derecha: menton bajo -> girar antihorario (negativo en PS)
    rot = -corr if right else corr
    lim = cfg["giro_maximo"]
    rot = max(-lim, min(lim, rot))
    d = float(np.hypot(dx, dy))
    pts = dict(eye=eye, nose=nose, ear=ear)
    gn = gnathion(bgr, eye, mouth, right)
    if gn is not None:
        pts["gn"] = gn
    ruler = find_ruler(bgr, nose, eye, right, d)
    def frame(P):
        e, n, er = P["eye"], P["nose"], P["ear"]
        if "gn" in P:
            h = (P["gn"][1] - e[1]) / (cfg["menton"] - cfg["ojos"])
        else:
            h = float(np.hypot(*(e - er))) / cfg["oreja_ojo_alto"]
        w = h * cfg["ancho_alto"]
        top = e[1] - cfg["ojos"] * h
        if right:
            left = n[0] - cfg["nariz_x"] * w
        else:
            left = n[0] - (1 - cfg["nariz_x"]) * w
        box = [left, top, left + w, top + h]
        # Que quede espacio detras de la oreja: si no alcanza, se amplia el recorte
        # manteniendo la nariz y los ojos en la misma posicion relativa.
        atras = cfg.get("espacio_atras", 0) * float(np.hypot(*(e - er)))
        if right:
            falta, disp = (er[0] - atras), n[0] - box[0]
            f = (n[0] - falta) / disp if falta < box[0] and disp > 0 else 1.0
        else:
            falta, disp = (er[0] + atras), box[2] - n[0]
            f = (falta - n[0]) / disp if falta > box[2] and disp > 0 else 1.0
        if f > 1.0:
            ax, ay = n[0], e[1]
            box = [ax + (box[0] - ax) * f, ay + (box[1] - ay) * f, ax + (box[2] - ax) * f, ay + (box[3] - ay) * f]
        return box
    if ruler is not None:
        pts["ruler_a"] = np.array(ruler[:2], float)
        pts["ruler_b"] = np.array(ruler[2:], float)
    return rot, pts, frame, dict(mira="derecha" if right else "izquierda", linea_tragus_ojo=round(th, 1), regla=ruler is not None)

def fg_mask(bgr):
    """Todo lo que no es fondo negro (piel, barba, pelo claro)."""
    g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    H, W = g.shape
    border = np.r_[g[:H // 20].ravel(), g[:, :W // 30].ravel(), g[:, -W // 30:].ravel()]
    bg = float(np.percentile(border, 60))
    m = (cv2.GaussianBlur(g, (0, 0), 2) > bg + 28).astype(np.uint8)
    return cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))

def gnathion(bgr, eye, mouth, right):
    """Punto mas anterior-inferior del menton en la silueta (incluye barba)."""
    me = mouth[1] - eye[1]
    if me <= 0:
        return None
    m = fg_mask(bgr)
    H, W = m.shape
    y0, y1 = int(eye[1]), int(min(H, mouth[1] + 1.3 * me))
    x0 = int(max(0, mouth[0] - 1.2 * me)); x1 = int(min(W, mouth[0] + 1.2 * me))
    sub = m[y0:y1, x0:x1]
    n, lab, st, _ = cv2.connectedComponentsWithStats(sub, 8)
    if n < 2:
        return None
    # componente que contiene la boca
    my, mx = int(mouth[1]) - y0, int(mouth[0]) - x0
    k = lab[min(max(my, 0), sub.shape[0] - 1), min(max(mx, 0), sub.shape[1] - 1)]
    if k == 0:
        k = 1 + int(np.argmax(st[1:, 4]))
    ys, xs = np.nonzero(lab == k)
    ys = ys + y0; xs = xs + x0
    sgn = 1 if right else -1
    sel = (ys > mouth[1]) & (sgn * (xs - mouth[0]) > -0.8 * me)
    if sel.sum() < 10:
        return None
    xs, ys = xs[sel], ys[sel]
    j = int(np.argmax(sgn * xs + ys))
    return np.array((xs[j], ys[j]), float)

def find_ruler(bgr, nose, eye, right, d):
    """Busca una regla (objeto claro, alto y angosto) delante de la nariz."""
    H, W = bgr.shape[:2]
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    m = ((hsv[..., 2] > 140) & (hsv[..., 1] < 60)).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(m, 8)
    best = None
    for j in range(1, n):
        x, y, w, h, A = st[j]
        if h < 1.2 * d or h < 2.5 * w:
            continue
        cxr = x + w / 2
        if right and cxr < nose[0]:
            continue
        if (not right) and cxr > nose[0]:
            continue
        if abs(cxr - nose[0]) > 2.5 * d:
            continue
        if best is None or h > best[3]:
            best = (x, y, w, h)
    if best is None:
        return None
    x, y, w, h = best
    return [float(x), float(y), float(x + w), float(y + h)]

def plan_basal(mesh, S, bgr):
    L = mesh["L"]
    H, W = bgr.shape[:2]
    # ojos: BlazeFace es mas confiable que la malla en la vista basal
    kp = face_kp(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
    if kp is not None:
        c1, c2 = kp[0], kp[1]
    else:
        c1, c2 = L[33], L[263]
    if c1[0] > c2[0]:
        c1, c2 = c2, c1
    s = skin_mask(bgr)
    n, lab, st, _ = cv2.connectedComponentsWithStats(s, 8)
    k = 1 + int(np.argmax(st[1:, 4]))
    m = (lab == k).astype(np.uint8)
    eye_y = (c1[1] + c2[1]) / 2
    chin_y = L[152][1]
    span = abs(chin_y - eye_y)
    y0 = int(max(0, eye_y)); y1 = int(min(H, chin_y + 1.6 * span))
    band = m[y0:y1]
    cols = np.where(band.any(0))[0]
    lobes = None
    if len(cols) > 10:
        xl, xr = cols[0], cols[-1]
        wid = xr - xl
        rows = np.where(band.any(1))[0]
        xL = np.full(band.shape[0], np.nan); xR = np.full(band.shape[0], np.nan)
        for yy in rows:
            xs = np.where(band[yy])[0]; xL[yy] = xs[0]; xR[yy] = xs[-1]
        def lobe(xs_, sign):
            # sign=+1 lado izquierdo (x minima), -1 lado derecho (x maxima)
            v = sign * xs_
            y_out = int(np.nanargmin(v))           # fila mas lateral de la oreja
            thr = 0.035 * wid
            for yy in range(y_out, len(v) - 1):
                if np.isnan(v[yy + 1]) or v[yy + 1] - v[yy] > thr:
                    return np.array((xs_[yy], y0 + yy), float)
            return None
        la, lb = lobe(xL, 1), lobe(xR, -1)
        if la is not None and lb is not None:
            lobes = (la, lb, xl, xr)
    a_c = ang_deg(c1, c2)
    if lobes is not None:
        a_l = ang_deg(lobes[0], lobes[1])
        # los lobulos se miden con mas precision que los cantos en esta vista
        # si los lobulos y los ojos difieren mucho, probablemente aros o pelo
        # confundieron a los lobulos: se usan los ojos
        roll = a_l if abs(a_l - a_c) <= 4 else a_c
    else:
        roll = a_c
    rot = -roll
    lim = S["giro_maximo_frente"]
    rot = max(-lim, min(lim, rot))
    cfg = S["basal"]
    pts = dict(c1=c1, c2=c2)
    if lobes is not None:
        pts.update(l1=lobes[0], l2=lobes[1])
    def frame(P):
        if "l1" in P:
            # bordes externos de las orejas tras rotar: se recalculan con la mascara rotada
            xl, xr, yb = P["ear_left"], P["ear_right"], max(P["l1"][1], P["l2"][1])
            w = (xr - xl) * (1 + 2 * cfg["margen_oreja"])
            h = w * cfg["alto_ancho"]
            cx = (xl + xr) / 2
            bottom = yb + cfg["margen_oreja"] * w
            return [cx - w / 2, bottom - h, cx + w / 2, bottom]
        e = (P["c1"] + P["c2"]) / 2
        w = 2.6 * float(np.hypot(*(P["c2"] - P["c1"])))
        h = w * cfg["alto_ancho"]
        return [e[0] - w / 2, e[1] - 0.33 * h, e[0] + w / 2, e[1] + 0.67 * h]
    return rot, pts, frame, dict(lobulos=lobes is not None, giro_cantos=round(-a_c, 2),
                                  giro_lobulos=round(-ang_deg(lobes[0], lobes[1]), 2) if lobes is not None else None), m, (y0, y1)

# ---------------------------------------------------------------- geometria de rotacion
def rot_canvas(W, H, rot_cw):
    """Matriz 2x3 que lleva puntos de la imagen original al lienzo rotado
    (como Imagen > Rotacion de imagen > Arbitrario en Photoshop) y el tamano nuevo."""
    t = math.radians(rot_cw)
    c, s = math.cos(t), math.sin(t)
    W2 = W * abs(c) + H * abs(s)
    H2 = W * abs(s) + H * abs(c)
    # rotacion horaria en coordenadas de imagen (y hacia abajo)
    R = np.array([[c, -s], [s, c]])
    off = np.array((W2 / 2, H2 / 2)) - R @ np.array((W / 2, H / 2))
    return np.c_[R, off], W2, H2

def apply(M, p):
    return M[:, :2] @ np.asarray(p, float) + M[:, 2]

def fit_box(b, W2, H2, inner):
    """Ajusta el recorte para que no salga del area con imagen."""
    l, t, r, bt = b
    w, h = r - l, bt - t
    il, it, ir, ib = inner
    if w > ir - il:
        s = (ir - il) / w; w *= s; h *= s
    if h > ib - it:
        s = (ib - it) / h; w *= s; h *= s
    cx, cy = (l + r) / 2, (t + bt) / 2
    l, t = cx - w / 2, cy - h / 2
    l = min(max(l, il), ir - w)
    t = min(max(t, it), ib - h)
    return [l, t, l + w, t + h]

def inner_rect(W, H, rot_cw, M):
    """Rectangulo dentro del lienzo rotado sin esquinas vacias (aprox.: bounding box
    interior de la imagen rotada)."""
    corners = np.array([apply(M, p) for p in [(0, 0), (W, 0), (W, H), (0, H)]])
    xs = np.sort(corners[:, 0]); ys = np.sort(corners[:, 1])
    return [xs[1], ys[1], xs[2], ys[2]]

# ---------------------------------------------------------------- principal
def analyze(path):
    S = load_settings()
    data = np.fromfile(path, np.uint8)
    # lectura rapida a tamano reducido (la foto original de la camara es de 7008 px)
    bgr = cv2.imdecode(data, cv2.IMREAD_REDUCED_COLOR_4)
    if bgr is None or bgr.shape[1] < 1200:
        bgr = cv2.imdecode(data, cv2.IMREAD_REDUCED_COLOR_2)
        if bgr is None or bgr.shape[1] < 1200:
            bgr = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if bgr is None:
        raise RuntimeError("No pude leer la imagen")
    H, W = bgr.shape[:2]
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    mesh = face_mesh(rgb)
    kp = None
    superior = False
    if mesh is None or abs(mesh["yaw"]) > 50:
        kp = face_kp(rgb)
        d = _det(rgb)
        if kp is not None and d is not None and parece_superior(kp, d[1]):
            superior = True
            mesh = face_mesh_crop(rgb, d[1])
    view = classify(mesh, kp, superior)
    if view is None:
        return dict(ok=False, error="No encontre la cara")
    extra_mask = None
    if view == "perfil":
        rot, pts, frame, info = plan_profile(kp, S, bgr)
    elif view == "basal":
        rot, pts, frame, info, extra_mask, band = plan_basal(mesh, S, bgr)
    elif mesh is None:
        rot, pts, frame, info = plan_superior_kp(kp, S)
    else:
        rot, pts, frame, info = plan_frontal(view, mesh, S, W, H)
    M, W2, H2 = rot_canvas(W, H, rot)
    P = {k: apply(M, v) for k, v in pts.items()}
    if view == "basal" and "l1" in P:
        # bordes externos de las orejas en la mascara rotada
        mr = cv2.warpAffine(extra_mask * 255, M, (int(math.ceil(W2)), int(math.ceil(H2))), flags=cv2.INTER_NEAREST)
        ylo = int(min(P["c1"][1], P["c2"][1])); yhi = int(max(P["l1"][1], P["l2"][1])) + 2
        cols = np.where((mr[max(0, ylo):yhi] > 0).any(0))[0]
        P["ear_left"], P["ear_right"] = float(cols[0]), float(cols[-1])
    box = frame(P)
    if "ruler_a" in P:
        rl = min(P["ruler_a"][0], P["ruler_b"][0]); rr = max(P["ruler_a"][0], P["ruler_b"][0])
        mg = 0.02 * (box[2] - box[0])
        box[0] = min(box[0], rl - mg); box[2] = max(box[2], rr + mg)
    # el recorte puede tomar las esquinas que agrega el giro: Photoshop las rellena
    # con el color de fondo (que el script toma de la foto)
    box = fit_box(box, W2, H2, [0, 0, W2, H2])
    g = bgr[:max(2, H // 15)].reshape(-1, 3)
    fondo = [int(v) for v in np.median(g, 0)[::-1]]  # RGB
    return dict(ok=True, version=VERSION, vista=view, giro=round(rot, 3),
                ancho=W, alto=H, ancho_rotado=W2, alto_rotado=H2,
                recorte=[round(v, 2) for v in box], fondo=fondo, info=info)

def main():
    """recorte <entrada.jpg> <salida.json>   o   recorte <salida.json> <a.jpg> <b.jpg> ..."""
    args = sys.argv[1:]
    if len(args) < 2:
        print(__doc__); return 2
    if args[0].lower().endswith(".json"):
        out, ins = args[0], args[1:]
    else:
        out, ins = args[1], [args[0]]
    res = []
    for p in ins:
        try:
            r = analyze(p)
        except Exception as e:
            r = dict(ok=False, error=str(e), detalle=traceback.format_exc())
        r["archivo"] = p
        res.append(r)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(res if len(ins) > 1 or args[0].lower().endswith(".json") else res[0], f, ensure_ascii=False)
    return 0

def logica_externa():
    """Si junto al programa (o en la carpeta de arriba) hay un recorte_logica.py, se usa
    ese archivo en lugar del que viene adentro del programa. Asi el criterio de recorte se
    puede actualizar cambiando un archivo de texto, sin volver a instalar el programa."""
    if not getattr(sys, "frozen", False):
        return None
    import importlib.util
    for d in (exe_dir(), os.path.dirname(exe_dir())):
        p = os.path.join(d, "recorte_logica.py")
        if os.path.isfile(p):
            try:
                spec = importlib.util.spec_from_file_location("recorte_logica", p)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
            except Exception:
                return None      # si el archivo tiene un error, se usa la logica incluida
    return None

if __name__ == "__main__":
    ext = logica_externa()
    sys.exit(ext.main() if ext is not None else main())
