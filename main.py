# -*- coding: utf-8 -*-
"""
Gains OS — Bloque 2 (8 semanas): gimnasio, running y comida en Streamlit.

Secciones
---------
* Hoy: semana en curso (una barra que se carga con un disco por sesión hecha),
  lo que toca hoy en gym y running, y la comida del día.
* Gym: Push, Pull, Legs, Upper y Arms & Delts en ROTACIÓN semanal (sábado a viernes).
  Siempre toca la siguiente sesión pendiente de la semana, sin importar el día.
  Reglas: una sola sesión de gym por día; una sesión abierta a la vez. Si retomas
  una sesión pausada, ese día ya no puedes iniciar otra.
* Running: plan de 8 semanas hacia 5 km con sesión guiada (intervalos con cuenta
  regresiva, pausa y aviso sonoro) y registro de distancia, tiempo y esfuerzo.
* Comida: análisis con IA (Gemini) con vista previa editable, registro manual,
  comidas frecuentes con un toque, historial y metas.
* Ajustes: nombre, unidad, inicio del bloque, preferencias y respaldo/restauración.

Robustez
--------
* Cada botón que guarda está protegido: si la base de datos falla, se muestra un
  aviso claro y la app sigue abierta (nunca un error en rojo con traceback).
* Las escrituras se agrupan en una sola petición a Turso (antes eran 5-8 por serie).
* La sesión de gym y la carrera se dibujan en fragmentos: guardar una serie solo
  recarga ese bloque, no toda la página.
* La pestaña activa se guarda en la URL (?v=gym): si el móvil recarga la página,
  vuelves al mismo lugar; la sesión en curso sale de la base de datos.
* Las comidas usan un id generado en la app: un doble toque no duplica registros.

Secrets / variables de entorno
------------------------------
TURSO_DATABASE_URL, TURSO_AUTH_TOKEN, GEMINI_API_KEY
Opcionales: APP_TZ (default America/Mexico_City), GEMINI_MODELS (coma-separados),
            GAINS_DB_PATH (SQLite local).
"""
from __future__ import annotations

import base64
import functools
import html as _html
import json
import math
import os
import random
import re
import sqlite3
import threading
import time
import traceback
import unicodedata
from collections import Counter
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st
from pydantic import BaseModel

try:
    from google import genai
except ImportError:  # pragma: no cover
    genai = None

# =============================================================================
# 0. CONSTANTES
# =============================================================================
UID = "luis"
PROGRAM_ID = "bloque2-8s"
PROGRAM_NAME = "Bloque 2"
WEEKS = 8
WEEK_START = 5                 # 0=lunes … 5=sábado: la semana va de sábado a viernes
KG_PER_LB = 0.45359237

IRON, IRON2, IRON3, LINE = "#202428", "#2A2F35", "#343A41", "#3D444C"
CHALK, MUTED = "#EEEBE4", "#A3AAB2"
RED, BLUE, YELLOW, GREEN, ORANGE = "#E5484D", "#3E7BFA", "#F2C14E", "#3DBE7A", "#F08A3C"

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
         "septiembre", "octubre", "noviembre", "diciembre"]
MESES_AB = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
DIAS_ES = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]

try:
    _ST_VER = tuple(int(z) for z in re.findall(r"\d+", st.__version__)[:2])
except Exception:  # pragma: no cover
    _ST_VER = (0, 0)
MATERIAL = _ST_VER >= (1, 36)


def _mi(name):
    return f":material/{name}: " if MATERIAL else ""


NAV_ITEMS = [("hoy", "Hoy", "today"), ("gym", "Gym", "fitness_center"), ("run", "Running", "directions_run"),
             ("food", "Comida", "restaurant"), ("cfg", "Ajustes", "settings")]
NAV = [_mi(i) + label for _, label, i in NAV_ITEMS]
NAV_BY_KEY = {k: NAV[n] for n, (k, _, _) in enumerate(NAV_ITEMS)}
KEY_BY_NAV = {v: k for k, v in NAV_BY_KEY.items()}
RIR_OPTS = [0, 1, 2, 3, 4, 5]
POSTPONE_REASONS = ["Me sentí mal", "Dolor o molestia", "Falta de tiempo", "Otro motivo"]


def slug(s):
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")


# =============================================================================
# 1. PLAN DEL BLOQUE 2
#    rir: un número o un rango (mín, máx). Para subir carga cuenta el mínimo.
#    lp: "parciales en estiramiento" en la última serie ([LP] en tu rutina).
# =============================================================================
def _ex(name, sets, rmin, rmax, rir, rest, inc=2.5, tip="", alt="", lp=False, rest_max=None,
        per_side=False, aliases=(), group=""):
    lo, hi = (rir, rir) if isinstance(rir, int) else rir
    return dict(name=name, sets=sets, rmin=rmin, rmax=rmax, rir_lo=lo, rir_hi=hi, rest=rest, rest_max=rest_max,
                inc=inc, tip=tip, alt=alt, lp=lp, per_side=per_side, aliases=list(aliases), group=group)


DAYS = [
    dict(slug="push", name="Push", focus="Pecho, hombros y tríceps", color=RED, plate=25, exercises=[
        _ex("Press de banca con barra", 3, 6, 8, (1, 2), 180, 2.5, "Bajada controlada (2–3 s) y toque limpio en el pecho.", group="Pecho"),
        _ex("Press inclinado con mancuernas", 3, 8, 10, (1, 2), 180, 2.0, "Banco a 30°, pausa de 1 s en el estiramiento abajo.", group="Pecho"),
        _ex("Press de hombros sentado", 3, 8, 10, (1, 2), 150, 2.0, "Codos en el plano escapular, ligeramente adelante.", group="Hombros"),
        _ex("Aperturas en polea", 3, 12, 15, (0, 1), 90, 1.25, "Estiramiento profundo en el pecho.", alt="o pec deck", lp=True, group="Pecho"),
        _ex("Elevaciones laterales con mancuernas", 3, 12, 15, (0, 1), 90, 1.0, "Sin balanceo; controla el descenso.", lp=True, group="Hombros"),
        _ex("Extensión de tríceps sobre la cabeza", 2, 10, 15, 1, 90, 1.25,
            "Estímulo ligero para la cabeza larga; el trabajo fuerte va en Arms & Delts.", group="Tríceps"),
    ]),
    dict(slug="pull", name="Pull", focus="Espalda, deltoide posterior y bíceps", color=BLUE, plate=20, exercises=[
        _ex("Jalón al pecho agarre neutro", 3, 8, 12, (1, 2), 150, 2.5, "Pecho alto, codos hacia las costillas.", lp=True, group="Espalda"),
        _ex("Remo con pecho apoyado", 3, 8, 10, (1, 2), 150, 2.5, "Deja que las escápulas se estiren hacia adelante en cada repetición.", lp=True, group="Espalda"),
        _ex("Remo unilateral", 3, 8, 12, 1, 120, 2.5, "Torso firme, sin rotar la espalda.", alt="máquina o polea", per_side=True, group="Espalda"),
        _ex("Pullover en polea", 2, 12, 15, 1, 90, 2.5, "Brazos casi extendidos y arco controlado.", lp=True, group="Espalda"),
        _ex("Apertura inversa en máquina", 3, 12, 15, (0, 1), 90, 2.5, "Hombros abajo; abre llevando los codos atrás.", lp=True, group="Hombros"),
        _ex("Curl de bíceps en polea", 2, 10, 12, 1, 90, 2.5, "Estímulo ligero; el trabajo fuerte va en Arms & Delts.", alt="o barra", group="Bíceps"),
    ]),
    dict(slug="legs", name="Legs", focus="Pierna completa", color=YELLOW, plate=15, exercises=[
        _ex("Sentadilla con barra", 3, 6, 8, 2, 180, 2.5, "Profundidad constante en todas las series.", alt="o hack", rest_max=240, group="Cuádriceps"),
        _ex("Peso muerto rumano", 3, 6, 10, 2, 180, 2.5, "Frena la bajada cuando la cadera deje de ir hacia atrás.", group="Femoral y glúteo"),
        _ex("Prensa de piernas", 3, 8, 12, (1, 2), 150, 5.0, "Pies bajos en la plataforma para enfatizar cuádriceps.", group="Cuádriceps"),
        _ex("Curl femoral sentado", 3, 10, 12, (0, 1), 90, 2.5, "Mejor que el tumbado por el estiramiento de cadera.", lp=True, group="Femoral y glúteo"),
        _ex("Extensión de cuádriceps", 2, 12, 15, (0, 1), 90, 2.5, "Respaldo ligeramente reclinado.", lp=True, group="Cuádriceps"),
        _ex("Pantorrillas de pie", 4, 10, 15, (0, 1), 90, 2.5, "Pierna recta y pausa de 2 s abajo.", alt="o en prensa", lp=True,
            aliases=("Elevación de pantorrillas de pie",), group="Pantorrillas"),
        _ex("Crunch en polea", 3, 10, 15, 1, 90, 2.5, "Flexión real de la columna, sin jalar con la cadera.", group="Abdomen"),
    ]),
    dict(slug="upper", name="Upper", focus="Torso: pecho y espalda", color=GREEN, plate=10, exercises=[
        _ex("Press inclinado en máquina", 3, 8, 12, (1, 2), 150, 2.5, "Máxima estabilidad para empujar cerca del fallo.", group="Pecho"),
        _ex("Remo en polea baja", 3, 8, 12, (1, 2), 150, 2.5, "Torso firme; jala hacia el abdomen.", group="Espalda"),
        _ex("Press de banca con barra", 3, 6, 8, 2, 180, 2.5, "Técnica limpia y velocidad de empuje.", alt="o mancuernas", group="Pecho"),
        _ex("Jalón al pecho", 3, 8, 12, 1, 120, 2.5, "Estiramiento completo arriba.", alt="agarre prono o neutro", lp=True,
            aliases=("Jalón al pecho agarre neutro",), group="Espalda"),
        _ex("Aperturas en polea", 2, 12, 15, 1, 90, 1.25, "Tensión continua en el estiramiento.", group="Pecho"),
        _ex("Elevación de rodillas en silla romana", 3, 10, 15, 1, 90, 2.5, "Enrosca la pelvis hacia arriba, sin balanceo.",
            aliases=("Elevación rodillas en silla romana",), group="Abdomen"),
    ]),
    dict(slug="arms", name="Arms & Delts", focus="Brazos completos y hombros", color=CHALK, plate=5, exercises=[
        _ex("Curl bayesiano en polea", 3, 10, 12, (0, 1), 90, 1.25, "De espaldas a la polea, con el codo detrás del torso.", lp=True, group="Bíceps"),
        _ex("Extensión de tríceps sobre la cabeza en polea", 3, 10, 15, (0, 1), 90, 2.5, "Cabeza larga estirada al máximo.", lp=True,
            aliases=("Extensión de tríceps sobre la cabeza",), group="Tríceps"),
        _ex("Curl predicador", 3, 8, 12, (0, 1), 90, 1.25, "Tensión máxima abajo y bajada controlada.", alt="barra EZ o máquina",
            aliases=("Curl predicador barra EZ",), group="Bíceps"),
        _ex("Jalón de tríceps", 3, 10, 15, (0, 1), 90, 2.5, "Codos fijos al costado y extensión completa.", alt="barra o cuerda",
            aliases=("Jalón de tríceps con cuerda",), group="Tríceps"),
        _ex("Curl martillo", 2, 10, 12, (0, 1), 90, 2.0, "Trabaja braquial y antebrazo.", alt="mancuernas o cuerda", group="Bíceps"),
        _ex("Elevación lateral en polea", 3, 12, 15, (0, 1), 90, 1.25, "Cable por detrás del cuerpo, a la altura de la muñeca.", lp=True, group="Hombros"),
        _ex("Apertura inversa en máquina", 2, 12, 15, (0, 1), 90, 2.5, "Deltoide posterior.", lp=True, group="Hombros"),
    ]),
]
DAY = {d["slug"]: d for d in DAYS}
for _d in DAYS:
    for _e in _d["exercises"]:
        _e["slot"] = f'{_d["slug"]}:{slug(_e["name"])}'
SLOT = {e["slot"]: e for d in DAYS for e in d["exercises"]}
RUN_DAY = dict(slug="run", name="Running", focus="Base aeróbica hacia 5 km", color=ORANGE, plate=2.5)
LP_TIP = ("Parciales en estiramiento: en la última serie, al llegar al fallo, suma 3–5 repeticiones "
          "parciales en la parte más estirada del movimiento.")


def _iv(n, run, walk):
    out = []
    for i in range(1, n + 1):
        out += [(f"Trote {i} de {n}", run, "run"), (f"Caminata {i} de {n}", walk, "walk")]
    return out


_WU = [("Calentamiento caminando", 5, "walk")]
_CD = [("Enfriamiento", 5, "cool")]
RUN_PLAN = [
    dict(week=1, desc="5 min caminando, 4 × (3 min trotando y 2 min caminando) y 5 min de enfriamiento",
         target="2.5 km aprox.", km=2.5, segs=_WU + _iv(4, 3, 2) + _CD),
    dict(week=2, desc="5 min caminando, 4 × (5 min trotando y 2 min caminando) y 5 min de enfriamiento",
         target="3.0 km aprox.", km=3.0, segs=_WU + _iv(4, 5, 2) + _CD),
    dict(week=3, desc="5 min caminando, 3 × (8 min trotando y 2 min caminando) y 5 min de enfriamiento",
         target="3.5 km aprox.", km=3.5, segs=_WU + _iv(3, 8, 2) + _CD),
    dict(week=4, desc="5 min caminando, 2 × (12 min trotando y 2 min caminando) y 5 min de enfriamiento",
         target="3.8 km aprox.", km=3.8, segs=_WU + _iv(2, 12, 2) + _CD),
    dict(week=5, desc="5 min caminando, 20 min de trote continuo y 5 min de enfriamiento",
         target="3.5 a 4.0 km", km=3.75, segs=_WU + [("Trote continuo", 20, "run")] + _CD),
    dict(week=6, desc="5 min caminando, 25 min de trote continuo y 5 min de enfriamiento",
         target="4.2 a 4.5 km", km=4.35, segs=_WU + [("Trote continuo", 25, "run")] + _CD),
    dict(week=7, desc="5 min caminando, 28 min de trote continuo y 5 min de enfriamiento",
         target="4.5 a 4.8 km", km=4.65, segs=_WU + [("Trote continuo", 28, "run")] + _CD),
    dict(week=8, desc="5 min caminando, 5 km continuos a ritmo cómodo y 5 min de enfriamiento",
         target="5.0 km", km=5.0, segs=_WU + [("5 km continuos", 35, "run")] + _CD, open=True),
]
for _r in RUN_PLAN:
    _r["minutes"] = sum(s[1] for s in _r["segs"])
RUN_FEEL = ["Fácil, podía conversar", "Cómodo", "Me costó", "Muy duro"]

MOTIVATION = {
    "training": [
        "Hoy no tiene que ser perfecto. Tiene que estar hecho.",
        "Una repetición más que la semana pasada también es progreso.",
        "El músculo no sabe si tenías ganas. Solo sabe si viniste.",
        "Técnica primero, peso después.",
        "No compitas con nadie más que con tu último registro.",
        "Los resultados llegan en silencio, serie tras serie.",
        "Lo difícil es volver al día siguiente. Y aquí estás.",
        "Rango completo, RIR honesto, progreso constante.",
    ],
    "done": [
        "Sesión terminada. Eso ya nadie te lo quita.",
        "Hoy cumpliste. Ahora a comer bien y descansar.",
        "Una sesión más cerca de la meta.",
    ],
    "rest": [
        "Hoy creces: el músculo se construye descansando.",
        "Duerme bien, come tu proteína y mañana regresas con todo.",
    ],
    "pr": [
        "Nuevo récord. El trabajo de las semanas pasadas se nota.",
        "Récord personal. Esto es progreso en números.",
    ],
}


# =============================================================================
# 2. UTILIDADES
# =============================================================================
def secret(name, default=""):
    try:
        v = st.secrets.get(name)
    except Exception:
        v = None
    return v if v not in (None, "") else os.environ.get(name, default)


_TZ = None


def tz():
    global _TZ
    if _TZ is None:
        try:
            from zoneinfo import ZoneInfo
            _TZ = ZoneInfo(secret("APP_TZ", "America/Mexico_City"))
        except Exception:
            _TZ = timezone(timedelta(hours=-6))
    return _TZ


def now():
    return datetime.now(tz())


def today():
    return now().date()


def iso(dt=None):
    return (dt or now()).isoformat(timespec="seconds")


def parse_iso(s):
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s))
    except Exception:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=tz())


def week_start_of(d):
    return d - timedelta(days=(d.weekday() - WEEK_START) % 7)


def next_saturday(d):
    return d + timedelta(days=(WEEK_START - d.weekday()) % 7)


def fecha_es(d):
    return f"{DIAS_ES[d.weekday()].capitalize()} {d.day} de {MESES[d.month - 1]}"


def fecha_corta(d):
    return f"{d.day} {MESES_AB[d.month - 1]}"


def dia_corto(d):
    return f"{DIAS_ES[d.weekday()]} {fecha_corta(d)}"


def esc(s):
    return _html.escape(str(s))


def kg_to_unit(kg, unit_):
    return kg / KG_PER_LB if unit_ == "lb" else kg


def unit_to_kg(w, unit_):
    return w * KG_PER_LB if unit_ == "lb" else w


def fmt_w(x):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "—"
    return f"{round(float(x), 2):g}"


def fmt_n(x, dec=0):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "—"
    return f"{float(x):,.{dec}f}".replace(",", " ")


def mmss(sec):
    sec = int(max(0, sec or 0))
    return f"{sec // 60}:{sec % 60:02d}"


def hms(sec):
    sec = int(max(0, sec or 0))
    h, m = sec // 3600, (sec % 3600) // 60
    return f"{h} h {m:02d} min" if h else f"{m} min"


def fmt_secs(s):
    s = int(s)
    if s < 60:
        return f"{s} s"
    return f"{s // 60} min" if s % 60 == 0 else f"{s // 60}:{s % 60:02d} min"


def pace_txt(duration_s, km):
    if not km or not duration_s or km <= 0:
        return "—"
    return f"{mmss(duration_s / km)} /km"


def init_state(key, default):
    if key not in st.session_state:
        st.session_state[key] = default


def H(html_str):
    st.markdown(re.sub(r"\n\s*", "", html_str.strip()), unsafe_allow_html=True)


def _w_kwargs(fn):
    try:
        import inspect
        params = inspect.signature(fn).parameters
    except Exception:
        return {"use_container_width": True}
    return {"width": "stretch"} if "width" in params else {"use_container_width": True}


def btn_w(icon=None):
    kw = _w_kwargs(st.button)
    if icon and MATERIAL:
        kw["icon"] = f":material/{icon}:"
    return kw


def plot_w():
    return _w_kwargs(st.plotly_chart)


def df_w():
    return _w_kwargs(st.dataframe)


def fsb_w():
    return _w_kwargs(st.form_submit_button)


def dl_w():
    return _w_kwargs(st.download_button)


def frame(html_str, height):
    """HTML con JavaScript (cronómetros). Usa st.iframe si existe; si no, components.html."""
    if hasattr(st, "iframe"):
        try:
            st.iframe(html_str, height=height)
            return
        except Exception:
            pass
    import streamlit.components.v1 as components
    components.html(html_str, height=height)


def segmented(label, options, key, fmt=None):
    if hasattr(st, "segmented_control"):
        return st.segmented_control(label, options, key=key, format_func=fmt or str, selection_mode="single")
    return st.selectbox(label, options, key=key, format_func=fmt or str)


def plate_dot(color, size=12):
    return f'<span class="x-plate" style="--c:{color};width:{size}px;height:{size}px"></span>'


_SVG = {
    "check": '<path d="M20 6 9 17l-5-5"/>',
    "up": '<path d="M12 19V5M5 12l7-7 7 7"/>',
    "flat": '<path d="M5 12h14"/>',
    "trophy": '<path d="M8 21h8M12 17v4M7 4h10v5a5 5 0 0 1-10 0V4zM17 5h3v2a3 3 0 0 1-3 3M7 5H4v2a3 3 0 0 0 3 3"/>',
    "circle": '<circle cx="12" cy="12" r="7"/>',
}


def ico(name, color="currentColor", size=14):
    return (f'<svg class="x-ico" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="{color}" '
            f'stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{_SVG[name]}</svg>')


def page_icon():
    """Icono de pestaña: un disco de pesas rojo."""
    try:
        from PIL import Image, ImageDraw
        im = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        dr = ImageDraw.Draw(im)
        dr.ellipse([2, 2, 62, 62], fill=(229, 72, 77, 255))
        dr.ellipse([14, 14, 50, 50], outline=(32, 36, 40, 255), width=3)
        dr.ellipse([25, 25, 39, 39], fill=(32, 36, 40, 255))
        return im
    except Exception:
        return None


def quotes_on():
    return settings().get("quotes", "1") == "1"


def motivation(ctx, salt=""):
    opts = MOTIVATION.get(ctx) or MOTIVATION["training"]
    return random.Random(f"{ctx}|{today().isoformat()}|{salt}").choice(opts)


# =============================================================================
# 3. BASE DE DATOS (Turso por HTTP o SQLite local)
# =============================================================================
SCHEMA = [
    """CREATE TABLE IF NOT EXISTS meals (
        id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL, description TEXT,
        calories REAL NOT NULL, protein_g REAL NOT NULL, carbs_g REAL NOT NULL, fat_g REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS workouts (
        id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL, exercise TEXT NOT NULL,
        sets INTEGER NOT NULL, reps INTEGER NOT NULL, weight_kg REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS daily_metrics (
        date TEXT PRIMARY KEY, sleep_hours REAL, target_calories REAL, target_protein_g REAL)""",
    """CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, name TEXT, created_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS settings (
        user_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT, PRIMARY KEY (user_id, key))""",
    """CREATE TABLE IF NOT EXISTS programs (
        id TEXT PRIMARY KEY, user_id TEXT, name TEXT, start_date TEXT, weeks INTEGER, active INTEGER)""",
    """CREATE TABLE IF NOT EXISTS program_weeks (
        program_id TEXT NOT NULL, week_no INTEGER NOT NULL, closed INTEGER DEFAULT 0, closed_at TEXT, notes TEXT,
        PRIMARY KEY (program_id, week_no))""",
    """CREATE TABLE IF NOT EXISTS sessions (
        id TEXT PRIMARY KEY, user_id TEXT, program_id TEXT, date TEXT, week_no INTEGER,
        day_key TEXT, day_name TEXT, started_at TEXT, finished_at TEXT, status TEXT, notes TEXT)""",
    """CREATE TABLE IF NOT EXISTS sets_log (
        id TEXT PRIMARY KEY, user_id TEXT, session_id TEXT, date TEXT, exercise TEXT, set_no INTEGER,
        weight REAL, unit TEXT, weight_kg REAL, reps INTEGER, rir INTEGER, status TEXT,
        started_at TEXT, finished_at TEXT, rest_seconds INTEGER, rest_actual INTEGER, notes TEXT,
        created_at TEXT, updated_at TEXT)""",
    "CREATE INDEX IF NOT EXISTS idx_sets_ex ON sets_log (exercise, date)",
    "CREATE INDEX IF NOT EXISTS idx_sets_session ON sets_log (session_id)",
    """CREATE TABLE IF NOT EXISTS rest_timer (
        user_id TEXT PRIMARY KEY, state TEXT, started_at REAL, duration INTEGER, remaining REAL,
        label TEXT, set_id TEXT, ended_at REAL, updated_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS body_metrics (
        user_id TEXT NOT NULL, date TEXT NOT NULL, weight_kg REAL, waist_cm REAL, PRIMARY KEY (user_id, date))""",
    """CREATE TABLE IF NOT EXISTS recovery_log (
        user_id TEXT NOT NULL, date TEXT NOT NULL, energy INTEGER, soreness INTEGER, notes TEXT,
        PRIMARY KEY (user_id, date))""",
    """CREATE TABLE IF NOT EXISTS exercise_config (
        user_id TEXT NOT NULL, exercise TEXT NOT NULL, rest_seconds INTEGER, increment REAL, inc_unit TEXT,
        PRIMARY KEY (user_id, exercise))""",
    """CREATE TABLE IF NOT EXISTS load_targets (
        user_id TEXT NOT NULL, exercise TEXT NOT NULL, weight REAL, unit TEXT, reason TEXT,
        set_on TEXT, status TEXT, PRIMARY KEY (user_id, exercise))""",
    """CREATE TABLE IF NOT EXISTS progression_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT, date TEXT, exercise TEXT, action TEXT,
        last_weight REAL, suggested_weight REAL, accepted_weight REAL, unit TEXT, reason TEXT)""",
    """CREATE TABLE IF NOT EXISTS runs (
        id TEXT PRIMARY KEY, user_id TEXT, program_id TEXT, date TEXT, plan_week INTEGER, status TEXT,
        started_at REAL, paused_at REAL, paused_total REAL DEFAULT 0, ended_at REAL, duration_s INTEGER,
        distance_km REAL, rpe INTEGER, feel TEXT, completed_all INTEGER, notes TEXT, guided INTEGER,
        created_at TEXT)""",
]
ALTERS = [  # migraciones aditivas (se ignoran si la columna ya existe)
    "ALTER TABLE daily_metrics ADD COLUMN target_carbs_g REAL",
    "ALTER TABLE daily_metrics ADD COLUMN target_fat_g REAL",
    "ALTER TABLE sessions ADD COLUMN postponed_at TEXT",
    "ALTER TABLE sessions ADD COLUMN postponed_to TEXT",
    "ALTER TABLE sessions ADD COLUMN postpone_reason TEXT",
    "ALTER TABLE sessions ADD COLUMN postpone_count INTEGER DEFAULT 0",
    "ALTER TABLE sessions ADD COLUMN away_seconds INTEGER DEFAULT 0",
    "ALTER TABLE sessions ADD COLUMN last_active_on TEXT",
    "ALTER TABLE sets_log ADD COLUMN slot TEXT",
    "CREATE INDEX IF NOT EXISTS idx_sets_slot ON sets_log (slot)",
]


class Result:
    __slots__ = ("rows", "cols", "lastrowid")

    def __init__(self, rows, cols, lastrowid=None):
        self.rows, self.cols, self.lastrowid = rows, cols, lastrowid


def _hrana_arg(v):
    if v is None:
        return {"type": "null"}
    if isinstance(v, bool):
        v = int(v)
    if isinstance(v, int):
        return {"type": "integer", "value": str(v)}
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return {"type": "null"}
        return {"type": "float", "value": v}
    if isinstance(v, (bytes, bytearray)):
        return {"type": "blob", "base64": base64.b64encode(bytes(v)).decode()}
    return {"type": "text", "value": str(v)}


def _hrana_val(c):
    t = c.get("type")
    if t == "null":
        return None
    if t == "integer":
        return int(c["value"])
    if t == "float":
        return float(c["value"])
    if t == "blob":
        return base64.b64decode(c.get("base64") or "")
    return c.get("value")


class DBError(RuntimeError):
    """Error de base de datos con un mensaje apto para mostrar."""


class Store:
    """Base de datos: Turso por HTTP (persistente) o SQLite local (temporal)."""

    def __init__(self):
        self.lock = threading.RLock()
        url, token = (secret("TURSO_DATABASE_URL") or "").strip(), (secret("TURSO_AUTH_TOKEN") or "").strip()
        missing = [n for n, v in (("TURSO_DATABASE_URL", url), ("TURSO_AUTH_TOKEN", token)) if not v]
        if not missing:
            self.mode = "turso"
            self.url = re.sub(r"^(libsql|wss?)://", "https://", url).rstrip("/")
            self.http = requests.Session()
            self.http.headers.update({"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
            self.reason = ""
        else:
            self.mode = "local"
            self.reason = "Faltan los secrets: " + " y ".join(missing) + "."
            self.conn = sqlite3.connect(secret("GAINS_DB_PATH", "gains_local.db"), check_same_thread=False, timeout=15)
        self.init_schema()

    @staticmethod
    def _clean(p):
        if hasattr(p, "item") and not isinstance(p, (str, bytes)):
            try:
                p = p.item()
            except Exception:
                pass
        if isinstance(p, bool):
            return int(p)
        if isinstance(p, (date, datetime)):
            return p.isoformat()
        if isinstance(p, float) and (math.isnan(p) or math.isinf(p)):
            return None
        return p

    def _turso(self, stmts):
        """Todas las sentencias en UNA petición HTTP (pipeline). Reintenta solo errores de red/5xx."""
        reqs = [{"type": "execute", "stmt": {"sql": s, "args": [_hrana_arg(v) for v in ps]}} for s, ps in stmts]
        body = {"requests": reqs + [{"type": "close"}]}
        last = None
        for attempt in range(3):
            try:
                resp = self.http.post(self.url + "/v2/pipeline", json=body, timeout=(6, 20))
            except requests.RequestException as e:
                last = e
                time.sleep(0.5 * (attempt + 1))
                continue
            if resp.status_code in (401, 403):
                raise DBError("Turso rechazó el token. Genera uno nuevo y actualiza TURSO_AUTH_TOKEN en los secrets.")
            if resp.status_code == 404:
                raise DBError("Turso no encontró la base de datos. Revisa TURSO_DATABASE_URL.")
            if resp.status_code >= 500 or resp.status_code == 429:
                last = DBError(f"Turso respondió {resp.status_code}")
                time.sleep(0.7 * (attempt + 1))
                continue
            if resp.status_code != 200:
                raise DBError(f"Turso respondió {resp.status_code}: {resp.text[:200]}")
            out = []
            for res in resp.json().get("results", [])[:len(stmts)]:
                if res.get("type") == "error":
                    raise DBError("Turso: " + str((res.get("error") or {}).get("message", res)))
                r = res["response"]["result"]
                cols = [c.get("name") for c in r.get("cols", [])]
                rows = [tuple(_hrana_val(c) for c in row) for row in r.get("rows", [])]
                lid = r.get("last_insert_rowid")
                out.append(Result(rows, cols, int(lid) if lid not in (None, "") else None))
            return out
        raise DBError(f"Sin conexión con la base de datos ({type(last).__name__ if last else 'red'}).")

    def batch(self, stmts):
        stmts = [(s, [self._clean(p) for p in (ps or [])]) for s, ps in stmts]
        if not stmts:
            return []
        with self.lock:
            if self.mode == "local":
                out = []
                try:
                    for s, ps in stmts:
                        cur = self.conn.execute(s, ps)
                        rows = [tuple(r) for r in cur.fetchall()] if cur.description else []
                        cols = [d[0] for d in cur.description] if cur.description else []
                        out.append(Result(rows, cols, cur.lastrowid))
                    self.conn.commit()
                except Exception:
                    self.conn.rollback()
                    raise
                return out
            return self._turso(stmts)

    def execute(self, sql, params=()):
        return self.batch([(sql, params)])[0]

    def init_schema(self):
        self.batch([(s, []) for s in SCHEMA])
        for s in ALTERS:
            try:
                self.execute(s)
            except Exception:
                pass
        self.execute("INSERT OR IGNORE INTO users (id, name, created_at) VALUES (?, ?, ?)", [UID, "Luis", iso()])
        r = self.execute("SELECT start_date FROM programs WHERE id=?", [PROGRAM_ID]).rows
        if not r:
            start = next_saturday(today())
            self.batch([
                ("UPDATE programs SET active=0 WHERE id<>?", [PROGRAM_ID]),
                ("INSERT INTO programs (id, user_id, name, start_date, weeks, active) VALUES (?,?,?,?,?,1)",
                 [PROGRAM_ID, UID, PROGRAM_NAME, str(start), WEEKS]),
            ])


SCHEMA_VERSION = 5  # súbelo cada vez que se agreguen tablas o columnas


@st.cache_resource(show_spinner=False)
def get_store(schema_version=SCHEMA_VERSION):
    return Store()


def db():
    return get_store(SCHEMA_VERSION)


def q(sql, params=()):
    return db().execute(sql, params).rows


def q1(sql, params=()):
    r = q(sql, params)
    return r[0] if r else None


def qdf(sql, params=()):
    rs = db().execute(sql, params)
    return pd.DataFrame(rs.rows, columns=rs.cols)


def x(sql, params=()):
    return db().execute(sql, params)


def batch(stmts):
    return db().batch(stmts)


def ver():
    return st.session_state.get("_ver", 0)


def hver():
    return st.session_state.get("_hver", 0)


def bump(hist=False):
    st.session_state["_ver"] = ver() + 1
    if hist:
        st.session_state["_hver"] = hver() + 1


def flash(kind, msg):
    st.session_state["_flash"] = (kind, msg)


def flash_show():
    f = st.session_state.pop("_flash", None)
    if f:
        {"warning": st.warning, "error": st.error, "success": st.success}.get(f[0], st.info)(f[1])


def friendly(e):
    if isinstance(e, DBError):
        return str(e)
    if isinstance(e, requests.RequestException):
        return "sin conexión con la base de datos"
    return f"{type(e).__name__}: {str(e)[:160]}"


def safe(fn):
    """Protege un callback: si algo falla, avisa y la app sigue abierta."""
    @functools.wraps(fn)
    def wrapper(*a, **k):
        try:
            return fn(*a, **k)
        except Exception as e:
            traceback.print_exc()
            flash("error", f"No se pudo guardar: {friendly(e)}. Tus datos anteriores siguen intactos; "
                           "vuelve a intentarlo.")
    return wrapper


def guarded(fn, *a):
    """Dibuja una sección; si falla, muestra un aviso con opción de reintentar en vez de romper la app."""
    try:
        fn(*a)
    except Exception as e:
        traceback.print_exc()
        st.error(f"No se pudo cargar esta sección: {friendly(e)}")
        st.button("Reintentar", key=f"retry_{fn.__name__}", **btn_w("refresh"))


# =============================================================================
# 4. AJUSTES Y PROGRAMA
# =============================================================================
DEFAULT_SETTINGS = {"unit": "kg", "auto_rest": "1", "sound": "1", "name": "Luis", "quotes": "1", "runs_per_week": "1"}


def settings():
    if "_settings" not in st.session_state:
        d = dict(DEFAULT_SETTINGS)
        for k, v in q("SELECT key, value FROM settings WHERE user_id=?", [UID]):
            d[k] = v
        st.session_state["_settings"] = d
    return st.session_state["_settings"]


def set_setting(key, value):
    x("INSERT INTO settings (user_id, key, value) VALUES (?,?,?) "
      "ON CONFLICT(user_id, key) DO UPDATE SET value=excluded.value", [UID, key, str(value)])
    settings()[key] = str(value)


def unit():
    return settings().get("unit", "kg")


def runs_target():
    try:
        return max(1, int(settings().get("runs_per_week", "1")))
    except ValueError:
        return 1


def program_start():
    if "_pstart" not in st.session_state:
        r = q1("SELECT start_date FROM programs WHERE id=?", [PROGRAM_ID])
        st.session_state["_pstart"] = date.fromisoformat(r[0]) if r and r[0] else next_saturday(today())
    return st.session_state["_pstart"]


def week_number(d, start=None):
    return (week_start_of(d) - (start or program_start())).days // 7 + 1


def plan_week_for(d):
    return min(max(week_number(d), 1), WEEKS)


def ex_cfg():
    if "_excfg" not in st.session_state:
        st.session_state["_excfg"] = {
            r[0]: dict(rest=r[1], inc=r[2], inc_unit=r[3])
            for r in q("SELECT exercise, rest_seconds, increment, inc_unit FROM exercise_config WHERE user_id=?", [UID])}
    return st.session_state["_excfg"]


def load_targets():
    if "_targets" not in st.session_state:
        st.session_state["_targets"] = {
            r[0]: dict(weight=r[1], unit=r[2], reason=r[3], set_on=r[4], status=r[5])
            for r in q("SELECT exercise, weight, unit, reason, set_on, status FROM load_targets WHERE user_id=?", [UID])}
    return st.session_state["_targets"]


def rest_for(ex):
    cfg = ex_cfg().get(ex["slot"])
    return int(cfg["rest"]) if cfg and cfg.get("rest") is not None else int(ex["rest"])


def inc_for(ex, unit_):
    cfg = ex_cfg().get(ex["slot"])
    if cfg and cfg.get("inc") and cfg.get("inc_unit") == unit_:
        return float(cfg["inc"])
    if unit_ == "kg":
        return float(ex["inc"])
    return 5.0 if ex["inc"] >= 2.5 else 2.5


def presc(ex):
    reps = f'{ex["rmin"]}–{ex["rmax"]}' if ex["rmin"] != ex["rmax"] else f'{ex["rmin"]}'
    return f'{ex["sets"]} × {reps}' + (" por lado" if ex["per_side"] else "")


def rir_txt(ex):
    return f'RIR {ex["rir_lo"]}–{ex["rir_hi"]}' if ex["rir_lo"] != ex["rir_hi"] else f'RIR {ex["rir_lo"]}'


def rest_txt(ex):
    r = rest_for(ex)
    if ex.get("rest_max") and r == ex["rest"]:
        return f'{r // 60}–{ex["rest_max"] // 60} min'
    return fmt_secs(r)


def get_targets(d):
    r = q1("SELECT target_calories, target_protein_g, target_carbs_g, target_fat_g FROM daily_metrics "
           "WHERE date<=? AND target_calories IS NOT NULL ORDER BY date DESC LIMIT 1", [str(d)])
    t = dict(cal=2700.0, prot=160.0, carbs=350.0, fat=70.0)
    if r:
        t["cal"] = float(r[0] or t["cal"])
        t["prot"] = float(r[1] or t["prot"])
        t["carbs"] = float(r[2] or t["carbs"])
        t["fat"] = float(r[3] or t["fat"])
    return t


# =============================================================================
# 5. LÓGICA PURA: sesiones, progresión doble, comparación, ejes
# =============================================================================
def summarize_sessions(df, unit_="kg"):
    """df con session_id, date, set_no, weight_kg, reps, rir -> lista de sesiones (de la más vieja a la más nueva)."""
    if df is None or len(df) == 0:
        return []
    d = df.copy()
    d["weight_kg"] = pd.to_numeric(d["weight_kg"], errors="coerce")
    d["reps"] = pd.to_numeric(d["reps"], errors="coerce")
    d = d.dropna(subset=["weight_kg", "reps"])
    if d.empty:
        return []
    d["w"] = d["weight_kg"].map(lambda k: round(kg_to_unit(float(k), unit_), 2))
    d["date"] = pd.to_datetime(d["date"])
    out = []
    for sid, g in d.groupby("session_id", sort=False):
        g = g.sort_values("set_no")
        sets = []
        for _, r in g.iterrows():
            rir = None if pd.isna(r["rir"]) else int(r["rir"])
            sets.append(dict(w=float(r["w"]), reps=int(r["reps"]), rir=rir))
        cnt = Counter(s["w"] for s in sets)
        weight = max(cnt.items(), key=lambda kv: (kv[1], kv[0]))[0]
        rirs = [s["rir"] for s in sets if s["rir"] is not None]
        top = max(s["w"] for s in sets)
        out.append(dict(
            sid=sid, date=g["date"].min().date(), sets=sets, weight=weight, n_sets=len(sets),
            reps_total=sum(s["reps"] for s in sets),
            volume=round(sum(s["w"] * s["reps"] for s in sets), 1),
            avg_rir=(sum(rirs) / len(rirs)) if rirs else None,
            top=top, top_reps=max(s["reps"] for s in sets if s["w"] == top)))
    out.sort(key=lambda s: (s["date"], str(s["sid"])))
    return out


def _fatigue(sessions):
    vols = [s["volume"] for s in sessions[-3:]]
    return len(vols) == 3 and vols[0] > vols[1] > vols[2]


def recommend(sessions, rmin, rmax, target_sets, target_rir, inc):
    """Progresión doble. Devuelve dict(action, weight, last_weight, reason, fatigue)."""
    if not sessions:
        return dict(action="no_data", weight=None, last_weight=None, fatigue=False,
                    reason=f"Primera vez: elige una carga con la que llegues a {rmin}–{rmax} repeticiones "
                           f"dejando unas {target_rir}–{target_rir + 1} en reserva.")
    last = sessions[-1]
    w = last["weight"]
    base = dict(last_weight=w, fatigue=_fatigue(sessions))
    work = [s for s in last["sets"] if abs(s["w"] - w) < 1e-6]
    n = len(work)
    reps = [s["reps"] for s in work]
    rirs = [s["rir"] for s in work]

    def keep(reason):
        return dict(action="maintain", weight=w, reason=reason, **base)

    if n < target_sets:
        return keep(f"La última vez hiciste {n} de {target_sets} series con {fmt_w(w)}. "
                    f"Completa todas antes de subir.")
    if min(reps) < rmin:
        return keep(f"Alguna serie quedó por debajo de {rmin} repeticiones; busca {rmin} o más en todas.")
    if any(r is not None and r < target_rir for r in rirs):
        return keep(f"Alguna serie terminó más cerca del fallo que RIR {target_rir}. Consolida esta carga.")
    if all(r >= rmax for r in reps):
        if any(r is None for r in rirs):
            return keep(f"Llegaste a {rmax} repeticiones, pero falta el RIR de alguna serie. "
                        f"Confirma que te quedaban {target_rir} o más antes de subir.")
        return dict(action="increase", weight=round(w + inc, 2), reason=(
            f"Hiciste {rmax} repeticiones en las {n} series con RIR {target_rir} o más."), **base)
    top = sum(r >= rmax for r in reps)
    return keep(f"{top} de {n} series llegaron a {rmax}. Busca el tope en todas para subir.")


def session_from_sets(sets):
    sets = [dict(w=float(z["w"]), reps=int(z["reps"]), rir=z["rir"]) for z in sets]
    if not sets:
        return None
    cnt = Counter(z["w"] for z in sets)
    return dict(sets=sets, weight=max(cnt.items(), key=lambda kv: (kv[1], kv[0]))[0])


def overload_check(session, rmin, rmax, target_sets, target_rir):
    w = session["weight"]
    work = [z for z in session["sets"] if abs(z["w"] - w) < 1e-6]
    n = len(work)
    reps = [z["reps"] for z in work]
    rirs = [z["rir"] for z in work]
    at_top = sum(r >= rmax for r in reps)
    checks = [
        (f"{min(n, target_sets)} de {target_sets} series con {fmt_w(w)}", n >= target_sets),
        (f"Todas con {rmin} repeticiones o más", bool(reps) and min(reps) >= rmin),
        (f"{min(at_top, target_sets)} de {target_sets} series en el tope de {rmax}", n >= target_sets and at_top >= n),
        (f"RIR {target_rir} o más en todas", bool(rirs) and all(r is not None and r >= target_rir for r in rirs)),
    ]
    return dict(weight=w, ready=all(ok for _, ok in checks), checks=checks, at_top=at_top, n=n)


def nice_range(vals, min_span_frac=0.12):
    vals = [float(v) for v in vals if v is not None and not (isinstance(v, float) and math.isnan(v))]
    if not vals:
        return [0, 1]
    lo, hi = min(vals), max(vals)
    span = max(hi - lo, abs(hi) * min_span_frac, 1.0)
    pad = span * 0.35
    return [max(0.0, lo - pad), hi + pad]


def tick_subset(dates, max_ticks=6):
    ds = sorted(set(pd.to_datetime(list(dates))))
    if not ds:
        return []
    step = max(1, math.ceil(len(ds) / max_ticks))
    ticks = ds[::step]
    if ds[-1] not in ticks:
        ticks.append(ds[-1])
    return ticks


def run_elapsed(r, now_ts):
    """Segundos de carrera efectivos (sin pausas)."""
    if r.get("started_at") is None:
        return 0.0
    end = r.get("ended_at") or r.get("paused_at") or now_ts
    return max(0.0, float(end) - float(r["started_at"]) - float(r.get("paused_total") or 0))


# =============================================================================
# 6. CRONÓMETRO DE DESCANSO (persistente, con marcas de tiempo)
# =============================================================================
_TCOLS = ["state", "started_at", "duration", "remaining", "label", "set_id", "ended_at"]
TIMER_SQL = "SELECT state, started_at, duration, remaining, label, set_id, ended_at FROM rest_timer WHERE user_id=?"


def timer_from_rows(rows):
    if not rows:
        return dict(state="idle", started_at=None, duration=0, remaining=0.0, label="", set_id=None, ended_at=None)
    t = dict(zip(_TCOLS, rows[0]))
    t["duration"] = int(t["duration"] or 0)
    t["remaining"] = float(t["remaining"] or 0)
    t["state"] = t["state"] or "idle"
    return t


def timer_row():
    return timer_from_rows(q(TIMER_SQL, [UID]))


def timer_remaining(t, now_ts):
    if t["state"] in ("running", "done") and t["started_at"] is not None:
        return t["duration"] - (now_ts - t["started_at"])
    if t["state"] == "paused":
        return t["remaining"]
    return 0.0


def timer_upsert(t):
    return ("INSERT INTO rest_timer (user_id, state, started_at, duration, remaining, label, set_id, ended_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET state=excluded.state, "
            "started_at=excluded.started_at, duration=excluded.duration, remaining=excluded.remaining, "
            "label=excluded.label, set_id=excluded.set_id, ended_at=excluded.ended_at, updated_at=excluded.updated_at",
            [UID, t["state"], t["started_at"], int(t["duration"] or 0), float(t["remaining"] or 0),
             t["label"], t["set_id"], t["ended_at"], iso()])


def timer_close_stmts(t, n):
    """Sentencias para cerrar el descanso activo y guardar su duración real en la serie."""
    if t["state"] == "idle":
        return []
    if t["state"] == "paused":
        elapsed = t["duration"] - t["remaining"]
    else:
        elapsed = n - (t["started_at"] or n)
    out = []
    if t["set_id"]:
        out.append(("UPDATE sets_log SET rest_actual=? WHERE id=?", [int(round(max(0, min(elapsed, 3600)))), t["set_id"]]))
    t2 = dict(t, state="idle", remaining=0.0, ended_at=n)
    out.append(timer_upsert(t2))
    return out


def timer_view(n=None):
    n = n or time.time()
    t = timer_row()
    if t["state"] == "running":
        rem = timer_remaining(t, n)
        if rem <= 0:
            t["state"], t["ended_at"] = "done", t["started_at"] + t["duration"]
            x(*timer_upsert(t))
            rem = 0.0
        t["rem"] = rem
    elif t["state"] == "paused":
        t["rem"] = t["remaining"]
    else:
        t["rem"] = 0.0
    return t


# =============================================================================
# 7. CARGA DE DATOS (cachés versionadas)
# =============================================================================
_SET_COLS = ["session_id", "date", "exercise", "slot", "set_no", "weight_kg", "reps", "rir", "status", "rest_actual", "source"]


def _empty_sets():
    return pd.DataFrame(columns=_SET_COLS)


def _legacy_df(names=None):
    try:
        if names:
            ph = ",".join("?" for _ in names)
            df = qdf(f"SELECT date, exercise, sets, reps, weight_kg FROM workouts WHERE exercise IN ({ph})", list(names))
        else:
            df = qdf("SELECT date, exercise, sets, reps, weight_kg FROM workouts")
    except Exception:
        return _empty_sets()
    if df.empty:
        return _empty_sets()
    df["sets"] = pd.to_numeric(df["sets"], errors="coerce").fillna(1).astype(int).clip(lower=1, upper=20)
    df = df.loc[df.index.repeat(df["sets"])].reset_index(drop=True)
    df["session_id"] = "legacy|" + df["date"].astype(str) + "|" + df["exercise"].map(slug)
    df["set_no"] = df.groupby("session_id").cumcount() + 1
    df["rir"] = float("nan")
    df["status"] = "completed"
    df["rest_actual"] = float("nan")
    df["slot"] = None
    df["source"] = "legacy"
    return df[_SET_COLS]


def _app_sets(where="", params=()):
    df = qdf("SELECT session_id, date, exercise, slot, set_no, weight_kg, reps, rir, status, rest_actual FROM sets_log "
             "WHERE user_id=? AND status='completed' " + where, [UID] + list(params))
    if df.empty:
        return _empty_sets()
    df["source"] = "app"
    return df[_SET_COLS]


def _concat(frames):
    frames = [f for f in frames if f is not None and not f.empty]
    if not frames:
        return _empty_sets()
    df = pd.concat(frames, ignore_index=True)
    for c in ("weight_kg", "reps", "rir", "set_no", "rest_actual"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["date"] = pd.to_datetime(df["date"])
    return df


@st.cache_data(ttl=300, show_spinner=False)
def slot_history(slot, exclude_sid, hv):
    return _concat([_app_sets("AND slot=? AND session_id<>?", [slot, exclude_sid])])


@st.cache_data(ttl=300, show_spinner=False)
def name_history(names, exclude_sid, hv):
    ph = ",".join("?" for _ in names)
    return _concat([_app_sets(f"AND exercise IN ({ph}) AND session_id<>?", list(names) + [exclude_sid]),
                    _legacy_df(list(names))])


@st.cache_data(ttl=120, show_spinner=False)
def all_sets_df(hv):
    return _concat([_app_sets(), _legacy_df()])


@st.cache_data(ttl=120, show_spinner=False)
def meals_daily_df(v):
    df = qdf("SELECT date, SUM(calories) AS cal, SUM(protein_g) AS prot, SUM(carbs_g) AS carbs, SUM(fat_g) AS fat "
             "FROM meals GROUP BY date ORDER BY date")
    if not df.empty:
        df["date"] = pd.to_datetime(df["date"])
    return df


@st.cache_data(ttl=120, show_spinner=False)
def meals_on(v, d_str):
    return q("SELECT id, description, calories, protein_g, carbs_g, fat_g FROM meals WHERE date=? ORDER BY id", [d_str])


@st.cache_data(ttl=300, show_spinner=False)
def frequent_meals(v):
    rows = q("SELECT description, calories, protein_g, carbs_g, fat_g, date FROM meals WHERE description IS NOT NULL "
             "AND description<>'' ORDER BY date DESC, id DESC LIMIT 200")
    seen, cnt = {}, Counter()
    for desc, cal, p, c, f, _ in rows:
        k = desc.strip().lower()
        cnt[k] += 1
        if k not in seen:
            seen[k] = (desc.strip(), float(cal or 0), float(p or 0), float(c or 0), float(f or 0))
    return [seen[k] for k, _ in cnt.most_common(6)]


_RUN_COLS = ["id", "date", "plan_week", "status", "started_at", "paused_at", "paused_total", "ended_at", "duration_s",
             "distance_km", "rpe", "feel", "completed_all", "notes", "guided"]


@st.cache_data(ttl=20, show_spinner=False)
def runs_list(v):
    rows = q("SELECT " + ", ".join(_RUN_COLS) + " FROM runs WHERE user_id=? ORDER BY date, created_at", [UID])
    return [dict(zip(_RUN_COLS, r)) for r in rows]


def active_run(v=None, fresh=False):
    if fresh:
        rows = q("SELECT " + ", ".join(_RUN_COLS) + " FROM runs WHERE user_id=? AND status IN ('in_progress','to_log') "
                 "ORDER BY created_at DESC LIMIT 1", [UID])
        return dict(zip(_RUN_COLS, rows[0])) if rows else None
    return next((r for r in reversed(runs_list(v)) if r["status"] in ("in_progress", "to_log")), None)


# =============================================================================
# 8. ESTADO DEL GYM: rotación semanal y reglas
# =============================================================================
_GCOLS = ["id", "date", "day_key", "status", "started_at", "finished_at", "postponed_at", "postpone_reason",
          "last_active_on", "away_seconds", "done_sets"]


def _gym_rows_raw(ws_str):
    return q("SELECT s.id, s.date, s.day_key, s.status, s.started_at, s.finished_at, s.postponed_at, s.postpone_reason, "
             "s.last_active_on, COALESCE(s.away_seconds,0), "
             "(SELECT COUNT(*) FROM sets_log l WHERE l.session_id=s.id AND l.status IN ('completed','skipped')) "
             "FROM sessions s WHERE s.user_id=? AND s.program_id=? AND "
             "(s.date>=? OR s.status IN ('in_progress','postponed') OR s.last_active_on>=?) "
             "ORDER BY s.date, s.started_at", [UID, PROGRAM_ID, ws_str, ws_str])


@st.cache_data(ttl=20, show_spinner=False)
def _gym_rows(v, ws_str):
    return _gym_rows_raw(ws_str)


def gym_state(d=None, fresh=False):
    """Qué toca hoy. Reglas:
    * La semana (sábado-viernes) se recorre en orden: Push, Pull, Legs, Upper, Arms & Delts.
    * Una sola sesión de gym por día: la que empezaste, retomaste o en la que registraste series hoy.
    * Solo una sesión abierta a la vez (en curso o pausada).
    """
    d = d or today()
    ws = week_start_of(d)
    rows = _gym_rows_raw(str(ws)) if fresh else _gym_rows(ver(), str(ws))
    ss = []
    for r in rows:
        s = dict(zip(_GCOLS, r))
        s["day"] = DAY.get(s["day_key"])
        if not s["day"]:
            continue
        s["d"] = date.fromisoformat(s["date"])
        s["perf"] = date.fromisoformat(s["last_active_on"]) if s["last_active_on"] else s["d"]
        s["total"] = sum(e["sets"] for e in s["day"]["exercises"])
        ss.append(s)
    we = ws + timedelta(days=6)
    week = [s for s in ss if ws <= s["d"] <= we]
    done = {s["day_key"] for s in week if s["status"] == "finished"}
    active = max((s for s in ss if s["status"] == "in_progress"), key=lambda s: (s["perf"], s["d"]), default=None)
    paused = [s for s in ss if s["status"] == "postponed"]
    todays = [s for s in ss if s["d"] == d or s["perf"] == d]
    today_s = active if (active and active in todays) else (todays[-1] if todays else None)
    taken = done | {s["day_key"] for s in week if s["status"] in ("in_progress", "postponed")}
    remaining = [x_["slug"] for x_ in DAYS if x_["slug"] not in taken]
    if active:
        block = f'Tienes {active["day"]["name"]} en curso. Termínala o pausa antes de empezar otra.'
    elif today_s:
        block = f'Hoy ya registraste {today_s["day"]["name"]}. Solo se permite una sesión de gym por día.'
    elif paused:
        block = (f'Tienes {paused[0]["day"]["name"]} pausada desde el {dia_corto(paused[0]["d"])}. '
                 f'Retómala o termínala así antes de empezar otra.')
    else:
        block = ""
    return dict(ws=ws, week=week, done=done, active=active, paused=paused, today=today_s, remaining=remaining,
                next=remaining[0] if remaining else None, all=ss, block=block)


def session_active_seconds(sess, end=None):
    st_ = parse_iso(sess.get("started_at"))
    if not st_:
        return 0
    en = end or parse_iso(sess.get("finished_at")) or now()
    return max(0.0, (en - st_).total_seconds() - int(sess.get("away_seconds") or 0))


def session_sets(sid):
    df = qdf("SELECT id, exercise, slot, set_no, weight_kg, reps, rir, status, finished_at, rest_seconds, "
             "rest_actual, notes FROM sets_log WHERE session_id=? ORDER BY slot, set_no", [sid])
    for c in ("set_no", "weight_kg", "reps", "rir", "rest_seconds", "rest_actual"):
        if c in df:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def _s(v):
    try:
        if v is None or pd.isna(v):
            return ""
    except Exception:
        pass
    return str(v)


def logged_map(sets_df, slot, u):
    m = {}
    if sets_df is None or sets_df.empty:
        return m
    for _, r in sets_df[sets_df["slot"] == slot].iterrows():
        m[int(r["set_no"])] = dict(
            id=_s(r["id"]), w=round(kg_to_unit(0.0 if pd.isna(r["weight_kg"]) else float(r["weight_kg"]), u), 2),
            reps=0 if pd.isna(r["reps"]) else int(r["reps"]),
            rir=None if pd.isna(r["rir"]) else int(r["rir"]), status=_s(r["status"]), notes=_s(r["notes"]),
            finished_at=_s(r["finished_at"]),
            rest_actual=None if pd.isna(r["rest_actual"]) else float(r["rest_actual"]))
    return m


def set_stmt(rid, sid, slot, name, n, w, u, reps, rir, status, note, rest):
    wkg = round(unit_to_kg(float(w), u), 3)
    return ("INSERT INTO sets_log (id, user_id, session_id, date, exercise, slot, set_no, weight, unit, weight_kg, reps, "
            "rir, status, finished_at, rest_seconds, notes, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET weight=excluded.weight, unit=excluded.unit, weight_kg=excluded.weight_kg, "
            "reps=excluded.reps, rir=excluded.rir, notes=excluded.notes, status=excluded.status, "
            "updated_at=excluded.updated_at, finished_at=COALESCE(sets_log.finished_at, excluded.finished_at), "
            "rest_seconds=COALESCE(sets_log.rest_seconds, excluded.rest_seconds)",
            [rid, UID, sid, str(today()), name, slot, int(n), float(w), u, wkg, int(reps),
             None if rir is None else int(rir), status, iso(), int(rest or 0), note, iso(), iso()])


def set_rid(sid, slot, n):
    return f"{sid}|{slug(slot)}|{n}"


# =============================================================================
# 9. CALLBACKS (todos protegidos con @safe)
# =============================================================================
def go_nav(key):
    st.session_state["nav"] = NAV_BY_KEY[key]


@safe
def cb_go(key):
    go_nav(key)


@safe
def cb_start_session(day_slug, go=True, extra=False):
    """Empieza una sesión. Con extra=True (botón "Empezar otra rutina hoy") se permite una segunda
    sesión en el mismo día, pero nunca mientras haya otra en curso o pausada."""
    d = today()
    G = gym_state(d, fresh=True)                     # se revisa contra la base, no contra la caché
    if G["active"] or G["paused"] or (G["block"] and not extra):
        flash("warning", G["block"])
        bump()
        return
    if day_slug not in G["remaining"]:
        flash("warning", f'{DAY[day_slug]["name"]} ya está hecha esta semana.')
        return
    used = {r[0] for r in q("SELECT id FROM sessions WHERE id=? OR id LIKE ?", [f"b2|{d}", f"b2|{d}|%"])}
    sid = f"b2|{d}"
    k = 2
    while sid in used:                               # segunda rutina del día: id propio, nunca pisa la anterior
        sid = f"b2|{d}|{k}"
        k += 1
    x("INSERT OR IGNORE INTO sessions (id, user_id, program_id, date, week_no, day_key, day_name, started_at, status, "
      "last_active_on) VALUES (?,?,?,?,?,?,?,?, 'in_progress', ?)",
      [sid, UID, PROGRAM_ID, str(d), week_number(d), day_slug, DAY[day_slug]["name"], iso(), str(d)])
    bump(True)
    if go:
        go_nav("gym")


@safe
def cb_change_day(sid, day_slug):
    """Cambia la sesión de hoy por otra pendiente, solo si aún no hay series registradas."""
    n = q1("SELECT COUNT(*) FROM sets_log WHERE session_id=?", [sid])
    if n and n[0]:
        flash("warning", "Ya registraste series en esta sesión; termínala o pausa antes de cambiar.")
        return
    x("UPDATE sessions SET day_key=?, day_name=? WHERE id=?", [day_slug, DAY[day_slug]["name"], sid])
    st.session_state.pop(f"pick_{sid}", None)
    bump(True)


@safe
def cb_finish_session(sid):
    t = timer_row()
    batch(timer_close_stmts(t, time.time()) +
          [("UPDATE sessions SET status='finished', finished_at=?, last_active_on=? WHERE id=?", [iso(), str(today()), sid])])
    bump(True)
    st.toast("Entrenamiento terminado")


@safe
def cb_pause_session(sid):
    S = st.session_state
    reason = S.get("pp_reason") or POSTPONE_REASONS[0]
    note = (S.get("pp_note") or "").strip()
    text = f"Pausada ({reason})" + (f": {note}" if note else "")
    t = timer_row()
    batch(timer_close_stmts(t, time.time()) + [(
        "UPDATE sessions SET status='postponed', postponed_at=?, postpone_reason=?, last_active_on=?, "
        "postpone_count=COALESCE(postpone_count,0)+1, "
        "notes=CASE WHEN notes IS NULL OR notes='' THEN ? ELSE notes || ' | ' || ? END WHERE id=?",
        [iso(), reason, str(today()), text, text, sid])])
    bump(True)
    flash("success", "Sesión pausada con todo lo que hiciste. Podrás retomarla desde mañana.")


@safe
def cb_resume_session(sid):
    d = today()
    G = gym_state(d, fresh=True)
    other_today = G["today"] and G["today"]["id"] != sid
    if other_today:
        flash("warning", f'Hoy ya registraste {G["today"]["day"]["name"]}. Podrás retomar esta sesión mañana.')
        bump()
        return
    if G["active"] and G["active"]["id"] != sid:
        flash("warning", G["block"])
        return
    sess = next((s for s in G["all"] if s["id"] == sid), None)
    if not sess:
        return
    away = 0
    pa = parse_iso(sess.get("postponed_at"))
    if sess["status"] == "postponed" and pa:
        away = int(max(0, (now() - pa).total_seconds()))
    x("UPDATE sessions SET status='in_progress', finished_at=NULL, last_active_on=?, "
      "away_seconds=COALESCE(away_seconds,0)+? WHERE id=?", [str(d), away, sid])
    bump(True)
    go_nav("gym")


@safe
def cb_close_pending(sid):
    """Da por terminada una sesión abierta con lo que se alcanzó a hacer (no consume el día de hoy)."""
    r = q1("SELECT MAX(finished_at) FROM sets_log WHERE session_id=?", [sid])
    s = q1("SELECT postponed_at, started_at FROM sessions WHERE id=?", [sid])
    end = (r[0] if r and r[0] else None) or (s[0] if s else None) or iso()
    x("UPDATE sessions SET status='finished', finished_at=? WHERE id=?", [end, sid])
    bump(True)
    st.toast("Sesión cerrada con lo que alcanzaste a hacer")


@safe
def cb_reopen_session(sid):
    G = gym_state(today(), fresh=True)
    if G["active"]:
        flash("warning", G["block"])
        return
    x("UPDATE sessions SET status='in_progress', finished_at=NULL, last_active_on=? WHERE id=?", [str(today()), sid])
    bump(True)


@safe
def cb_pick(sid, slots, step=0):
    key = f"pick_{sid}"
    cur = st.session_state.get(key, slots[0])
    i = slots.index(cur) if cur in slots else 0
    st.session_state[key] = slots[max(0, min(len(slots) - 1, i + step))]


@safe
def cb_save_set(rid, sid, slot, name, n, status, rest, rir_default):
    S = st.session_state
    u = unit()
    w = float(S.get(f"w_{rid}") or 0.0)
    reps = int(S.get(f"r_{rid}") or 0)
    rir = S.get(f"i_{rid}")
    rir = rir_default if rir is None else int(rir)
    note = (S.get(f"n_{rid}") or "").strip()
    if status == "completed" and reps <= 0:
        st.toast("Escribe las repeticiones antes de completar la serie.")
        return
    res = batch([("SELECT status FROM sessions WHERE id=?", [sid]),
                 ("SELECT status FROM sets_log WHERE id=?", [rid]),
                 (TIMER_SQL, [UID])])
    if not res[0].rows or res[0].rows[0][0] != "in_progress":
        flash("warning", "Esta sesión ya no está en curso; la serie no se guardó.")
        bump(True)
        return
    prev = res[1].rows[0][0] if res[1].rows else None
    t = timer_from_rows(res[2].rows)
    n_ts = time.time()
    is_new = status == "completed" and prev != "completed"
    stmts = [set_stmt(rid, sid, slot, name, n, w, u, reps, rir, status, note, rest),
             ("UPDATE sessions SET last_active_on=? WHERE id=?", [str(today()), sid])]
    if is_new:
        stmts += timer_close_stmts(t, n_ts)
        if settings().get("auto_rest", "1") == "1" and rest > 0:
            stmts.append(timer_upsert(dict(state="running", started_at=n_ts, duration=int(rest), remaining=float(rest),
                                           label=f"Descanso después de la serie {n}", set_id=rid, ended_at=None)))
    batch(stmts)
    S.pop(f"edit_{rid}", None)
    bump(True)
    st.toast(f"Serie {n} {'guardada' if status == 'completed' else 'omitida'}")


@safe
def cb_edit_set(rid, row, rir_default):
    S = st.session_state
    S[f"edit_{rid}"] = True
    S[f"w_{rid}"] = float(row["w"])
    S[f"r_{rid}"] = int(row["reps"])
    S[f"i_{rid}"] = int(row["rir"]) if row["rir"] is not None else rir_default
    S[f"n_{rid}"] = row.get("notes") or ""


@safe
def cb_cancel_edit(rid):
    st.session_state.pop(f"edit_{rid}", None)


@safe
def cb_delete_set(rid):
    x("DELETE FROM sets_log WHERE id=?", [rid])
    for k in (f"w_{rid}", f"r_{rid}", f"i_{rid}", f"n_{rid}", f"edit_{rid}"):
        st.session_state.pop(k, None)
    bump(True)
    st.toast("Serie borrada")


@safe
def cb_add_extra(key):
    st.session_state[key] = st.session_state.get(key, 0) + 1


@safe
def cb_use_weight(slot, w, rec_w, last_w, action, reason, cur_rid):
    u = unit()
    status = "accepted" if rec_w is not None and abs(w - rec_w) < 1e-6 else "modified"
    batch([
        ("INSERT INTO load_targets (user_id, exercise, weight, unit, reason, set_on, status) VALUES (?,?,?,?,?,?,?) "
         "ON CONFLICT(user_id, exercise) DO UPDATE SET weight=excluded.weight, unit=excluded.unit, "
         "reason=excluded.reason, set_on=excluded.set_on, status=excluded.status",
         [UID, slot, w, u, reason, str(today()), status]),
        ("INSERT INTO progression_log (user_id, date, exercise, action, last_weight, suggested_weight, accepted_weight, "
         "unit, reason) VALUES (?,?,?,?,?,?,?,?,?)", [UID, str(today()), slot, action, last_w, rec_w, w, u, reason]),
    ])
    load_targets()[slot] = dict(weight=w, unit=u, reason=reason, set_on=str(today()), status=status)
    if cur_rid:
        st.session_state[f"w_{cur_rid}"] = float(w)
    st.toast(f"Carga de hoy: {fmt_w(w)} {u}")


@safe
def cb_timer(action, duration=0, label="Descanso"):
    n = time.time()
    t = timer_row()
    if action == "start":
        batch(timer_close_stmts(t, n) + [timer_upsert(dict(
            state="running", started_at=n, duration=int(max(5, duration)), remaining=float(duration),
            label=label, set_id=None, ended_at=None))])
    elif action == "finish":
        batch(timer_close_stmts(t, n))
    elif action in ("plus", "minus") and t["state"] in ("running", "done"):
        delta = 30 if action == "plus" else -15
        rem = timer_remaining(t, n) + delta
        t["duration"] = int(max(5, t["duration"] + delta))
        t["state"] = "running" if rem > 0 else "done"
        x(*timer_upsert(t))


# --- running ------------------------------------------------------------------
@safe
def cb_run_start(plan_week):
    if active_run(fresh=True):
        flash("warning", "Ya tienes una carrera en curso.")
        bump()
        return
    d = today()
    rid = f"run|{d}|{int(time.time())}"
    x("INSERT OR IGNORE INTO runs (id, user_id, program_id, date, plan_week, status, started_at, paused_total, guided, "
      "created_at) VALUES (?,?,?,?,?, 'in_progress', ?, 0, 1, ?)", [rid, UID, PROGRAM_ID, str(d), int(plan_week), time.time(), iso()])
    bump()
    go_nav("run")


@safe
def cb_run_pause(rid):
    x("UPDATE runs SET paused_at=? WHERE id=? AND paused_at IS NULL", [time.time(), rid])
    bump()


@safe
def cb_run_resume(rid):
    x("UPDATE runs SET paused_total=COALESCE(paused_total,0) + (? - paused_at), paused_at=NULL "
      "WHERE id=? AND paused_at IS NOT NULL", [time.time(), rid])
    bump()


@safe
def cb_run_finish(rid):
    x("UPDATE runs SET status='to_log', ended_at=COALESCE(paused_at, ?) WHERE id=?", [time.time(), rid])
    bump()


@safe
def cb_run_cancel(rid):
    x("DELETE FROM runs WHERE id=? AND status<>'finished'", [rid])
    bump()
    st.toast("Carrera descartada")


@safe
def cb_run_save(rid):
    S = st.session_state
    km = float(S.get("rl_km") or 0)
    mins = float(S.get("rl_min") or 0)
    if km <= 0 or mins <= 0:
        flash("warning", "Escribe la distancia y el tiempo para guardar la carrera.")
        return
    x("UPDATE runs SET status='finished', distance_km=?, duration_s=?, rpe=?, feel=?, completed_all=?, notes=? WHERE id=?",
      [km, int(round(mins * 60)), int(S.get("rl_rpe", 5)), S.get("rl_feel") or RUN_FEEL[0],
       1 if S.get("rl_all", True) else 0, (S.get("rl_notes") or "").strip(), rid])
    for k in ("rl_km", "rl_min", "rl_rpe", "rl_feel", "rl_notes", "rl_all"):
        S.pop(k, None)
    bump()
    st.toast(f"Carrera guardada: {fmt_w(km)} km")


@safe
def cb_run_manual():
    S = st.session_state
    km = float(S.get("rm_km") or 0)
    mins = float(S.get("rm_min") or 0)
    if km <= 0 or mins <= 0:
        flash("warning", "Escribe la distancia y el tiempo para guardar la carrera.")
        return
    d = S.get("rm_date") or today()
    sig = (str(d), km, mins)
    if S.get("_rm_last") == sig:                       # doble toque: no duplica
        return
    rid = f"run|manual|{time.time_ns()}"
    x("INSERT INTO runs (id, user_id, program_id, date, plan_week, status, duration_s, distance_km, rpe, feel, "
      "completed_all, notes, guided, created_at) VALUES (?,?,?,?,?, 'finished', ?,?,?,?,?,?,0,?)",
      [rid, UID, PROGRAM_ID, str(d), int(S.get("rm_week") or plan_week_for(d)), int(round(mins * 60)), km,
       int(S.get("rm_rpe", 5)), S.get("rm_feel") or RUN_FEEL[0], 1, (S.get("rm_notes") or "").strip(), iso()])
    S["_rm_last"] = sig
    bump()
    st.toast(f"Carrera guardada: {fmt_w(km)} km")


@safe
def cb_run_delete(rid):
    x("DELETE FROM runs WHERE id=?", [rid])
    bump()


# --- comida -------------------------------------------------------------------
def new_meal_id():
    return time.time_ns() // 1000                      # entero de 16 dígitos, único por toque


@safe
def cb_meal_day(delta):
    S = st.session_state
    d = (S.get("meal_date") or today()) + timedelta(days=delta)
    S["meal_date"] = min(d, today())


@safe
def cb_save_pending_meal():
    S = st.session_state
    p = S.get("pending_meal")
    if not p:
        return
    vals = [float(S.get(k) or 0) for k in ("pm_cal", "pm_p", "pm_c", "pm_f")]
    desc = (S.get("pm_desc") or p["desc"]).strip() or "Comida"
    x("INSERT OR IGNORE INTO meals (id, date, description, calories, protein_g, carbs_g, fat_g) VALUES (?,?,?,?,?,?,?)",
      [p["id"], p["date"], desc, *vals])
    S.pop("pending_meal", None)
    S["meal_text"] = ""
    bump()
    st.toast(f"Comida guardada: {vals[0]:.0f} kcal")


@safe
def cb_discard_meal():
    st.session_state.pop("pending_meal", None)


@safe
def cb_save_manual_meal():
    S = st.session_state
    desc = (S.get("mm_desc") or "").strip() or "Comida"
    vals = [float(S.get(k) or 0) for k in ("mm_cal", "mm_p", "mm_c", "mm_f")]
    if vals[0] <= 0:
        flash("warning", "Escribe al menos las calorías.")
        return
    d = str(S.get("meal_date") or today())
    sig = (d, desc, *vals)
    if S.get("_mm_last") == sig and time.time() - S.get("_mm_last_t", 0) < 8:
        return
    x("INSERT OR IGNORE INTO meals (id, date, description, calories, protein_g, carbs_g, fat_g) VALUES (?,?,?,?,?,?,?)",
      [new_meal_id(), d, desc, *vals])
    S["_mm_last"], S["_mm_last_t"] = sig, time.time()
    S["mm_desc"] = ""
    for k in ("mm_cal", "mm_p", "mm_c", "mm_f"):
        S[k] = 0.0
    bump()
    st.toast("Comida guardada")


@safe
def cb_repeat_meal(desc, cal, p, c, f):
    S = st.session_state
    d = str(S.get("meal_date") or today())
    sig = (d, desc)
    if S.get("_rep_last") == sig and time.time() - S.get("_rep_last_t", 0) < 5:
        return
    x("INSERT OR IGNORE INTO meals (id, date, description, calories, protein_g, carbs_g, fat_g) VALUES (?,?,?,?,?,?,?)",
      [new_meal_id(), d, desc, cal, p, c, f])
    S["_rep_last"], S["_rep_last_t"] = sig, time.time()
    bump()
    st.toast(f"Agregado: {desc}")


@safe
def cb_delete_meal(mid):
    x("DELETE FROM meals WHERE id=?", [int(mid)])
    bump()
    st.toast("Comida borrada")


@safe
def cb_save_goals():
    S = st.session_state
    # Solo metas: el sueño de ese día (si existía) no se toca.
    x("INSERT INTO daily_metrics (date, target_calories, target_protein_g, target_carbs_g, target_fat_g) "
      "VALUES (?,?,?,?,?) ON CONFLICT(date) DO UPDATE SET target_calories=excluded.target_calories, "
      "target_protein_g=excluded.target_protein_g, target_carbs_g=excluded.target_carbs_g, "
      "target_fat_g=excluded.target_fat_g",
      [str(today()), float(S["g_cal"]), float(S["g_prot"]), float(S["g_carbs"]), float(S["g_fat"])])
    bump()
    st.toast("Metas guardadas")


# --- ajustes ------------------------------------------------------------------
@safe
def cb_pref(key, widget_key, as_flag=False):
    v = st.session_state.get(widget_key)
    set_setting(key, ("1" if v else "0") if as_flag else v)


@safe
def cb_unit_change():
    set_setting("unit", st.session_state.get("cfg_unit", "kg"))
    for k in [k for k in list(st.session_state.keys()) if str(k).startswith(("w_", "tw_"))]:
        st.session_state.pop(k, None)
    st.session_state.pop("_targets", None)
    bump(True)


@safe
def cb_save_program():
    start = week_start_of(st.session_state["cfg_start"])
    x("UPDATE programs SET start_date=? WHERE id=?", [str(start), PROGRAM_ID])
    st.session_state["_pstart"] = start
    bump(True)
    st.toast(f"El bloque empieza el sábado {start.day} de {MESES[start.month - 1]}")


# =============================================================================
# 10. IA (Gemini) — análisis de comidas
# =============================================================================
class FoodItem(BaseModel):
    name: str
    calories: float
    protein_g: float
    carbs_g: float
    fat_g: float


class MealEstimate(BaseModel):
    items: list[FoodItem]
    total_calories: float
    total_protein_g: float
    total_carbs_g: float
    total_fat_g: float


class QuotaError(RuntimeError):
    pass


def ai_client():
    key = secret("GEMINI_API_KEY")
    return genai.Client(api_key=key) if (key and genai is not None) else None


def _retry_seconds(err_text):
    m = re.search(r"retryDelay['\"]?\s*:\s*['\"]?(\d+(?:\.\d+)?)s", err_text)
    if m:
        return float(m.group(1))
    m = re.search(r"retry in (?:(\d+)h)?(?:(\d+)m)?(?:([\d.]+)s)?", err_text)
    if m and any(m.groups()):
        h, mi, se = (float(g) if g else 0.0 for g in m.groups())
        return h * 3600 + mi * 60 + se
    return None


@st.cache_data(ttl=7 * 24 * 3600, show_spinner=False, max_entries=500)
def _parse_meal_cached(text_norm, models_csv):
    client = ai_client()
    if client is None:
        raise RuntimeError("Falta GEMINI_API_KEY en los secrets (o la librería google-genai). Usa el registro manual.")
    prompt = (f"Estima calorías y macros de esta comida para un registro de hipertrofia: '{text_norm}'. "
              "Desglosa por ingrediente con porciones realistas si no se especifican.")
    candidates = [m.strip() for m in models_csv.split(",") if m.strip()]
    last_err, quota_models, waits = None, [], []
    for model_name in candidates:
        for attempt in range(2):
            try:
                resp = client.models.generate_content(
                    model=model_name, contents=prompt,
                    config=dict(response_mime_type="application/json", response_schema=MealEstimate, temperature=0.1))
                est = MealEstimate.model_validate_json(resp.text)
                if est.items:
                    est.total_calories = round(sum(i.calories for i in est.items), 1)
                    est.total_protein_g = round(sum(i.protein_g for i in est.items), 1)
                    est.total_carbs_g = round(sum(i.carbs_g for i in est.items), 1)
                    est.total_fat_g = round(sum(i.fat_g for i in est.items), 1)
                return est.model_dump()
            except Exception as e:
                last_err, txt = e, str(e)
                if "429" in txt or "RESOURCE_EXHAUSTED" in txt:
                    wait = _retry_seconds(txt)
                    if "PerDay" in txt or (wait is not None and wait > 60) or attempt == 1:
                        quota_models.append(model_name)
                        if wait:
                            waits.append(wait)
                        break
                    time.sleep(min(wait or 2, 8))
                    continue
                if "503" in txt or "UNAVAILABLE" in txt:
                    time.sleep(2)
                    continue
                break
    if quota_models and len(quota_models) == len(candidates):
        when = f" Se renueva en aproximadamente {hms(min(waits))}." if waits else ""
        raise QuotaError(f"Se agotó la cuota gratuita de Gemini por hoy.{when} Mientras tanto usa el registro manual "
                         "o las comidas frecuentes.")
    raise RuntimeError(f"La IA no respondió ({type(last_err).__name__}). Usa el registro manual.")


def parse_meal(text):
    models = secret("GEMINI_MODELS", "gemini-flash-latest,gemini-flash-lite-latest")
    return MealEstimate.model_validate(_parse_meal_cached(re.sub(r"\s+", " ", text.strip().lower()), models))


# =============================================================================
# 11. ESTILOS
#    Hierro (fondo), gis (texto) y los colores de los discos olímpicos como
#    código de cada sesión: Push 25 rojo, Pull 20 azul, Legs 15 amarillo,
#    Upper 10 verde, Arms 5 blanco, Running naranja (pista).
# =============================================================================
CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@62..125,400..900&display=swap');
:root{--iron:#202428;--iron2:#2A2F35;--iron3:#343A41;--line:#3D444C;--chalk:#EEEBE4;--muted:#A3AAB2;
  --red:#E5484D;--blue:#3E7BFA;--yellow:#F2C14E;--green:#3DBE7A;--orange:#F08A3C;
  --f:'Archivo',system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;}
#MainMenu, footer, header {visibility:hidden;}
html, body, .stApp, [data-testid="stAppViewContainer"] {background:var(--iron) !important; color:var(--chalk);}
.stApp p, .stApp li, .stApp label, .stApp input, .stApp textarea, .stApp button, .stApp td, .stApp th {font-family:var(--f);}
.block-container {padding:0.3rem 1rem 6rem; max-width:540px;}
h1,h2,h3,h4 {font-family:var(--f) !important; color:var(--chalk) !important;}
[data-testid="stMarkdownContainer"] p {color:#DAD7D0;}
[data-testid="stWidgetLabel"] p, label p {color:#C9C6BF !important; font-size:13px !important; font-weight:500;}
[data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] p {color:var(--muted) !important; font-size:12.5px;}
::selection {background:rgba(242,193,78,.35);}

/* campos */
div[data-baseweb="input"] > div, div[data-baseweb="base-input"], div[data-baseweb="select"] > div,
div[data-baseweb="textarea"], div[data-baseweb="textarea"] > div,
[data-testid="stNumberInputContainer"], [data-testid="stTextInputRootElement"], [data-testid="stDateInput"] [role="group"] {
  background:var(--iron3) !important; border-color:transparent !important; border-radius:9px !important;}
div[data-baseweb="input"]:focus-within, [data-testid="stNumberInputContainer"]:focus-within,
[data-testid="stTextInputRootElement"]:focus-within, div[data-baseweb="select"]:focus-within > div,
div[data-baseweb="textarea"]:focus-within {border-color:var(--chalk) !important;}
input, textarea, div[data-baseweb="select"] div {color:var(--chalk) !important; -webkit-text-fill-color:var(--chalk);}
input {font-variant-numeric:tabular-nums;}
button[data-testid="stNumberInputStepUp"], button[data-testid="stNumberInputStepDown"] {background:transparent !important; color:#C9C6BF !important;}

/* botones */
.stButton > button, .stDownloadButton > button, .stFormSubmitButton > button {
  min-height:48px; border-radius:10px; border:0 !important; background:var(--iron3) !important; color:var(--chalk) !important;
  font-weight:600; font-size:14.5px; transition:transform .08s ease, background .15s ease;}
.stButton > button:hover, .stDownloadButton > button:hover, .stFormSubmitButton > button:hover {background:#3F464E !important;}
.stButton > button:active, .stFormSubmitButton > button:active {transform:scale(.98);}
.stButton > button:focus-visible, .stDownloadButton > button:focus-visible {outline:2px solid var(--yellow); outline-offset:2px;}
.stButton > button[kind="primary"], .stButton > button[data-testid="stBaseButton-primary"],
.stFormSubmitButton > button[kind="primary"], .stFormSubmitButton > button[data-testid="stBaseButton-primary"],
.stDownloadButton > button[kind="primary"], .stDownloadButton > button[data-testid="stBaseButton-primary"] {
  background:var(--chalk) !important; color:var(--iron) !important; font-weight:750;}
.stButton > button[kind="primary"]:hover, .stButton > button[data-testid="stBaseButton-primary"]:hover {background:#FFFFFF !important;}
.stButton > button[kind="primary"] *, .stButton > button[data-testid="stBaseButton-primary"] *,
.stFormSubmitButton > button[data-testid="stBaseButton-primary"] *, .stDownloadButton > button[data-testid="stBaseButton-primary"] * {
  color:var(--iron) !important;}
.stButton > button:disabled {opacity:.4;}
.stButton > button [data-testid="stIconMaterial"] {font-size:19px;}

/* columnas: en móvil no se apilan */
div[data-testid="stHorizontalBlock"] {flex-wrap:nowrap !important; gap:0.5rem !important;}
div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"], div[data-testid="stHorizontalBlock"] > div[data-testid="column"] {min-width:0 !important;}

/* navegación */
.st-key-topnav {position:sticky; top:0; z-index:100; background:var(--iron); padding:6px 0 10px;}
.st-key-topnav [data-testid="stElementContainer"], .st-key-topnav .element-container,
.st-key-topnav [data-testid="stRadio"], .st-key-topnav [data-testid="stRadio"] > div {width:100% !important;}
.st-key-topnav div[role="radiogroup"] {display:flex; flex-wrap:nowrap; gap:2px; width:100%; background:var(--iron2); padding:4px; border-radius:14px;}
.st-key-topnav div[role="radiogroup"] > div, .st-key-topnav div[role="radiogroup"] > label {flex:1 1 0; min-width:0; margin:0;}
.st-key-topnav div[role="radiogroup"] label {width:100%; justify-content:center; margin:0; padding:7px 2px 6px; border-radius:11px; cursor:pointer;}
.st-key-topnav div[role="radiogroup"] label > div {justify-content:center; width:100%;}
.st-key-topnav div[role="radiogroup"] label > div > div:first-child:not([data-testid]),
.st-key-topnav div[role="radiogroup"] > label > div:first-child:not([data-testid]) {display:none !important;}
.st-key-topnav div[role="radiogroup"] label p {display:flex; flex-direction:column; align-items:center; gap:1px;
  font-size:11px !important; margin:0; color:var(--muted) !important; white-space:nowrap; font-weight:600; line-height:1.2;}
.st-key-topnav div[role="radiogroup"] label p [data-testid="stIconMaterial"] {font-size:21px !important; line-height:1;}
.st-key-topnav div[role="radiogroup"] label:has(input:checked) {background:var(--iron3);}
.st-key-topnav div[role="radiogroup"] label:has(input:checked) p {color:var(--chalk) !important;}

/* cronómetro fijo */
.st-key-timerbox {position:sticky; top:70px; z-index:90; background:var(--iron); padding-bottom:4px;}

/* pestañas internas, expanders */
.stTabs [data-baseweb="tab-list"] {gap:14px; border-bottom:1px solid var(--line);}
.stTabs [data-baseweb="tab"] {padding:8px 2px; font-size:14px; color:var(--muted); font-weight:600;}
.stTabs [aria-selected="true"] {color:var(--chalk) !important;}
.stTabs [data-baseweb="tab-highlight"] {background:var(--chalk) !important;}
[data-testid="stExpander"] {border:1px solid var(--line); border-radius:12px; background:transparent;}
[data-testid="stExpander"] summary p {font-weight:600; font-size:13.5px;}
[data-testid="stAlert"] {border-radius:10px;}

/* editor de serie: entradas grandes, sin flechas */
[class*="st-key-ed_"] {background:var(--iron2); border-radius:14px; padding:12px 12px 10px; margin:6px 0;}
[class*="st-key-ed_"] button[data-testid^="stNumberInputStep"] {display:none !important;}
[class*="st-key-ed_"] input[type="number"], [class*="st-key-ed_"] [data-testid="stNumberInputField"] {
  font-size:26px !important; font-weight:800; font-stretch:72%; text-align:center; min-height:52px;}
[class*="st-key-ed_"] [data-testid="stButtonGroup"] button {min-height:40px; min-width:40px; font-weight:700;}

/* tipografía */
.x-num {font-stretch:70%; font-weight:800; font-variant-numeric:tabular-nums; letter-spacing:-.01em;}
.x-meta {color:var(--muted); font-size:13px; line-height:1.45;}
.x-text {color:#DAD7D0; font-size:14px; line-height:1.5; margin-top:6px;}
.x-hello {font-size:30px; font-weight:800; font-stretch:115%; line-height:1.05; letter-spacing:-.015em; margin-top:2px;}
.x-day {font-size:42px; font-weight:900; font-stretch:120%; line-height:.95; letter-spacing:-.02em;}
.x-day.sm {font-size:28px;}
.x-sec {font-size:18px; font-weight:750; font-stretch:112%; margin:24px 0 8px; color:var(--chalk);}
.x-ico {display:inline-block; vertical-align:-2px;}
.x-plate {display:inline-block; border-radius:50%; vertical-align:-1px; flex:none;
  background:radial-gradient(circle, var(--iron) 0 22%, var(--c) 23%);}

/* bloques */
.x-panel {background:var(--iron2); border-radius:14px; padding:14px 16px; margin:0 0 10px;}
.x-edge {border-left:4px solid var(--c); padding-left:14px;}
.x-row {display:flex; justify-content:space-between; align-items:center; gap:10px;}
.x-list {margin-top:6px;}
.x-li {display:flex; justify-content:space-between; align-items:baseline; gap:12px; padding:9px 0; border-bottom:1px solid var(--line); font-size:14px;}
.x-li:last-child {border-bottom:none;}
.x-li .r {color:var(--muted); white-space:nowrap; font-size:13px;}
.x-chips {display:flex; flex-wrap:wrap; gap:6px; margin-top:8px;}
.x-chip {padding:3px 10px; border-radius:999px; border:1px solid var(--line); color:#D4D1CA; font-size:12.5px; font-weight:600;}
.x-chip.lp {border-color:rgba(242,193,78,.55); color:var(--yellow);}
.x-tag {display:inline-flex; align-items:center; gap:5px; font-size:12.5px; font-weight:700; padding:3px 9px; border-radius:7px;}
.x-tag.ok {background:rgba(61,190,122,.15); color:var(--green);}
.x-tag.run {background:rgba(242,193,78,.14); color:var(--yellow);}
.x-tag.wait {background:var(--iron3); color:var(--muted);}
.x-tag.warn {background:rgba(240,138,60,.15); color:var(--orange);}

/* hero: la barra de la semana */
.x-hero {padding:6px 0 4px;}
.x-bar-svg {width:100%; height:auto; display:block; margin:14px 0 2px;}
.x-count {font-size:46px; line-height:1;}
.x-strip {display:grid; grid-template-columns:repeat(7,minmax(0,1fr)); gap:4px; margin-top:14px;}
.x-dcell {text-align:center; padding:7px 0 8px; border-radius:10px; font-size:11px; color:var(--muted); line-height:1.2;}
.x-dcell b {display:block; font-size:19px; font-weight:800; font-stretch:72%; color:var(--chalk); margin:1px 0 4px;}
.x-dcell.today {background:var(--iron2);}
.x-dcell.today b {color:var(--yellow);}
.x-dcell .dots {display:flex; justify-content:center; gap:3px; min-height:12px;}
.x-quote {font-size:14.5px; color:#CFCBC3; line-height:1.45; margin-top:14px; max-width:42ch;}

/* barras de progreso */
.x-track {height:8px; border-radius:4px; background:var(--iron3); position:relative; display:flex; overflow:hidden; margin-top:6px;}
.x-mark {position:absolute; top:0; bottom:0; width:2px; background:var(--chalk);}
.x-bhead {display:flex; justify-content:space-between; font-size:13px; color:#DAD7D0; gap:6px;}

/* series */
.x-set {display:grid; grid-template-columns:30px 1fr; align-items:center; padding:9px 0 9px; border-bottom:1px solid var(--line); min-height:44px;}
.x-set-n {font-size:20px; font-weight:800; font-stretch:70%; color:var(--muted);}
.x-set .v {font-size:24px; font-weight:800; font-stretch:72%; font-variant-numeric:tabular-nums;}
.x-set .u {font-size:13px; color:var(--muted); margin:0 6px 0 2px;}
.x-set.ghost {color:var(--muted); font-size:14px;}
.x-set.skip .v {color:var(--muted); font-size:16px; font-stretch:100%; font-weight:600;}
.x-check {display:flex; align-items:center; gap:7px; font-size:13px; color:var(--muted); margin-top:5px;}
.x-check.ok {color:var(--green);}
.x-segbar {display:flex; gap:2px; height:12px; margin-top:10px;}
.x-segbar span {border-radius:3px;}

@media (prefers-reduced-motion: reduce) { * {transition:none !important; animation:none !important;} }
</style>
"""


# =============================================================================
# 12. COMPONENTES
# =============================================================================
WEEK_PLATES = [(d["slug"], d["plate"], d["color"]) for d in DAYS] + [("run", 2.5, ORANGE)]
_PLATE_H = {25: 98, 20: 88, 15: 78, 10: 66, 5: 52, 2.5: 40}
_PLATE_W = {25: 15, 20: 13, 15: 12, 10: 11, 5: 9, 2.5: 8}


def barbell_svg(loaded):
    """Barra olímpica: cada sesión hecha en la semana carga su disco en ambos lados."""
    W, cy = 360, 56
    p = [f'<svg class="x-bar-svg" viewBox="0 0 {W} 112" role="img" aria-label="Sesiones de la semana">']
    p.append(f'<rect x="96" y="{cy - 3}" width="168" height="6" rx="2" fill="#80878F"/>')
    for x0 in list(range(118, 166, 3)) + list(range(196, 244, 3)):
        p.append(f'<line x1="{x0}" y1="{cy - 3}" x2="{x0 + 2}" y2="{cy + 3}" stroke="#5E656C" stroke-width="1"/>')
    p.append(f'<rect x="2" y="{cy - 7}" width="86" height="14" rx="3" fill="#9AA1A8"/>')
    p.append(f'<rect x="272" y="{cy - 7}" width="86" height="14" rx="3" fill="#9AA1A8"/>')
    p.append(f'<rect x="86" y="{cy - 14}" width="10" height="28" rx="2" fill="#B9BFC5"/>')
    p.append(f'<rect x="264" y="{cy - 14}" width="10" height="28" rx="2" fill="#B9BFC5"/>')
    xl, xr = 84, 276
    for key, kg, col in WEEK_PLATES:
        h, w = _PLATE_H[kg], _PLATE_W[kg]
        if key in loaded:
            style = f'fill="{col}"'
        else:
            style = f'fill="none" stroke="{col}" stroke-opacity=".38" stroke-width="1.4" stroke-dasharray="3 3"'
        p.append(f'<rect x="{xl - w}" y="{cy - h / 2}" width="{w}" height="{h}" rx="2.5" {style}/>')
        p.append(f'<rect x="{xr}" y="{cy - h / 2}" width="{w}" height="{h}" rx="2.5" {style}/>')
        xl -= w + 2
        xr += w + 2
    p.append("</svg>")
    return "".join(p)


def week_strip(d, by_date):
    """Siete días (sábado a viernes) con el disco de lo que hiciste cada día."""
    w0 = week_start_of(d)
    cells = []
    for i in range(7):
        dd = w0 + timedelta(days=i)
        dots = "".join(plate_dot(c, 11) for c in by_date.get(dd, []))
        cls = "x-dcell today" if dd == d else "x-dcell"
        cells.append(f'<div class="{cls}">{DIAS_ES[dd.weekday()][:3]}<b>{dd.day}</b><div class="dots">{dots}</div></div>')
    return '<div class="x-strip">' + "".join(cells) + "</div>"


def bar(frac, color):
    frac = max(0.0, min(1.0, frac))
    return f'<div class="x-track"><div style="width:{frac * 100:.1f}%;background:{color}"></div></div>'


def macro_bar(label, value, goal, unit_, color):
    """El exceso no se recorta: se pinta en rojo y se muestra cuánto pasaste la meta."""
    goal, value = float(goal or 0), float(value or 0)
    scale = max(goal, value) or 1
    base_w = min(value, goal) / scale * 100
    over_w = max(0.0, value - goal) / scale * 100
    mark = goal / scale * 100 if goal else 0
    over = (f'<div class="x-meta" style="color:{RED}">{value - goal:.0f} {unit_} sobre la meta</div>'
            if value > goal else "")
    return (f'<div style="margin-bottom:10px"><div class="x-bhead"><span>{esc(label)}</span>'
            f'<span><b class="x-num" style="font-size:16px">{value:.0f}</b> de {goal:.0f} {unit_}</span></div>'
            f'<div class="x-track"><div style="width:{base_w:.1f}%;background:{color}"></div>'
            f'<div style="width:{over_w:.1f}%;background:{RED}"></div>'
            f'<div class="x-mark" style="left:calc({mark:.1f}% - 1px)"></div></div>{over}</div>')


def tag(text, kind):
    return f'<span class="x-tag {kind}">{esc(text)}</span>'


def seg_bar(segs):
    total = sum(s[1] for s in segs) or 1
    cols = {"walk": "#6B737B", "run": ORANGE, "cool": BLUE}
    return '<div class="x-segbar">' + "".join(
        f'<span style="flex:{s[1] / total:.4f};background:{cols[s[2]]}" title="{esc(s[0])}"></span>' for s in segs) + "</div>"


def base_layout(fig, height=260, legend=False):
    fig.update_layout(
        height=height, margin=dict(l=4, r=4, t=10, b=4), paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="#C9C6BF", size=11, family="Archivo, system-ui, sans-serif"), showlegend=legend, dragmode=False,
        hoverlabel=dict(bgcolor=IRON3, font_color=CHALK, bordercolor=LINE), legend=dict(orientation="h", y=-0.2, x=0))
    fig.update_yaxes(gridcolor="#30363C", zeroline=False, fixedrange=True, tickfont=dict(size=10))
    fig.update_xaxes(fixedrange=True, showgrid=False, tickfont=dict(size=10))
    return fig


def style_time_axis(fig, dates):
    ds = pd.to_datetime(list(dates))
    if len(ds) == 0:
        return
    ticks = tick_subset(ds)
    lo, hi = min(ds), max(ds)
    pad = max(pd.Timedelta(days=1), (hi - lo) * 0.06)
    fig.update_xaxes(type="date", tickmode="array", tickvals=ticks, ticktext=[fecha_corta(t) for t in ticks],
                     tickangle=0, range=[lo - pad, hi + pad])


def show_chart(fig, key):
    st.plotly_chart(fig, key=key, config={"displayModeBar": False, "scrollZoom": False}, **plot_w())


_FRAME_HEAD = """<link href="https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@62..125,500..900&display=swap" rel="stylesheet">
<style>body{margin:0;background:transparent;font-family:Archivo,system-ui,sans-serif;color:#EEEBE4}
.n{font-stretch:68%;font-weight:850;font-variant-numeric:tabular-nums;letter-spacing:-.01em}</style>"""

_BEEP_JS = """function beep(n){try{if(!SOUND)return;var C=window.AudioContext||window.webkitAudioContext;var c=new C();
for(var i=0;i<n;i++){var o=c.createOscillator(),g=c.createGain();o.connect(g);g.connect(c.destination);
o.frequency.value=880;g.gain.value=0.25;o.start(c.currentTime+i*0.28);o.stop(c.currentTime+i*0.28+0.16);}}catch(e){}
try{if(navigator.vibrate)navigator.vibrate([250,120,250]);}catch(e){}}"""


def timer_html(status, remaining, duration, label, sound):
    page = _FRAME_HEAD + """
<style>
.w{background:#2A2F35;border-radius:14px;padding:10px 14px 12px;display:grid;grid-template-columns:auto 1fr;column-gap:14px;align-items:center}
.t{font-size:54px;line-height:.9;min-width:3.1ch}
.l{font-size:12.5px;color:#A3AAB2;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.m{font-size:15px;font-weight:700;margin-top:2px}
.b{grid-column:1/-1;height:5px;border-radius:3px;background:#343A41;overflow:hidden;margin-top:10px}
.f{height:100%;width:0;background:#F2C14E;transition:width .25s linear}
.done .t,.done .m{color:#3DBE7A}.done .f{background:#3DBE7A}
@media (prefers-reduced-motion: reduce){.f{transition:none}}
</style>
<div class="w __CLS__" id="w"><div class="t n" id="t">0:00</div>
<div><div class="l">__LABEL__</div><div class="m" id="m"></div></div><div class="b"><div class="f" id="f"></div></div></div>
<script>(function(){var STATUS="__STATUS__",rem0=__REM__,dur=__DUR__,SOUND=__SOUND__,t0=performance.now(),fired=false;
__BEEP__
var el=document.getElementById('t'),fb=document.getElementById('f'),mm=document.getElementById('m'),w=document.getElementById('w');
function fmt(s){s=Math.max(0,Math.ceil(s));var m=Math.floor(s/60),x=s%60;return m+':'+(x<10?'0':'')+x;}
mm.textContent={paused:'En pausa',done:'A la siguiente serie',running:'Descansando'}[STATUS]||'';
function tick(){var rem=STATUS==='running'?Math.max(0,rem0-(performance.now()-t0)/1000):(STATUS==='done'?0:rem0);
el.textContent=fmt(rem);fb.style.width=Math.min(100,Math.max(0,dur>0?(1-rem/dur)*100:0))+'%';
if(STATUS==='running'&&rem<=0&&!fired){fired=true;w.className='w done';mm.textContent='A la siguiente serie';beep(3);}}
tick();setInterval(tick,250);})();</script>"""
    return (page.replace("__BEEP__", _BEEP_JS).replace("__CLS__", "done" if status == "done" else "")
            .replace("__LABEL__", esc(label or "Descanso")).replace("__STATUS__", status)
            .replace("__REM__", f"{max(0.0, remaining):.2f}").replace("__DUR__", str(int(duration or 0)))
            .replace("__SOUND__", "true" if sound else "false"))


def run_html(segs, started_at, paused_total, paused_at, sound):
    """Sesión guiada: calcula la fase actual a partir de la hora de inicio (sobrevive recargas)."""
    data = json.dumps([[s[0], int(s[1] * 60), s[2]] for s in segs])
    page = _FRAME_HEAD + """
<style>
.w{background:#2A2F35;border-radius:16px;padding:14px 16px 16px}
.k{font-size:15px;font-weight:750;font-stretch:112%}
.k.run{color:#F08A3C}.k.walk{color:#C9C6BF}.k.cool{color:#3E7BFA}.k.end{color:#3DBE7A}
.t{font-size:84px;line-height:.88;margin:6px 0 4px}
.r{display:flex;justify-content:space-between;font-size:13px;color:#A3AAB2;gap:10px}
.bar{position:relative;display:flex;gap:2px;height:14px;margin-top:12px}
.bar span{border-radius:3px;opacity:.35}.bar span.on{opacity:1}
.pin{position:absolute;top:-4px;bottom:-4px;width:3px;background:#EEEBE4;border-radius:2px}
</style>
<div class="w"><div class="k" id="k"></div><div class="t n" id="t">0:00</div>
<div class="r"><span id="nx"></span><span id="tot" class="n" style="font-size:15px"></span></div>
<div class="bar" id="bar"></div></div>
<script>(function(){var SEG=__SEG__,START=__START__,PT=__PT__,PA=__PA__,SOUND=__SOUND__,SNOW=__NOW__;
__BEEP__
var off=SNOW-Date.now()/1000,total=0;SEG.forEach(function(s){total+=s[1];});
var cols={walk:'#6B737B',run:'#F08A3C',cool:'#3E7BFA'},bar=document.getElementById('bar');
SEG.forEach(function(s){var e=document.createElement('span');e.style.flex=s[1]/total;e.style.background=cols[s[2]];bar.appendChild(e);});
var pin=document.createElement('div');pin.className='pin';bar.appendChild(pin);
var spans=bar.querySelectorAll('span'),last=-2;
function fmt(s){s=Math.max(0,Math.floor(s));var h=Math.floor(s/3600),m=Math.floor(s%3600/60),x=s%60;return (h?h+':'+(m<10?'0':''):'')+m+':'+(x<10?'0':'')+x;}
function tick(){var nowS=(PA!==null?PA:Date.now()/1000+off),el=Math.max(0,nowS-START-PT),acc=0,i=0;
for(i=0;i<SEG.length;i++){if(el<acc+SEG[i][1])break;acc+=SEG[i][1];}
var k=document.getElementById('k'),t=document.getElementById('t'),nx=document.getElementById('nx');
if(i>=SEG.length){k.textContent='Sesión completa';k.className='k end';t.textContent=fmt(el);nx.textContent='Toca Terminar y registra tu distancia';}
else{k.textContent=SEG[i][0]+(PA!==null?' (en pausa)':'');k.className='k '+SEG[i][2];t.textContent=fmt(acc+SEG[i][1]-el);
nx.textContent=i+1<SEG.length?'Sigue: '+SEG[i+1][0]:'Última fase';}
document.getElementById('tot').textContent=fmt(el)+' de '+fmt(total);
spans.forEach(function(s,j){s.className=j<=i?'on':'';});pin.style.left='calc('+Math.min(100,el/total*100)+'% - 1px)';
if(last!==-2&&i!==last&&PA===null){beep(i>=SEG.length?3:2);}last=i;}
tick();setInterval(tick,250);})();</script>"""
    return (page.replace("__BEEP__", _BEEP_JS).replace("__SEG__", data).replace("__START__", f"{float(started_at):.3f}")
            .replace("__PT__", f"{float(paused_total or 0):.3f}")
            .replace("__PA__", "null" if paused_at is None else f"{float(paused_at):.3f}")
            .replace("__NOW__", f"{time.time():.3f}").replace("__SOUND__", "true" if sound else "false"))


# =============================================================================
# 13. VISTA: HOY
# =============================================================================
def week_marks(G, runs, d):
    """Qué se hizo cada día de la semana (para la tira) y qué discos van en la barra."""
    ws = G["ws"]
    we = ws + timedelta(days=6)
    by_date = {}
    for s in G["all"]:
        if ws <= s["perf"] <= we and (s["status"] == "finished" or s["done_sets"]):
            by_date.setdefault(s["perf"], []).append(s["day"]["color"])
    runs_week = [r for r in runs if r["status"] == "finished" and ws <= date.fromisoformat(r["date"]) <= we]
    for r in runs_week:
        by_date.setdefault(date.fromisoformat(r["date"]), []).append(ORANGE)
    loaded = set(G["done"]) | ({"run"} if len(runs_week) >= runs_target() else set())
    return by_date, loaded, runs_week


def pending_card(p, G, prefix):
    day = p["day"]
    status = tag("Pausada", "warn") if p["status"] == "postponed" else tag("Sin terminar", "warn")
    meta = f'Del {dia_corto(p["d"])}' + (f', {p["postpone_reason"].lower()}' if p.get("postpone_reason") else "")
    H(f'<div class="x-panel x-edge" style="--c:{day["color"]}"><div class="x-row"><div class="x-day sm">{esc(day["name"])}</div>'
      f'{status}</div><div class="x-meta">{esc(meta)}</div>'
      f'<div class="x-text">{p["done_sets"]} de {p["total"]} series hechas</div>'
      f'{bar(p["done_sets"] / p["total"] if p["total"] else 0, day["color"])}</div>')
    blocked = bool(G["today"] and G["today"]["id"] != p["id"])
    a, b = st.columns(2)
    a.button("Retomar", type="primary", key=f"{prefix}_res_{p['id']}", on_click=cb_resume_session, args=(p["id"],),
             disabled=blocked, **btn_w("play_arrow"))
    b.button("Terminar así", key=f"{prefix}_end_{p['id']}", on_click=cb_close_pending, args=(p["id"],), **btn_w("flag"))
    if blocked:
        st.caption("Hoy ya entrenaste. Podrás retomarla mañana, o terminarla así para seguir con la rotación.")


def extra_start_button(G, prefix):
    """Botón para empezar la siguiente rutina hoy, aunque ya hayas terminado una (p. ej. una recuperada)."""
    if G["active"] or G["paused"] or not G["next"]:
        return
    nd = DAY[G["next"]]
    st.button(f'Empezar otra rutina hoy: {nd["name"]}', type="primary", key=f"{prefix}_extra",
              on_click=cb_start_session, args=(nd["slug"], prefix == "home", True), **btn_w("add"))
    others = [s_ for s_ in G["remaining"] if s_ != nd["slug"]]
    if others:
        with st.expander("Elegir otra rutina pendiente"):
            for s_ in others:
                st.button(DAY[s_]["name"], key=f"{prefix}_extra_{s_}", on_click=cb_start_session,
                          args=(s_, prefix == "home", True), **btn_w())


def view_home():
    d, s = today(), settings()
    G = gym_state(d)
    runs = runs_list(ver())
    by_date, loaded, runs_week = week_marks(G, runs, d)
    wk = week_number(d)
    if wk < 1:
        block_txt = f"{PROGRAM_NAME} empieza el sábado {fecha_corta(program_start())}"
    elif wk > WEEKS:
        block_txt = f"{PROGRAM_NAME} terminado"
    else:
        block_txt = f"Semana {wk} de {WEEKS}"
    t = G["today"]
    ctx = "done" if t and t["status"] == "finished" else ("rest" if not G["next"] and not G["active"] else "training")
    quote = f'<div class="x-quote">{esc(motivation(ctx))}</div>' if quotes_on() else ""
    H(f'<div class="x-hero"><div class="x-meta">{esc(fecha_es(d))}</div>'
      f'<div class="x-hello">Hola, {esc(s.get("name", "Luis"))}</div>{barbell_svg(loaded)}'
      f'<div class="x-row"><div><span class="x-num x-count">{len(loaded)}</span>'
      f'<span class="x-meta"> de 6 sesiones esta semana</span></div>'
      f'<div class="x-meta" style="text-align:right">{esc(block_txt)}</div></div>'
      f'{week_strip(d, by_date)}{quote}</div>')

    # --- gym ---
    H('<div class="x-sec">Gym</div>')
    if G["active"]:
        a = G["active"]
        since = "" if a["d"] == d else f'<div class="x-meta">Empezada el {esc(dia_corto(a["d"]))}</div>'
        H(f'<div class="x-panel x-edge" style="--c:{a["day"]["color"]}"><div class="x-row">'
          f'<div class="x-day sm">{esc(a["day"]["name"])}</div>{tag("En curso", "run")}</div>{since}'
          f'<div class="x-text">{a["done_sets"]} de {a["total"]} series</div>'
          f'{bar(a["done_sets"] / a["total"] if a["total"] else 0, a["day"]["color"])}</div>')
        st.button("Continuar entrenamiento", type="primary", key="home_cont", on_click=cb_go, args=("gym",),
                  **btn_w("play_arrow"))
    elif t:
        nxt = DAY[G["next"]]["name"] if G["next"] else None
        if t["status"] == "finished":
            body = (f'<div class="x-text">Lo siguiente es {esc(nxt)}.</div>' if nxt
                    else '<div class="x-text">Completaste el gym de esta semana.</div>')
            H(f'<div class="x-panel x-edge" style="--c:{t["day"]["color"]}"><div class="x-row">'
              f'<div class="x-day sm">{esc(t["day"]["name"])}</div>{tag("Hecha hoy", "ok")}</div>{body}</div>')
            extra_start_button(G, "home")
        else:
            H(f'<div class="x-panel x-edge" style="--c:{t["day"]["color"]}"><div class="x-row">'
              f'<div class="x-day sm">{esc(t["day"]["name"])}</div>{tag("Pausada hoy", "warn")}</div>'
              f'<div class="x-text">Guardaste {t["done_sets"]} de {t["total"]} series. Mañana podrás retomarla.</div></div>')
        for p in G["paused"]:
            if p["id"] != t["id"]:
                pending_card(p, G, "home")
    elif G["paused"]:
        for p in G["paused"]:
            pending_card(p, G, "home")
    elif G["next"]:
        nd = DAY[G["next"]]
        n_sets = sum(e["sets"] for e in nd["exercises"])
        H(f'<div class="x-panel x-edge" style="--c:{nd["color"]}"><div class="x-meta">Toca</div>'
          f'<div class="x-day" style="color:{nd["color"]}">{esc(nd["name"])}</div>'
          f'<div class="x-text">{esc(nd["focus"])}. {len(nd["exercises"])} ejercicios, {n_sets} series.</div></div>')
        st.button(f'Empezar {nd["name"]}', type="primary", key="home_start", on_click=cb_start_session,
                  args=(nd["slug"],), **btn_w("play_arrow"))
    else:
        H('<div class="x-panel"><div class="x-text" style="margin:0">Hiciste las cinco sesiones de gym de esta semana. '
          'La rotación vuelve a Push el sábado.</div></div>')

    # --- running ---
    H('<div class="x-sec">Running</div>')
    ar = active_run(ver())
    pw = plan_week_for(d)
    plan = RUN_PLAN[pw - 1]
    if ar:
        H(f'<div class="x-panel x-edge" style="--c:{ORANGE}"><div class="x-row"><b>Carrera en curso</b>'
          f'{tag("En curso", "run")}</div></div>')
        st.button("Continuar carrera", type="primary", key="home_run", on_click=cb_go, args=("run",), **btn_w("directions_run"))
    else:
        if runs_week:
            r = runs_week[-1]
            status = (f'Hecha el {esc(dia_corto(date.fromisoformat(r["date"])))}: {fmt_w(r["distance_km"])} km '
                      f'en {hms(r["duration_s"])}.')
            done_tag = tag(f"{len(runs_week)} de {runs_target()}", "ok" if len(runs_week) >= runs_target() else "run")
        else:
            status, done_tag = esc(plan["desc"]).capitalize() + ".", tag("Pendiente", "wait")
        H(f'<div class="x-panel x-edge" style="--c:{ORANGE}"><div class="x-row"><b>Semana {pw} del plan</b>{done_tag}</div>'
          f'<div class="x-text">{status}</div>{seg_bar(plan["segs"])}</div>')
        st.button("Ir a running", key="home_run", on_click=cb_go, args=("run",), **btn_w("directions_run"))

    # --- comida ---
    H('<div class="x-sec">Comida de hoy</div>')
    rows = meals_on(ver(), str(d))
    T = get_targets(d)
    cal, prot = sum(r[2] for r in rows), sum(r[3] for r in rows)
    H('<div class="x-panel">' + macro_bar("Calorías", cal, T["cal"], "kcal", YELLOW)
      + macro_bar("Proteína", prot, T["prot"], "g", CHALK) + "</div>")
    st.button("Registrar comida", key="home_food", on_click=cb_go, args=("food",), **btn_w("restaurant"))


# =============================================================================
# 14. VISTA: GYM
# =============================================================================
def view_gym():
    t1, t2, t3 = st.tabs(["Entrenar", "Progreso", "Rutina"])
    with t1:
        gym_train()
    with t2:
        guarded(view_gym_progress)
    with t3:
        guarded(view_gym_plan)


@st.fragment
def gym_train():
    """Fragmento: guardar una serie recarga solo este bloque, no toda la página."""
    guarded(_gym_train)


def _gym_train():
    flash_show()
    d = today()
    G = gym_state(d)
    if G["active"]:
        render_active(G["active"], G)
        return
    t = G["today"]
    if t and t["status"] == "finished":
        render_done(t, G)
        for p in G["paused"]:
            H('<div class="x-sec">Pendiente</div>')
            pending_card(p, G, "gym")
        return
    if t and t["status"] == "postponed":
        H(f'<div class="x-panel x-edge" style="--c:{t["day"]["color"]}"><div class="x-row">'
          f'<div class="x-day sm">{esc(t["day"]["name"])}</div>{tag("Pausada hoy", "warn")}</div>'
          f'<div class="x-text">Guardaste {t["done_sets"]} de {t["total"]} series. Mañana podrás retomarla. '
          f'Si no la vas a terminar, ciérrala así para seguir con la rotación.</div></div>')
        st.button("Terminar así", key="gym_end_today", on_click=cb_close_pending, args=(t["id"],), **btn_w("flag"))
        return
    if G["paused"]:
        H('<div class="x-sec" style="margin-top:8px">Pendiente</div>')
        for p in G["paused"]:
            pending_card(p, G, "gym")
        st.caption("Mientras haya una sesión pausada no puedes empezar otra: retómala o termínala así.")
        return
    if not G["next"]:
        H('<div class="x-panel"><div class="x-text" style="margin:0">Hiciste las cinco sesiones de gym de esta semana. '
          'La rotación vuelve a Push el sábado. Si te toca running, está en su pestaña.</div></div>')
        return
    render_preview(G)


def up_hint(ex, u):
    ss = summarize_sessions(slot_history(ex["slot"], "", hver()), u)
    if not ss:
        return ""
    chk = overload_check(ss[-1], ex["rmin"], ex["rmax"], ex["sets"], ex["rir_lo"])
    if not chk["ready"]:
        return ""
    return (f'<div style="font-size:12.5px;color:{GREEN};margin-top:2px">{ico("up", size=12)} Toca subir: '
            f'{fmt_w(chk["weight"])} a {fmt_w(chk["weight"] + inc_for(ex, u))} {u}</div>')


def render_preview(G):
    u = unit()
    nd = DAY[G["next"]]
    rows = "".join(
        f'<div class="x-li"><div style="min-width:0"><div>{esc(e["name"])}</div>{up_hint(e, u)}</div>'
        f'<span class="r">{esc(presc(e))}</span></div>' for e in nd["exercises"])
    H(f'<div class="x-panel x-edge" style="--c:{nd["color"]};margin-top:8px"><div class="x-meta">Siguiente de la semana</div>'
      f'<div class="x-day" style="color:{nd["color"]}">{esc(nd["name"])}</div>'
      f'<div class="x-meta" style="margin-top:4px">{esc(nd["focus"])}</div><div class="x-list">{rows}</div></div>')
    st.button(f'Empezar {nd["name"]}', type="primary", key="gym_start", on_click=cb_start_session,
              args=(nd["slug"], False), **btn_w("play_arrow"))
    others = [s for s in G["remaining"] if s != nd["slug"]]
    if others:
        with st.expander("Hacer otra sesión pendiente de la semana"):
            st.caption("Útil si la máquina o el área que necesitas está ocupada. Sigue contando como tu sesión de hoy.")
            for s in others:
                st.button(DAY[s]["name"], key=f"gym_alt_{s}", on_click=cb_start_session, args=(s, False), **btn_w())


def render_active(sess, G):
    S = st.session_state
    sid, day, u = sess["id"], sess["day"], unit()
    sets_df = session_sets(sid)
    comp = sets_df[sets_df["status"] == "completed"] if not sets_df.empty else sets_df
    total = sess["total"]
    vol = kg_to_unit(float((comp["weight_kg"] * comp["reps"]).sum()), u) if len(comp) else 0.0
    since = "" if sess["d"] == today() else f'<div class="x-meta">Sesión del {esc(dia_corto(sess["d"]))}</div>'
    H(f'<div class="x-panel x-edge" style="--c:{day["color"]};margin-top:8px"><div class="x-row">'
      f'<div class="x-day sm">{esc(day["name"])}</div>{tag("En curso", "run")}</div>{since}'
      f'<div class="x-row" style="margin-top:10px;justify-content:flex-start;gap:22px">'
      f'<div><span class="x-num" style="font-size:26px">{len(comp)}</span><span class="x-meta"> de {total} series</span></div>'
      f'<div><span class="x-num" style="font-size:26px">{int(session_active_seconds(sess, end=now()) // 60)}</span>'
      f'<span class="x-meta"> min</span></div>'
      f'<div><span class="x-num" style="font-size:26px">{fmt_n(vol)}</span><span class="x-meta"> {u}·rep</span></div></div>'
      f'{bar(len(comp) / total if total else 0, day["color"])}</div>')
    if sets_df.empty and sess["d"] == today():
        others = [s_ for s_ in G["remaining"] if s_ != sess["day_key"]]
        if others:
            with st.expander("Cambiar por otra sesión"):
                for s_ in others:
                    st.button(DAY[s_]["name"], key=f"chg_{s_}", on_click=cb_change_day, args=(sid, s_), **btn_w())

    # cronómetro
    t = timer_view()
    if t["state"] in ("running", "done", "paused"):
        with st.container(key="timerbox"):
            frame(timer_html(t["state"], t["rem"], t["duration"], t["label"], settings().get("sound", "1") == "1"), 92)
            a, b, c = st.columns(3)
            a.button("−15 s", key="tm_minus", on_click=cb_timer, args=("minus",), **btn_w())
            b.button("+30 s", key="tm_plus", on_click=cb_timer, args=("plus",), **btn_w())
            c.button("Listo", key="tm_done", on_click=cb_timer, args=("finish",), **btn_w("check"))

    # selector de ejercicio
    exs = day["exercises"]
    slots = [e["slot"] for e in exs]
    done_by = {}
    if not sets_df.empty:
        for sl, g in sets_df[sets_df["status"].isin(["completed", "skipped"])].groupby("slot"):
            done_by[sl] = int((g["set_no"] <= SLOT[sl]["sets"]).sum()) if sl in SLOT else len(g)
    first_open = next((e["slot"] for e in exs if done_by.get(e["slot"], 0) < e["sets"]), slots[0])
    key = f"pick_{sid}"
    init_state(key, first_open)
    if S[key] not in slots:
        S[key] = first_open

    def fmt(sl):
        e = SLOT[sl]
        n = done_by.get(sl, 0)
        return f'{slots.index(sl) + 1}. {e["name"]}  ' + ("✓" if n >= e["sets"] else f'{n}/{e["sets"]}')
    H('<div style="height:6px"></div>')
    n1, n2, n3 = st.columns([1, 5, 1])
    n1.button("" if MATERIAL else "‹", key="ex_prev", on_click=cb_pick, args=(sid, slots, -1), help="Ejercicio anterior",
              **btn_w("chevron_left"))
    n2.selectbox("Ejercicio", slots, key=key, format_func=fmt, label_visibility="collapsed")
    n3.button("" if MATERIAL else "›", key="ex_next", on_click=cb_pick, args=(sid, slots, 1), help="Ejercicio siguiente",
              **btn_w("chevron_right"))
    ex = SLOT[S[key]]
    exercise_block(day, sess, sets_df, ex, slots.index(ex["slot"]) + 1, len(slots))

    # cierre
    pending = sum(1 for e in exs if done_by.get(e["slot"], 0) < e["sets"])
    st.divider()
    if pending:
        st.caption(f"Te faltan {pending} ejercicio{'s' if pending != 1 else ''}. Puedes terminar igual; "
                   "lo que no registraste cuenta como no hecho.")
    st.button("Terminar entrenamiento", type="primary", key="finish_session", on_click=cb_finish_session,
              args=(sid,), **btn_w("flag"))
    with st.expander("Dejar para otro día"):
        st.caption("Se guarda todo lo que hiciste. Hoy ya cuenta como tu día de gym; desde mañana podrás retomarla "
                   "justo donde te quedaste.")
        init_state("pp_reason", POSTPONE_REASONS[0])
        st.selectbox("Motivo", POSTPONE_REASONS, key="pp_reason")
        st.text_input("Nota (opcional)", key="pp_note", placeholder="Ej. mareo a mitad de la sesión")
        if S.get("pp_reason") in ("Me sentí mal", "Dolor o molestia"):
            st.caption("Si el malestar es fuerte o no se va, descansa y consúltalo con un médico antes de volver a entrenar.")
        st.button("Pausar sesión", key="pp_btn", on_click=cb_pause_session, args=(sid,), **btn_w("pause"))


def exercise_block(day, sess, sets_df, ex, idx, n_ex):
    S = st.session_state
    u, sid, slot = unit(), sess["id"], ex["slot"]
    inc, rest = inc_for(ex, u), rest_for(ex)
    hist = summarize_sessions(slot_history(slot, sid, hver()), u)
    last = hist[-1] if hist else None
    ref = None
    if not last:
        rs = summarize_sessions(name_history(tuple([ex["name"]] + ex["aliases"]), sid, hver()), u)
        ref = rs[-1] if rs else None
    if last:
        rec = recommend(hist, ex["rmin"], ex["rmax"], ex["sets"], ex["rir_lo"], inc)
    elif ref:
        rec = dict(action="reference", weight=ref["weight"], last_weight=ref["weight"], fatigue=False,
                   reason=f'Es la primera vez en {day["name"]}; tu última carga en este ejercicio fue {fmt_w(ref["weight"])} {u}.')
    else:
        rec = recommend([], ex["rmin"], ex["rmax"], ex["sets"], ex["rir_lo"], inc)
    tgt = load_targets().get(slot)
    tgt_ok = bool(tgt and tgt["unit"] == u and tgt["weight"] is not None and tgt.get("set_on") and
                  (tgt["set_on"] == str(today()) or last is None or date.fromisoformat(tgt["set_on"]) > last["date"]))
    base_w = float(tgt["weight"]) if tgt_ok else float(rec.get("last_weight") or 0.0)

    # --- cabecera ---
    chips = (f'<span class="x-chip">{esc(presc(ex))}</span><span class="x-chip">{esc(rir_txt(ex))}</span>'
             f'<span class="x-chip">Descanso {esc(rest_txt(ex))}</span>'
             + ('<span class="x-chip lp">Parciales en estiramiento</span>' if ex["lp"] else ""))
    alt = f'<div class="x-meta">{esc(ex["alt"].capitalize())}</div>' if ex["alt"] else ""
    src = last or ref
    if src:
        sets_txt = ", ".join(f'{fmt_w(z["w"])}×{z["reps"]}' for z in src["sets"])
        who = "La última vez" if last else "Referencia anterior"
        last_line = f'<div class="x-text">{who} ({esc(fecha_corta(src["date"]))}): {esc(sets_txt)}</div>'
    else:
        last_line = '<div class="x-text">Sin registros previos de este ejercicio.</div>'
    H(f'<div style="margin-top:10px"><div class="x-meta">Ejercicio {idx} de {n_ex}</div>'
      f'<div style="font-size:21px;font-weight:750;font-stretch:108%;line-height:1.2;margin-top:2px">{esc(ex["name"])}</div>'
      f'{alt}<div class="x-chips">{chips}</div><div class="x-meta" style="margin-top:8px">{esc(ex["tip"])}'
      f'{(" " + esc(LP_TIP)) if ex["lp"] else ""}</div>{last_line}</div>')

    lmap = logged_map(sets_df, slot, u)
    extra_key = f"extra_{sid}_{slug(slot)}"
    n_total = max(ex["sets"] + S.get(extra_key, 0), max(lmap) if lmap else 0)
    complete = sum(1 for n in range(1, ex["sets"] + 1) if n in lmap) >= ex["sets"]
    current = next((n for n in range(1, n_total + 1) if n not in lmap), None)
    cur_rid = set_rid(sid, slot, current) if current else None

    # --- recomendación de carga (la app sugiere; tú decides) ---
    if tgt_ok:
        H(f'<div class="x-meta" style="margin-top:8px">Carga elegida para hoy: <b style="color:{CHALK}">'
          f'{fmt_w(tgt["weight"])} {u}</b></div>')
    elif lmap:
        pass                                   # ya hay series de hoy: la carga ya se eligió
    elif rec["action"] == "increase":
        H(f'<div class="x-panel" style="margin-top:10px;border:1px solid rgba(61,190,122,.5)">'
          f'<div style="color:{GREEN};font-weight:750">{ico("up")} Toca subir a {fmt_w(rec["weight"])} {u}</div>'
          f'<div class="x-text">{esc(rec["reason"])} Si la técnica fue buena, sube {fmt_w(inc)} {u}.</div></div>')
        a, b = st.columns(2)
        a.button(f'Usar {fmt_w(rec["weight"])} {u}', type="primary", key=f"up_{slug(slot)}", on_click=cb_use_weight,
                 args=(slot, rec["weight"], rec["weight"], rec["last_weight"], "increase", rec["reason"], cur_rid), **btn_w())
        b.button(f'Seguir con {fmt_w(rec["last_weight"])}', key=f"keep_{slug(slot)}", on_click=cb_use_weight,
                 args=(slot, rec["last_weight"], rec["weight"], rec["last_weight"], "increase", rec["reason"], cur_rid), **btn_w())
    elif rec["action"] == "maintain":
        H(f'<div class="x-meta" style="margin-top:8px">{ico("flat")} Mantén {fmt_w(rec["weight"])} {u}. {esc(rec["reason"])}</div>')
    else:
        H(f'<div class="x-meta" style="margin-top:8px">{esc(rec["reason"])} Ajusta para terminar con {esc(rir_txt(ex))}.</div>')
    if rec.get("fatigue"):
        st.warning("Tu volumen en este ejercicio bajó tres sesiones seguidas. Antes de tocar la carga revisa descanso, "
                   "sueño, calorías y proteína.")

    # --- series ---
    for n in range(1, n_total + 1):
        rid = set_rid(sid, slot, n)
        row = lmap.get(n)
        editing = bool(S.get(f"edit_{rid}"))
        if row and not editing:
            if row["status"] == "skipped":
                val = '<span class="v">Omitida</span>'
                cls = "x-set skip"
            else:
                rir = f'<span class="x-meta">RIR {row["rir"]}</span>' if row["rir"] is not None else ""
                val = (f'<span class="v">{fmt_w(row["w"])}</span><span class="u">{u}</span>'
                       f'<span class="v">× {row["reps"]}</span><span class="u"></span>{rir}')
                cls = "x-set"
            extra = []
            if row["rest_actual"]:
                extra.append(f"descanso {mmss(row['rest_actual'])}")
            if row["notes"]:
                extra.append(row["notes"])
            sub = f'<div class="x-meta">{esc(", ".join(extra))}</div>' if extra else ""
            c1, c2 = st.columns([6, 1], vertical_alignment="center")
            c1.markdown(f'<div class="{cls}"><span class="x-set-n">{n}</span><div>{val}{sub}</div></div>',
                        unsafe_allow_html=True)
            c2.button("" if MATERIAL else "Editar", key=f"edit_btn_{rid}", on_click=cb_edit_set,
                      args=(rid, row, ex["rir_hi"]), help="Editar serie", **btn_w("edit"))
        elif n == current or editing:
            set_editor(ex, sess, rid, n, row, lmap, last, base_w, rest, inc, editing)
        else:
            reps = f'{ex["rmin"]}–{ex["rmax"]}' if ex["rmin"] != ex["rmax"] else str(ex["rmin"])
            H(f'<div class="x-set ghost"><span class="x-set-n">{n}</span><span>{reps} repeticiones'
              f'{" (extra)" if n > ex["sets"] else ""}</span></div>')
    a, b = st.columns(2)
    a.button("Añadir serie", key=f"add_{slug(slot)}", on_click=cb_add_extra, args=(extra_key,), **btn_w("add"))
    b.button("Descanso", key=f"rest_{slug(slot)}", on_click=cb_timer,
             args=("start", rest or 60, f"Descanso, {ex['name']}"), **btn_w("timer"))

    # --- evaluación y siguiente ---
    completed = [lmap[n] for n in sorted(lmap) if lmap[n]["status"] == "completed"]
    if completed and complete:
        chk = overload_check(session_from_sets(completed), ex["rmin"], ex["rmax"], ex["sets"], ex["rir_lo"])
        items = "".join(f'<div class="x-check {"ok" if ok else ""}">{ico("check" if ok else "circle")}<span>{esc(t_)}</span></div>'
                        for t_, ok in chk["checks"])
        verdict = (f'<div style="color:{GREEN};font-weight:750">La próxima vez: {fmt_w(chk["weight"] + inc)} {u}</div>'
                   if chk["ready"] else f'<div style="font-weight:750">La próxima vez: mantén {fmt_w(chk["weight"])} {u}</div>')
        H(f'<div class="x-panel" style="margin-top:12px">{verdict}{items}</div>')
        slots = [e["slot"] for e in day["exercises"]]
        if slots.index(slot) + 1 < len(slots):
            st.button("Siguiente ejercicio", type="primary", key=f"next_{slug(slot)}", on_click=cb_pick,
                      args=(sid, slots, 1), **btn_w("arrow_forward"))
    if hist:
        with st.expander("Historial de este ejercicio"):
            rows = [dict(Fecha=fecha_corta(s_["date"]), Carga=f"{fmt_w(s_['weight'])} {u}",
                         Reps=" / ".join(str(z["reps"]) for z in s_["sets"]),
                         RIR=" / ".join("—" if z["rir"] is None else str(z["rir"]) for z in s_["sets"]))
                    for s_ in reversed(hist[-8:])]
            st.dataframe(pd.DataFrame(rows), hide_index=True, **df_w())


def set_editor(ex, sess, rid, n, row, lmap, last, base_w, rest, inc, editing):
    S = st.session_state
    u = unit()
    prev = lmap.get(n - 1) if n > 1 else None
    if row:
        dw, dr, di = row["w"], row["reps"], row["rir"] if row["rir"] is not None else ex["rir_hi"]
    elif prev and prev["status"] == "completed":
        dw, dr, di = prev["w"], prev["reps"], prev["rir"] if prev["rir"] is not None else ex["rir_hi"]
    else:
        ls = last["sets"][n - 1] if last and n - 1 < len(last["sets"]) else None
        dw, dr, di = base_w, (ls["reps"] if ls else ex["rmin"]), ex["rir_hi"]
    init_state(f"w_{rid}", float(min(max(dw or 0.0, 0.0), 1000.0)))
    init_state(f"r_{rid}", int(min(max(dr or 0, 0), 100)))
    init_state(f"i_{rid}", int(min(max(di, 0), 5)))
    init_state(f"n_{rid}", row["notes"] if row else "")
    hints = []
    if prev and prev["status"] == "completed":
        hints.append(f"anterior {fmt_w(prev['w'])}×{prev['reps']}")
    if last and n - 1 < len(last["sets"]):
        ls = last["sets"][n - 1]
        hints.append(f"la última vez {fmt_w(ls['w'])}×{ls['reps']}")
    with st.container(key=f"ed_{slug(rid)}"):
        H(f'<div class="x-row"><span style="font-weight:750">Serie {n}{" extra" if n > ex["sets"] else ""}'
          f'{" (editando)" if editing else ""}</span><span class="x-meta">{esc(", ".join(hints))}</span></div>')
        c1, c2 = st.columns(2)
        c1.number_input(f"Peso ({u})" + (" por lado" if ex["per_side"] else ""), 0.0, 1000.0, step=float(inc),
                        key=f"w_{rid}", format="%g")
        c2.number_input("Repeticiones", 0, 100, step=1, key=f"r_{rid}")
        segmented("RIR: repeticiones que te quedaron", RIR_OPTS, key=f"i_{rid}", fmt=lambda v: "5+" if v >= 5 else str(v))
        st.text_input("Nota", key=f"n_{rid}", placeholder="Nota opcional: técnica, máquina, molestias",
                      label_visibility="collapsed")
        args = (rid, sess["id"], ex["slot"], ex["name"], n)
        if editing:
            a, b, c = st.columns([3, 2, 2])
            a.button("Guardar", type="primary", key=f"ok_{rid}", on_click=cb_save_set,
                     args=args + ("completed", rest, ex["rir_hi"]), **btn_w("check"))
            b.button("Borrar", key=f"del_{rid}", on_click=cb_delete_set, args=(rid,), **btn_w("delete"))
            c.button("Cancelar", key=f"cancel_{rid}", on_click=cb_cancel_edit, args=(rid,), **btn_w())
        else:
            a, b = st.columns([3, 2])
            a.button("Completar serie", type="primary", key=f"ok_{rid}", on_click=cb_save_set,
                     args=args + ("completed", rest, ex["rir_hi"]), **btn_w("check"))
            b.button("Omitir", key=f"skip_{rid}", on_click=cb_save_set,
                     args=args + ("skipped", rest, ex["rir_hi"]), **btn_w("skip_next"))


def render_done(sess, G):
    u, sid, day = unit(), sess["id"], sess["day"]
    df = session_sets(sid)
    comp = df[df["status"] == "completed"].copy() if not df.empty else df
    vol = kg_to_unit(float((comp["weight_kg"] * comp["reps"]).sum()), u) if len(comp) else 0.0
    prs = []
    if len(comp):
        allp = all_sets_df(hver())
        prior = allp[(allp["session_id"] != sid) & (allp["date"] < pd.Timestamp(sess["d"]))]
        for exn, g in comp.groupby("exercise"):
            p = prior[prior["exercise"] == exn]
            if p.empty:
                continue
            top, ptop = g["weight_kg"].max(), p["weight_kg"].max()
            if top > ptop + 1e-6:
                prs.append(f"{exn}: {fmt_w(kg_to_unit(top, u))} {u}, carga máxima")
    pr_html = "".join(f'<div class="x-text" style="color:{YELLOW}">{ico("trophy", YELLOW)} {esc(p)}</div>' for p in prs)
    quote = f'<div class="x-quote">{esc(motivation("pr" if prs else "done", sid))}</div>' if quotes_on() else ""
    H(f'<div class="x-panel x-edge" style="--c:{day["color"]};margin-top:8px"><div class="x-row">'
      f'<div class="x-day sm">{esc(day["name"])}</div>{tag("Terminada", "ok")}</div>'
      f'<div class="x-row" style="margin-top:10px;justify-content:flex-start;gap:22px">'
      f'<div><span class="x-num" style="font-size:26px">{len(comp)}</span><span class="x-meta"> series</span></div>'
      f'<div><span class="x-num" style="font-size:26px">{int(session_active_seconds(sess) // 60)}</span>'
      f'<span class="x-meta"> min</span></div>'
      f'<div><span class="x-num" style="font-size:26px">{fmt_n(vol)}</span><span class="x-meta"> {u}·rep</span></div></div>'
      f'{pr_html}{quote}</div>')
    if len(comp):
        comp["session_id"], comp["date"] = sid, sess["date"]
        lines = []
        for e in day["exercises"]:
            ss_ = summarize_sessions(comp[comp["slot"] == e["slot"]], u)
            if not ss_:
                continue
            chk = overload_check(ss_[-1], e["rmin"], e["rmax"], e["sets"], e["rir_lo"])
            if chk["ready"]:
                lines.append(f'<div class="x-li"><span>{esc(e["name"])}</span><span class="r" style="color:{GREEN}">'
                             f'{fmt_w(chk["weight"])} a {fmt_w(chk["weight"] + inc_for(e, u))} {u}</span></div>')
            else:
                lines.append(f'<div class="x-li"><span>{esc(e["name"])}</span><span class="r">mantén {fmt_w(chk["weight"])} {u}</span></div>')
        H(f'<div class="x-sec">Para la próxima {esc(day["name"])}</div><div class="x-panel"><div class="x-list">{"".join(lines)}</div>'
          f'<div class="x-meta" style="margin-top:8px">Las subidas se confirman en la próxima sesión; la app nunca cambia '
          f'la carga sola.</div></div>')
    nxt = DAY[G["next"]]["name"] if G["next"] else None
    st.caption(f"Lo siguiente es {nxt}." if nxt else "Completaste el gym de esta semana.")
    extra_start_button(G, "gym")
    st.button("Reabrir sesión", key="reopen", on_click=cb_reopen_session, args=(sid,), **btn_w("lock_open"))


def view_gym_progress():
    u = unit()
    df = all_sets_df(hver())
    if df.empty:
        st.info("Aún no hay series registradas. Termina tu primera sesión para ver la evolución de cargas.")
        return
    order = df.groupby("exercise")["date"].max().sort_values(ascending=False).index.tolist()
    pick = st.selectbox("Ejercicio", order, key="prog_ex")
    ss = summarize_sessions(df[df["exercise"] == pick], u)
    if not ss:
        st.info("Este ejercicio todavía no tiene registros válidos.")
        return
    H(f'<div class="x-row" style="justify-content:flex-start;gap:26px;margin:6px 0 4px">'
      f'<div><div class="x-num" style="font-size:30px">{fmt_w(max(s["top"] for s in ss))}</div><div class="x-meta">máxima ({u})</div></div>'
      f'<div><div class="x-num" style="font-size:30px">{fmt_w(ss[-1]["weight"])}</div><div class="x-meta">última ({u})</div></div>'
      f'<div><div class="x-num" style="font-size:30px">{len(ss)}</div><div class="x-meta">sesiones</div></div></div>')
    dates = [pd.Timestamp(s["date"]) for s in ss]
    ys = [s["weight"] for s in ss]
    cd = [[" / ".join(str(z["reps"]) for z in s["sets"]),
           " / ".join("—" if z["rir"] is None else str(z["rir"]) for z in s["sets"])] for s in ss]
    fig = go.Figure(go.Scatter(
        x=dates, y=ys, mode="lines+markers", line=dict(color=YELLOW, width=3),
        marker=dict(size=9, color=IRON, line=dict(color=YELLOW, width=2.5)), customdata=cd,
        hovertemplate="<b>%{x|%d/%m/%Y}</b><br>Carga: %{y} " + u + "<br>Reps: %{customdata[0]}<br>RIR: %{customdata[1]}<extra></extra>"))
    rng = nice_range(ys)
    base_layout(fig, 250)
    fig.update_yaxes(range=rng, title_text=f"Carga ({u})" + (", eje truncado" if rng[0] > 0 else ""))
    style_time_axis(fig, dates)
    show_chart(fig, "ch_load")
    fig2 = go.Figure(go.Bar(x=dates, y=[s["volume"] for s in ss], marker_color="#6B737B",
                            hovertemplate="<b>%{x|%d/%m/%Y}</b><br>Volumen: %{y:,.0f} " + u + "·rep<extra></extra>"))
    base_layout(fig2, 180)
    fig2.update_yaxes(range=[0, max(s["volume"] for s in ss) * 1.15 or 1], title_text=f"Volumen ({u}·rep)")
    style_time_axis(fig2, dates)
    show_chart(fig2, "ch_vol")
    if any(str(s["sid"]).startswith("legacy|") for s in ss):
        st.caption("Incluye registros del sistema anterior (se asumen en kg y sin RIR).")

    H('<div class="x-sec">Sesiones recientes</div>')
    rows = q("SELECT s.date, s.day_key, s.status, s.started_at, s.finished_at, COALESCE(s.away_seconds,0), "
             "(SELECT COUNT(*) FROM sets_log l WHERE l.session_id=s.id AND l.status='completed'), "
             "(SELECT COALESCE(SUM(l.weight_kg*l.reps),0) FROM sets_log l WHERE l.session_id=s.id AND l.status='completed') "
             "FROM sessions s WHERE s.user_id=? AND s.program_id=? ORDER BY s.date DESC LIMIT 12", [UID, PROGRAM_ID])
    if not rows:
        st.caption("Las sesiones del bloque 2 aparecerán aquí.")
        return
    items = []
    for d_, dk, stt, sa, fa, away, n, v in rows:
        day = DAY.get(dk)
        if not day:
            continue
        dur = session_active_seconds(dict(started_at=sa, finished_at=fa, away_seconds=away)) if fa else None
        right = f'{n} series, {fmt_n(kg_to_unit(v, u))} {u}·rep' + (f", {hms(dur)}" if dur else "")
        st_txt = {"postponed": " (pausada)", "in_progress": " (en curso)"}.get(stt, "")
        items.append(f'<div class="x-li"><span>{plate_dot(day["color"])} {esc(day["name"])}'
                     f'<span class="x-meta"> {esc(dia_corto(date.fromisoformat(d_)))}{st_txt}</span></span>'
                     f'<span class="r">{esc(right)}</span></div>')
    H('<div class="x-list">' + "".join(items) + "</div>")


def view_gym_plan():
    H('<div class="x-text" style="margin-top:8px">Rotación semanal de sábado a viernes: siempre te toca la siguiente '
      'sesión pendiente, aunque te saltes un día. Una sesión de gym por día. Running cuenta como la sexta sesión '
      'y queda un día libre.</div>')
    for d in DAYS:
        with st.expander(f'{d["name"]}: {d["focus"]}'):
            rows = []
            for e in d["exercises"]:
                lp = ' <span class="x-chip lp" style="font-size:11px">LP</span>' if e["lp"] else ""
                alt = f' <span class="x-meta">({esc(e["alt"])})</span>' if e["alt"] else ""
                rows.append(f'<div class="x-li" style="display:block"><div class="x-row"><span>{esc(e["name"])}{alt}{lp}</span>'
                            f'<span class="r">{esc(presc(e))}</span></div>'
                            f'<div class="x-meta">{esc(rir_txt(e))}, descanso {esc(rest_txt(e))}. {esc(e["tip"])}</div></div>')
            H(f'<div class="x-list">{"".join(rows)}</div>')
    st.caption("LP = parciales en estiramiento: en la última serie, al llegar al fallo, suma 3–5 repeticiones "
               "parciales en la parte más estirada.")


# =============================================================================
# 15. VISTA: RUNNING
# =============================================================================
def view_run():
    t1, t2, t3 = st.tabs(["Correr", "Historial", "Plan"])
    with t1:
        run_train()
    with t2:
        guarded(view_run_history)
    with t3:
        guarded(view_run_plan)


@st.fragment
def run_train():
    guarded(_run_train)


def _run_train():
    S = st.session_state
    flash_show()
    d = today()
    r = active_run(ver())
    sound = settings().get("sound", "1") == "1"
    if r and r["status"] == "in_progress":
        plan = RUN_PLAN[int(r["plan_week"] or 1) - 1]
        H(f'<div style="margin-top:8px" class="x-row"><b style="font-size:17px">Semana {plan["week"]} del plan</b>'
          f'{tag("En curso", "run")}</div><div class="x-meta">{esc(plan["desc"].capitalize())}.</div>')
        frame(run_html(plan["segs"], r["started_at"], r["paused_total"], r["paused_at"], sound), 190)
        a, b = st.columns(2)
        if r["paused_at"] is not None:
            a.button("Reanudar", type="primary", key="run_resume", on_click=cb_run_resume, args=(r["id"],), **btn_w("play_arrow"))
        else:
            a.button("Pausar", key="run_pause", on_click=cb_run_pause, args=(r["id"],), **btn_w("pause"))
        b.button("Terminar", type="primary" if r["paused_at"] is None else "secondary", key="run_finish",
                 on_click=cb_run_finish, args=(r["id"],), **btn_w("flag"))
        st.caption("Ritmo conversacional (zona 2). Los avisos suenan mientras la pantalla esté encendida y la app abierta; "
                   "si la página se recarga, el tiempo sigue corriendo.")
        with st.expander("Descartar esta carrera"):
            st.button("Descartar sin guardar", key="run_cancel", on_click=cb_run_cancel, args=(r["id"],), **btn_w("delete"))
        return
    if r and r["status"] == "to_log":
        plan = RUN_PLAN[int(r["plan_week"] or 1) - 1]
        el = run_elapsed(r, time.time())
        init_state("rl_min", round(el / 60, 1))
        init_state("rl_km", None)
        init_state("rl_rpe", 5)
        init_state("rl_feel", RUN_FEEL[0])
        init_state("rl_all", True)
        H(f'<div style="margin-top:8px"><b style="font-size:19px">Registra tu carrera</b>'
          f'<div class="x-meta">Semana {plan["week"]}: objetivo {esc(plan["target"])}. Tiempo medido: {mmss(el)}.</div></div>')
        a, b = st.columns(2)
        a.number_input("Distancia (km)", 0.0, 60.0, step=0.1, key="rl_km", format="%.2f", placeholder="Ej. 2.6")
        b.number_input("Tiempo (min)", 0.0, 400.0, step=0.5, key="rl_min", format="%g")
        st.slider("Esfuerzo percibido (1 muy fácil, 10 máximo)", 1, 10, key="rl_rpe")
        st.selectbox("¿Cómo te sentiste?", RUN_FEEL, key="rl_feel")
        st.toggle("Completé todos los intervalos", key="rl_all")
        st.text_input("Notas", key="rl_notes", placeholder="Ruta, clima, molestias…")
        st.button("Guardar carrera", type="primary", key="rl_save", on_click=cb_run_save, args=(r["id"],), **btn_w("check"))
        st.button("Descartar", key="rl_cancel", on_click=cb_run_cancel, args=(r["id"],), **btn_w("delete"))
        return

    pw_now = plan_week_for(d)
    init_state("run_week", pw_now)
    st.selectbox("Semana del plan", list(range(1, WEEKS + 1)), key="run_week",
                 format_func=lambda w: f"Semana {w}" + (" (la de esta semana)" if w == pw_now else ""))
    plan = RUN_PLAN[int(S["run_week"]) - 1]
    ws = week_start_of(d)
    done_week = [x_ for x_ in runs_list(ver()) if x_["status"] == "finished" and ws <= date.fromisoformat(x_["date"]) <= ws + timedelta(days=6)]
    tgt = runs_target()
    status = tag(f"{len(done_week)} de {tgt} esta semana", "ok" if len(done_week) >= tgt else "wait")
    H(f'<div class="x-panel x-edge" style="--c:{ORANGE};margin-top:4px"><div class="x-row">'
      f'<div class="x-day sm" style="color:{ORANGE}">Semana {plan["week"]}</div>{status}</div>'
      f'<div class="x-text">{esc(plan["desc"].capitalize())}.</div>'
      f'<div class="x-chips"><span class="x-chip">Objetivo {esc(plan["target"])}</span>'
      f'<span class="x-chip">{plan["minutes"]} min{" aprox." if plan.get("open") else ""}</span></div>'
      f'{seg_bar(plan["segs"])}'
      f'<div class="x-meta" style="margin-top:8px">{plate_dot("#6B737B", 9)} caminar &nbsp; {plate_dot(ORANGE, 9)} trotar '
      f'&nbsp; {plate_dot(BLUE, 9)} enfriar</div></div>')
    if plan.get("open"):
        st.caption("Semana 8: la fase de 5 km está calculada en unos 35 minutos; si terminas antes, toca Terminar.")
    st.button("Empezar carrera guiada", type="primary", key="run_start", on_click=cb_run_start, args=(plan["week"],),
              **btn_w("directions_run"))
    st.caption("Mantén siempre un ritmo conversacional: base aeróbica sin fatigar las piernas para el gym.")
    with st.expander("Registrar una carrera sin guía"):
        init_state("rm_date", d)
        st.date_input("Fecha", key="rm_date", max_value=d)
        a, b = st.columns(2)
        init_state("rm_km", None)
        a.number_input("Distancia (km)", 0.0, 60.0, step=0.1, key="rm_km", format="%.2f", placeholder="Ej. 3.0")
        init_state("rm_min", None)
        b.number_input("Tiempo (min)", 0.0, 400.0, step=0.5, key="rm_min", format="%g", placeholder="Ej. 32")
        init_state("rm_week", int(S["run_week"]))
        st.selectbox("Semana del plan", list(range(1, WEEKS + 1)), key="rm_week", format_func=lambda w: f"Semana {w}")
        init_state("rm_rpe", 5)
        st.slider("Esfuerzo percibido", 1, 10, key="rm_rpe")
        st.selectbox("¿Cómo te sentiste?", RUN_FEEL, key="rm_feel")
        st.text_input("Notas", key="rm_notes")
        st.button("Guardar carrera", key="rm_save", on_click=cb_run_manual, **btn_w("save"))


def view_run_history():
    runs = [r for r in runs_list(ver()) if r["status"] == "finished" and r["distance_km"]]
    if not runs:
        st.info("Aún no hay carreras registradas. La primera aparecerá aquí con su distancia y ritmo.")
        return
    km = sum(float(r["distance_km"]) for r in runs)
    paces = [r["duration_s"] / r["distance_km"] for r in runs if r["duration_s"] and r["distance_km"]]
    longest = max(float(r["distance_km"]) for r in runs)
    H(f'<div class="x-row" style="justify-content:flex-start;gap:26px;margin:8px 0 4px">'
      f'<div><div class="x-num" style="font-size:30px">{fmt_w(round(km, 1))}</div><div class="x-meta">km en total</div></div>'
      f'<div><div class="x-num" style="font-size:30px">{len(runs)}</div><div class="x-meta">carreras</div></div>'
      f'<div><div class="x-num" style="font-size:30px">{fmt_w(longest)}</div><div class="x-meta">más larga (km)</div></div>'
      f'<div><div class="x-num" style="font-size:30px">{mmss(min(paces)) if paces else "—"}</div><div class="x-meta">mejor ritmo /km</div></div></div>')
    dates = [pd.Timestamp(r["date"]) for r in runs]
    fig = go.Figure(go.Bar(x=dates, y=[float(r["distance_km"]) for r in runs], marker_color=ORANGE,
                           hovertemplate="<b>%{x|%d/%m/%Y}</b><br>%{y:.2f} km<extra></extra>"))
    fig.add_hline(y=5, line_dash="dot", line_color=CHALK, annotation_text="5 km", annotation_position="top left")
    base_layout(fig, 220)
    fig.update_yaxes(range=[0, max(5.5, longest * 1.15)], title_text="Distancia (km)")
    style_time_axis(fig, dates)
    show_chart(fig, "run_km")
    pr = [(pd.Timestamp(r["date"]), r["duration_s"] / 60 / r["distance_km"]) for r in runs if r["duration_s"]]
    if len(pr) >= 2:
        fig2 = go.Figure(go.Scatter(x=[p[0] for p in pr], y=[p[1] for p in pr], mode="lines+markers",
                                    line=dict(color=CHALK, width=2), marker=dict(size=8),
                                    hovertemplate="<b>%{x|%d/%m/%Y}</b><br>%{y:.2f} min/km<extra></extra>"))
        base_layout(fig2, 200)
        fig2.update_yaxes(autorange="reversed", title_text="Ritmo (min/km, arriba es más rápido)")
        style_time_axis(fig2, [p[0] for p in pr])
        show_chart(fig2, "run_pace")
    items = []
    for r in reversed(runs[-15:]):
        d_ = date.fromisoformat(r["date"])
        right = f'{fmt_w(r["distance_km"])} km, {hms(r["duration_s"])}, {pace_txt(r["duration_s"], r["distance_km"])}'
        sub = ", ".join(z for z in [f'semana {r["plan_week"]}' if r["plan_week"] else "", f'esfuerzo {r["rpe"]}/10' if r["rpe"] else "",
                                    (r["feel"] or "").lower(), r["notes"] or ""] if z)
        items.append(f'<div class="x-li" style="display:block"><div class="x-row"><span>{esc(dia_corto(d_))}</span>'
                     f'<span class="r" style="color:{CHALK}">{esc(right)}</span></div><div class="x-meta">{esc(sub)}</div></div>')
    H('<div class="x-sec">Carreras</div><div class="x-list">' + "".join(items) + "</div>")
    with st.expander("Borrar una carrera"):
        opts = {r["id"]: f'{dia_corto(date.fromisoformat(r["date"]))}, {fmt_w(r["distance_km"])} km' for r in reversed(runs)}
        pick = st.selectbox("Carrera", list(opts), format_func=lambda k: opts[k], key="run_del_pick")
        st.button("Borrar", key="run_del_btn", on_click=cb_run_delete, args=(pick,), **btn_w("delete"))


def view_run_plan():
    runs = [r for r in runs_list(ver()) if r["status"] == "finished"]
    pw_now = plan_week_for(today())
    rows = []
    for p in RUN_PLAN:
        n = sum(1 for r in runs if int(r["plan_week"] or 0) == p["week"])
        t = tag("Hecha", "ok") if n else (tag("Esta semana", "run") if p["week"] == pw_now else "")
        rows.append(f'<div class="x-li" style="display:block"><div class="x-row"><b>Semana {p["week"]}</b>{t}</div>'
                    f'<div class="x-text" style="margin-top:2px">{esc(p["desc"].capitalize())}.</div>'
                    f'<div class="x-meta">Objetivo {esc(p["target"])}, {p["minutes"]} min{" aprox." if p.get("open") else ""}</div>'
                    f'{seg_bar(p["segs"])}</div>')
    H('<div class="x-text" style="margin-top:8px">Progresión de 8 semanas a 5 km. Ritmo conversacional (zona 2) '
      'siempre: construye base aeróbica sin fatigar las piernas.</div><div class="x-list">' + "".join(rows) + "</div>")


# =============================================================================
# 16. VISTA: COMIDA
# =============================================================================
def view_food():
    t1, t2, t3 = st.tabs(["Día", "Historial", "Metas"])
    with t1:
        guarded(view_food_day)
    with t2:
        guarded(view_food_history)
    with t3:
        guarded(view_food_goals)


def view_food_day():
    S = st.session_state
    d = today()
    init_state("meal_date", d)
    if S["meal_date"] > d:
        S["meal_date"] = d
    a, b, c = st.columns([1, 4, 1], vertical_alignment="bottom")
    a.button("" if MATERIAL else "‹", key="md_prev", on_click=cb_meal_day, args=(-1,), help="Día anterior", **btn_w("chevron_left"))
    b.date_input("Día", key="meal_date", max_value=d, label_visibility="collapsed", format="DD/MM/YYYY")
    c.button("" if MATERIAL else "›", key="md_next", on_click=cb_meal_day, args=(1,), help="Día siguiente",
             disabled=S["meal_date"] >= d, **btn_w("chevron_right"))
    md = S["meal_date"]
    rows = meals_on(ver(), str(md))
    T = get_targets(md)
    tot = [sum(float(r[i] or 0) for r in rows) for i in (2, 3, 4, 5)]
    left = T["cal"] - tot[0]
    left_txt = f"te quedan {left:.0f}" if left >= 0 else f"pasaste la meta por {-left:.0f}"
    H(f'<div class="x-panel" style="margin-top:6px"><div class="x-meta">{"Hoy" if md == d else esc(fecha_es(md))}</div>'
      f'<div><span class="x-num" style="font-size:48px;line-height:1">{fmt_n(tot[0])}</span>'
      f'<span class="x-meta"> de {fmt_n(T["cal"])} kcal, {left_txt}</span></div>'
      + bar(min(tot[0] / T["cal"], 1) if T["cal"] else 0, YELLOW if left >= 0 else RED)
      + '<div style="margin-top:14px">'
      + macro_bar("Proteína", tot[1], T["prot"], "g", CHALK) + macro_bar("Carbohidratos", tot[2], T["carbs"], "g", "#9AA1A8")
      + macro_bar("Grasas", tot[3], T["fat"], "g", "#9AA1A8") + "</div></div>")

    # --- registrar ---
    H('<div class="x-sec">Registrar comida</div>')
    st.text_area("Qué comiste", placeholder="Ej. 150 g de pechuga asada, 1 taza de arroz y medio aguacate", height=80,
                 key="meal_text", label_visibility="collapsed")
    if st.button("Calcular macros con IA", type="primary", key="btn_ai", **btn_w("auto_awesome")):
        text = (S.get("meal_text") or "").strip()
        if not text:
            st.warning("Escribe qué comiste.")
        else:
            with st.spinner("Calculando macros…"):
                try:
                    est = parse_meal(text)
                    S["pending_meal"] = dict(id=new_meal_id(), date=str(md),
                                             desc=", ".join(i.name for i in est.items) or text,
                                             items=[i.model_dump() for i in est.items])
                    S["pm_desc"] = S["pending_meal"]["desc"]
                    S["pm_cal"], S["pm_p"] = float(est.total_calories), float(est.total_protein_g)
                    S["pm_c"], S["pm_f"] = float(est.total_carbs_g), float(est.total_fat_g)
                except QuotaError as e:
                    st.warning(str(e))
                except Exception as e:
                    st.error(str(e))
    p = S.get("pending_meal")
    if p:
        items = "".join(f'<div class="x-li"><span>{esc(it["name"])}<span class="x-meta"> P {it["protein_g"]:.0f}, '
                        f'C {it["carbs_g"]:.0f}, G {it["fat_g"]:.0f}</span></span><span class="r">{it["calories"]:.0f} kcal</span></div>'
                        for it in p["items"])
        H(f'<div class="x-panel"><b>Revisa antes de guardar</b><div class="x-list">{items}</div></div>')
        st.text_input("Descripción", key="pm_desc")
        a, b = st.columns(2)
        a.number_input("Calorías", 0.0, 6000.0, step=10.0, key="pm_cal", format="%.0f")
        b.number_input("Proteína (g)", 0.0, 500.0, step=1.0, key="pm_p", format="%.0f")
        a, b = st.columns(2)
        a.number_input("Carbohidratos (g)", 0.0, 900.0, step=1.0, key="pm_c", format="%.0f")
        b.number_input("Grasas (g)", 0.0, 400.0, step=1.0, key="pm_f", format="%.0f")
        a, b = st.columns([2, 1])
        a.button("Guardar comida", type="primary", key="btn_save_meal", on_click=cb_save_pending_meal, **btn_w("check"))
        b.button("Descartar", key="btn_discard_meal", on_click=cb_discard_meal, **btn_w("close"))

    freq = frequent_meals(ver())
    if freq:
        H('<div class="x-meta" style="margin:14px 0 6px">Repetir una comida frecuente</div>')
        for i, (desc, cal, pr, ca, fa) in enumerate(freq):
            short = desc if len(desc) <= 42 else desc[:40] + "…"
            st.button(f"{short}  ({cal:.0f} kcal)", key=f"freq_{i}", on_click=cb_repeat_meal,
                      args=(desc, cal, pr, ca, fa), **btn_w("add"))

    with st.expander("Registro manual"):
        st.text_input("Descripción", key="mm_desc")
        a, b = st.columns(2)
        a.number_input("Calorías", 0.0, 6000.0, 0.0, 10.0, key="mm_cal", format="%.0f")
        b.number_input("Proteína (g)", 0.0, 500.0, 0.0, 1.0, key="mm_p", format="%.0f")
        a, b = st.columns(2)
        a.number_input("Carbohidratos (g)", 0.0, 900.0, 0.0, 1.0, key="mm_c", format="%.0f")
        b.number_input("Grasas (g)", 0.0, 400.0, 0.0, 1.0, key="mm_f", format="%.0f")
        st.button("Guardar comida", key="btn_manual_meal", on_click=cb_save_manual_meal, **btn_w("save"))

    H(f'<div class="x-sec">Comidas {"de hoy" if md == d else "del " + esc(fecha_corta(md))}</div>')
    if not rows:
        st.caption("Sin comidas registradas en este día.")
    for mid, desc, cal, pr, ca, fa in rows:
        c1, c2 = st.columns([6, 1], vertical_alignment="center")
        c1.markdown(f'<div class="x-li" style="border:0;padding:4px 0"><span>{esc(desc or "Comida")}'
                    f'<div class="x-meta">P {float(pr):.0f} g, C {float(ca):.0f} g, G {float(fa):.0f} g</div></span>'
                    f'<span class="x-num" style="font-size:20px;color:{YELLOW}">{float(cal):.0f}</span></div>',
                    unsafe_allow_html=True)
        c2.button("" if MATERIAL else "Borrar", key=f"del_meal_{mid}", on_click=cb_delete_meal, args=(mid,),
                  help="Borrar comida", **btn_w("delete"))


def view_food_history():
    md = meals_daily_df(ver())
    if md.empty:
        st.info("Aún no hay comidas registradas.")
        return
    T = get_targets(today())
    cutoff = pd.Timestamp(today()) - pd.Timedelta(days=13)
    m = md[md["date"] >= cutoff]
    if m.empty:
        st.caption("Sin comidas en las últimas dos semanas.")
    else:
        fig = go.Figure(go.Bar(x=m["date"], y=m["cal"], marker_color=[RED if v > T["cal"] else YELLOW for v in m["cal"]],
                               hovertemplate="<b>%{x|%d/%m/%Y}</b><br>%{y:.0f} kcal<extra></extra>"))
        fig.add_hline(y=T["cal"], line_dash="dash", line_color=CHALK, annotation_text="Meta", annotation_position="top left")
        base_layout(fig, 240)
        fig.update_yaxes(range=[0, max(m["cal"].max(), T["cal"]) * 1.2], title_text="kcal")
        style_time_axis(fig, m["date"])
        show_chart(fig, "nu_cal")
        st.caption("Rojo: día por encima de la meta calórica.")
        fig = go.Figure(go.Scatter(x=m["date"], y=m["prot"], mode="lines+markers", line=dict(color=CHALK, width=2.5),
                                   marker=dict(size=8), hovertemplate="<b>%{x|%d/%m/%Y}</b><br>%{y:.0f} g<extra></extra>"))
        fig.add_hline(y=T["prot"], line_dash="dash", line_color=YELLOW, annotation_text="Meta", annotation_position="top left")
        base_layout(fig, 200)
        rng = nice_range(m["prot"].tolist() + [T["prot"]])
        fig.update_yaxes(range=rng, title_text="Proteína (g)")
        style_time_axis(fig, m["date"])
        show_chart(fig, "nu_prot")
    wk = md.copy()
    wk["sem"] = wk["date"].dt.to_period("W-FRI").apply(lambda p_: p_.start_time)
    agg = wk.groupby("sem").agg(Kcal=("cal", "mean"), Proteína=("prot", "mean"), Carbs=("carbs", "mean"),
                                Grasas=("fat", "mean"), Días=("cal", "size")).reset_index().sort_values("sem", ascending=False).head(8)
    agg["Semana"] = agg["sem"].map(lambda t: "sáb " + fecha_corta(t.date()))
    H('<div class="x-sec">Promedio diario por semana</div>')
    st.dataframe(agg[["Semana", "Días", "Kcal", "Proteína", "Carbs", "Grasas"]].round(0), hide_index=True, **df_w())


def view_food_goals():
    T = get_targets(today())
    with st.form("goals_form"):
        a, b = st.columns(2)
        a.number_input("Calorías (kcal)", 1000, 6000, int(min(max(T["cal"], 1000), 6000)), 50, key="g_cal")
        b.number_input("Proteína (g)", 30, 400, int(min(max(T["prot"], 30), 400)), 5, key="g_prot")
        a, b = st.columns(2)
        a.number_input("Carbohidratos (g)", 20, 900, int(min(max(T["carbs"], 20), 900)), 10, key="g_carbs")
        b.number_input("Grasas (g)", 10, 300, int(min(max(T["fat"], 10), 300)), 5, key="g_fat")
        st.form_submit_button("Guardar metas", type="primary", on_click=cb_save_goals, **fsb_w())
    st.caption("Las metas valen desde hoy y se mantienen en los días siguientes hasta que las cambies.")


# =============================================================================
# 17. VISTA: AJUSTES
# =============================================================================
BACKUP_TABLES = {
    "series": ("sets_log", "date, session_id, exercise, set_no"),
    "sesiones": ("sessions", "date"),
    "carreras": ("runs", "date"),
    "comidas": ("meals", "date, id"),
    "metas_y_sueno": ("daily_metrics", "date"),
    "recuperacion": ("recovery_log", "date"),
    "medidas_corporales": ("body_metrics", "date"),
    "progresion": ("progression_log", "id"),
    "entrenamientos_antiguos": ("workouts", "date, id"),
    "ajustes": ("settings", "key"),
    "cargas_confirmadas": ("load_targets", "exercise"),
    "config_ejercicios": ("exercise_config", "exercise"),
    "programa": ("programs", "id"),
    "semanas_bloque": ("program_weeks", "week_no"),
}


def table_columns(table):
    return [r[1] for r in q(f"PRAGMA table_info({table})")]


def restore_backup(bundle):
    done = {}
    for name, (table, _) in BACKUP_TABLES.items():
        rows = bundle.get(name) or []
        if not rows:
            continue
        cols = set(table_columns(table))
        stmts = []
        for r in rows:
            keys = [k for k in r if k in cols]
            if keys:
                stmts.append((f"INSERT OR REPLACE INTO {table} ({', '.join(keys)}) VALUES ({', '.join('?' for _ in keys)})",
                              [r[k] for k in keys]))
        for i in range(0, len(stmts), 200):
            batch(stmts[i:i + 200])
        done[name] = len(stmts)
    for k in ("_settings", "_pstart", "_excfg", "_targets"):
        st.session_state.pop(k, None)
    bump(True)
    return done


def view_settings():
    S = st.session_state
    s = settings()
    H('<div class="x-sec" style="margin-top:8px">Perfil</div>')
    init_state("cfg_name", s.get("name", "Luis"))
    st.text_input("Tu nombre", key="cfg_name", on_change=cb_pref, args=("name", "cfg_name"))
    init_state("cfg_unit", unit())
    st.selectbox("Unidad de peso", ["kg", "lb"], key="cfg_unit", on_change=cb_unit_change)

    H(f'<div class="x-sec">{PROGRAM_NAME}</div>')
    init_state("cfg_start", program_start())
    st.date_input("Inicio del bloque (se ajusta al sábado de esa semana)", key="cfg_start", format="DD/MM/YYYY")
    st.button("Guardar inicio", key="cfg_start_btn", on_click=cb_save_program, **btn_w("event"))
    wk = week_number(today())
    st.caption(f"Hoy es la semana {wk} de {WEEKS}." if 1 <= wk <= WEEKS else
               "El bloque aún no empieza; puedes entrenar igual y la rotación funciona normal." if wk < 1
               else "El bloque de 8 semanas ya terminó.")
    init_state("cfg_runs", runs_target())
    st.number_input("Carreras por semana", 1, 5, step=1, key="cfg_runs", on_change=cb_pref, args=("runs_per_week", "cfg_runs"))

    H('<div class="x-sec">Durante el entrenamiento</div>')
    init_state("cfg_auto", s.get("auto_rest", "1") == "1")
    st.toggle("Iniciar el descanso al completar una serie", key="cfg_auto", on_change=cb_pref, args=("auto_rest", "cfg_auto", True))
    init_state("cfg_sound", s.get("sound", "1") == "1")
    st.toggle("Sonido y vibración al terminar descansos y fases", key="cfg_sound", on_change=cb_pref, args=("sound", "cfg_sound", True))
    init_state("cfg_quotes", quotes_on())
    st.toggle("Mostrar frases de motivación", key="cfg_quotes", on_change=cb_pref, args=("quotes", "cfg_quotes", True))

    H('<div class="x-sec">Respaldo</div>')
    store = db()
    if store.mode == "turso":
        st.caption("Almacenamiento: Turso (persistente).")
    else:
        st.warning(f"Almacenamiento temporal: tus datos se borran cuando la app se reinicia. {store.reason} "
                   "Agrégalos en Manage app, Settings, Secrets, y descarga un respaldo.")
    if st.toggle("Preparar archivos de respaldo", key="prep_export"):
        bundle = {}
        for name, (table, order) in BACKUP_TABLES.items():
            try:
                df = qdf(f"SELECT * FROM {table} ORDER BY {order}")
            except Exception:
                continue
            bundle[name] = json.loads(df.to_json(orient="records", force_ascii=False))
            if name in ("series", "sesiones", "carreras", "comidas"):
                st.download_button(f"{name}.csv ({len(df)} filas)", df.to_csv(index=False).encode("utf-8-sig"),
                                   file_name=f"gains_{name}.csv", mime="text/csv", key=f"dl_{name}", **dl_w())
        st.download_button("Respaldo completo (JSON)", json.dumps(bundle, ensure_ascii=False, indent=1).encode("utf-8"),
                           file_name=f"gains_backup_{today()}.json", mime="application/json", key="dl_json",
                           type="primary", **dl_w())
    up = st.file_uploader("Restaurar un respaldo (.json)", type=["json"], key="restore_file")
    if up is not None:
        try:
            bundle = json.loads(up.getvalue().decode("utf-8"))
            counts = {k: len(v or []) for k, v in bundle.items() if k in BACKUP_TABLES}
        except Exception:
            st.error("El archivo no es un respaldo válido de Gains OS.")
            return
        if not any(counts.values()):
            st.caption("El respaldo está vacío.")
        else:
            st.caption("Contenido: " + ", ".join(f"{k} {v}" for k, v in counts.items() if v)
                       + ". Los registros con el mismo identificador se reemplazan; no se duplican.")
            if st.button("Restaurar datos", type="primary", key="restore_btn", **btn_w("restore")):
                try:
                    res = restore_backup(bundle)
                    st.success("Datos restaurados: " + ", ".join(f"{k} {v}" for k, v in res.items()))
                except Exception as e:
                    st.error(f"No se pudo restaurar: {friendly(e)}")


# =============================================================================
# 18. MAIN
# =============================================================================
VIEWS = {"hoy": view_home, "gym": view_gym, "run": view_run, "food": view_food, "cfg": view_settings}


def main():
    st.set_page_config(page_title="Gains OS", page_icon=page_icon(), layout="centered", initial_sidebar_state="collapsed")
    st.markdown(CSS, unsafe_allow_html=True)
    try:
        db()
    except Exception as e:
        st.error(f"No se pudo conectar a la base de datos: {friendly(e)}")
        st.button("Reintentar", key="retry_db", **btn_w("refresh"))
        st.stop()
    S = st.session_state
    init_state("_ver", int(time.time() * 1000))
    init_state("_hver", int(time.time() * 1000))
    if S.get("nav") not in KEY_BY_NAV:
        try:
            qv = st.query_params.get("v")
        except Exception:
            qv = None
        S["nav"] = NAV_BY_KEY.get(qv, NAV[0])
    with st.container(key="topnav"):
        st.radio("Navegación", NAV, key="nav", horizontal=True, label_visibility="collapsed")
    key = KEY_BY_NAV.get(S["nav"], "hoy")
    try:
        if st.query_params.get("v") != key:
            st.query_params["v"] = key
    except Exception:
        pass
    if key not in ("gym", "run"):          # gym y running muestran sus avisos dentro de su fragmento
        flash_show()
    guarded(VIEWS[key])


if __name__ == "__main__":
    main()
