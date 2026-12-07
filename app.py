"""
Sistema de Dietas — Centro Médico Elohim
Gestión de alimentación para pacientes internados (Piso 5, Piso 6, UCI)
"""

import os
import re
import json
import unicodedata
import psycopg2
from psycopg2.extras import RealDictCursor
from datetime import datetime, date, timezone, timedelta

DR_TZ = timezone(timedelta(hours=-4))
def now_dr():
    return datetime.now(DR_TZ).strftime('%Y-%m-%d %H:%M:%S')
def now_dr_iso(timespec='auto'):
    """Fecha y hora de AHORA en República Dominicana (UTC-4), en formato ISO sin zona.
    Antes varias acciones guardaban datetime.now() (hora del servidor, UTC) y salían 4 horas adelantadas."""
    return datetime.now(DR_TZ).replace(tzinfo=None).isoformat(timespec=timespec)
AUTO_ALTA_TAG = ' (alta automática)'

def today_dr():
    """Fecha de HOY en hora de República Dominicana (UTC-4), no la del servidor (UTC).
    Sin esto, entre 8pm y medianoche hora RD el servidor ya "cree" que es el día
    siguiente y los pedidos registrados en esa ventana quedan con la fecha
    equivocada — invisibles para cafetería cuando busca "hoy"."""
    return datetime.now(DR_TZ).date()
from flask import Flask, render_template, request, redirect, url_for, session, jsonify
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'dieta-elohim-2025')

PASSWORDS = {
    'piso5':       os.environ.get('PASS_PISO5',  'Piso5Elohim'),
    'piso6':       os.environ.get('PASS_PISO6',  'Piso6Elohim'),
    'piso9':       os.environ.get('PASS_PISO9',  'Piso9Elohim'),
    'uci':         os.environ.get('PASS_UCI',    'UCIElohim'),
    'emergencia':  os.environ.get('PASS_EMG',    'EmergenciaElohim'),
    'ucin':        os.environ.get('PASS_UCIN',   'UCINElohim'),
    'cafeteria':   os.environ.get('PASS_CAF',    'CafetElohim'),
    'gerencia':    os.environ.get('PASS_GER',    'GerenciaElohim'),
}

ROLE_NAMES = {
    'piso5':      'Enfermería — Piso 5',
    'piso6':      'Enfermería — Piso 6',
    'piso9':      'Enfermería — Piso 9',
    'uci':        'Enfermería — UCI',
    'emergencia': 'Enfermería — Emergencia',
    'ucin':       'Enfermería — UCIN',
    'cafeteria':  'Cafetería',
    'gerencia':   'Gerencia',
}

FLOOR_LABEL = {
    'piso5':      'Piso 5',
    'piso6':      'Piso 6',
    'piso9':      'Piso 9',
    'uci':        'UCI',
    'emergencia': 'Emergencia',
    'ucin':       'UCIN',
}

# Pisos/unidades cuyas "habitaciones" son en realidad camas numeradas (dropdown 1-5)
BED_BASED_FLOORS = ('uci', 'piso9')

NURSES = [
    'YUSMARI LOPEZ',
    'ADALGISA CONCEPCION',
    'KENIA MOORE',
    'SALDYS BENIGNO',
    'ALEXANDER MEJIA',
    'NOEMI GOMEZ',
    'IRIS ABAD',
    'EDITH EVANGELISTA',
    'MILENA FREITES',
    'DECENA DOMINGA',
    'BONIFACIA BELTRAN',
    'KATERIN MEDINA',
    'NARDELIS RODRIGUEZ',
    'ISAUL ROMERO',
    'BELKIS PORTES',
    'EMMANUEL MORETA',
    'CRISARDI PORTOLATIN',
    'RODDYS TEJADA RODRIGUEZ',
]

DIET_OPTIONS = {
    'corriente': {
        'desayuno': [
            'Avena cocida en leche descremada (250ml)',
            '2 huevos hervidos o revueltos',
            '2 rebanadas de pan integral',
            'Porción de fruta blanda (lechosa, sandía, melón o guineo)',
            'Té o café',
        ],
        'almuerzo': [
            'Sopa de vegetales con pollo',
            '1 taza de arroz blanco o integral / Trigo',
            'Pechuga de pollo a la plancha (120-150g)',
            'Vegetales cocidos (zanahoria, auyama, brócoli, coliflor, repollo)',
            'Ensalada fresca según tolerancia',
            'Jugo natural sin azúcar añadida',
        ],
        'cena': [
            'Pescado al horno o pollo desmenuzado (120g)',
            'Puré de papa / yautía / batata / plátano maduro',
            'Vegetales cocidos',
            'Huevo hervido (alternativa proteica)',
            'Queso mozzarella o Gouda (alternativa proteica)',
        ],
    },
    'blanda': {
        'desayuno': [
            'Avena cocida en leche descremada (250ml)',
            '2 huevos hervidos o revueltos',
            'Porción de fruta blanda (lechosa, melón, guineo, sandía)',
            'Té o café según tolerancia',
            'Yogurt griego',
        ],
        'almuerzo': [
            'Vegetales cocidos (zanahoria, brócoli, auyama, coliflor)',
            'Ensalada fresca según tolerancia',
            'Puré de papa / yautía / auyama / plátano maduro',
            'Pollo desmenuzado (150-200g)',
            'Sopas licuadas',
        ],
        'cena': [
            'Pescado al horno o pollo desmenuzado (120g)',
            'Puré de papa / yautía / batata / plátano maduro',
            'Vegetales cocidos blandos',
            'Sopa de vegetales',
            'Huevo hervido (alternativa proteica)',
            'Queso mozzarella o Gouda (alternativa proteica)',
        ],
    },
    'liquida': {
        'desayuno': [
            'Avena licuada en leche descremada',
            'Jugo natural sin azúcar añadida',
            'Té o infusión sin azúcar',
            'Caldo de pollo liviano',
        ],
        'almuerzo': [
            'Sopa licuada de vegetales con pollo',
            'Caldo de pollo o res desgrasado',
            'Jugo natural sin azúcar',
            'Gelatina sin azúcar',
        ],
        'cena': [
            'Sopa licuada de vegetales',
            'Caldo desgrasado',
            'Jugo natural sin azúcar',
            'Infusión / té sin azúcar',
        ],
    },
}

CONDITION_NOTES = {
    'normal':      None,
    'diabetico':   'Sin azúcar refinada · Frutas bajo índice glucémico · Carbohidratos en porciones controladas · NO jugos azucarados · Proteína en cada comida',
    'renal':       'Limitar potasio y fósforo · Proteínas controladas · Evitar exceso de lácteos · Sin sal añadida',
    'disfagia':    'Consistencia licuada o puré · Evitar sólidos duros · Espesar líquidos según indicación médica',
    'cardiopatia': 'Bajo sodio · Bajo en grasa saturada · Sin sal añadida · Evitar fritos y embutidos',
}

CONDITION_LABEL = {
    'normal':      'Normal',
    'diabetico':   'Diabético',
    'renal':       'Insuf. Renal',
    'disfagia':    'Disfagia',
    'cardiopatia': 'Cardiopatía',
}

MEAL_TIMES = [
    ('desayuno', 'Desayuno', '7:30 AM'),
    ('almuerzo', 'Almuerzo', '12:30 PM'),
    ('cena',     'Cena',     '6:30 PM'),
]

# ─── MENÚS POR DÍA ──────────────────────────────────────────────────────────
DAY_NAMES = ['lunes', 'martes', 'miercoles', 'jueves', 'viernes', 'sabado', 'domingo']
DAY_NAMES_ES = ['Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo']
MONTH_NAMES_ES = ['Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio',
                  'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre']

def today_label_es(d=None):
    d = d or today_dr()
    return f"{DAY_NAMES_ES[d.weekday()]}, {d.day} de {MONTH_NAMES_ES[d.month - 1]} {d.year}"

MENU_NORMAL = {
    'lunes':     {
        'desayuno': ['Avena con galletas de soda'],
        'almuerzo': ['Pescado a la plancha con mangú y ensalada hervida'],
        'cena':     ['Quesadilla con jugo de lechosa y avena'],
    },
    'martes':    {
        'desayuno': ['Cereal y leche'],
        'almuerzo': ['Sopa de pollo con arroz'],
        'cena':     ['Sandwich con jugo de lechosa'],
    },
    'miercoles': {
        'desayuno': ['Desayuno de frutas'],
        'almuerzo': ['Trigo con pollo desmenuzado y ensalada hervida'],
        'cena':     ['Jugo de pera/piña con tortilla de huevo'],
    },
    'jueves':    {
        'desayuno': ['Avena con galletas'],
        'almuerzo': ['Carne molida con yautía'],
        'cena':     ['Sopa de pollo'],
    },
    'viernes':   {
        'desayuno': ['Maicena'],
        'almuerzo': ['Moro con pollo desmenuzado y ensalada'],
        'cena':     ['Sandwich con jugo'],
    },
    'sabado':    {
        'desayuno': ['Pan con huevo hervido y jugo de lechosa'],
        'almuerzo': ['Guineo, carne molida y ensalada verde'],
        'cena':     ['Quesadilla con jugo de piña'],
    },
    'domingo':   {
        'desayuno': ['Avena con galletas de soda'],
        'almuerzo': ['Sopa de pollo con arroz'],
        'cena':     ['Sandwich con jugo'],
    },
}

MENU_DIABETICO = {
    'lunes':     {
        'desayuno': ['Pan integral con huevo revuelto y jugo'],
        'almuerzo': ['Mangú, ensalada hervida y carne molida'],
        'cena':     ['Mangú con queso'],
    },
    'martes':    {
        'desayuno': ['Guineos y huevos hervidos'],
        'almuerzo': ['Sopa de pollo'],
        'cena':     ['Yautía con queso mozzarella'],
    },
    'miercoles': {
        'desayuno': ['Auyama y huevo revuelto'],
        'almuerzo': ['Trigo con pollo desmenuzado y ensalada'],
        'cena':     ['Guineo con huevo hervido'],
    },
    'jueves':    {
        'desayuno': ['Pan integral con huevo hervido'],
        'almuerzo': ['Guineo con pollo'],
        'cena':     ['Sopa de pollo'],
    },
    'viernes':   {
        'desayuno': ['Pan integral con jamón y jugo de lechosa'],
        'almuerzo': ['Guinéitos con pollo desmenuzado'],
        'cena':     ['Yautía y huevo hervido'],
    },
    'sabado':    {
        'desayuno': ['Pan con huevo hervido'],
        'almuerzo': ['Puré de guineo con carne molida y ensalada verde'],
        'cena':     ['Auyama con jamón y jugo de piña'],
    },
    'domingo':   {
        'desayuno': ['Guineo con jamón'],
        'almuerzo': ['Sopa de pollo con arroz'],
        'cena':     ['Quesadilla con jugo de lechosa'],
    },
}

# Opciones Dra. Eridania — se combinan con los menús diarios en el panel de cafetería
CAFETERIA_OPTIONS = {
    'corriente': {
        'desayuno': [
            'Avena cocida en leche descremada (250ml)',
            '2 huevos hervidos o revueltos',
            '2 rebanadas de pan integral',
            'Fruta blanda (lechosa/sandía/melón/guineo)',
            'Té o café',
        ],
        'almuerzo': [
            'Sopa de vegetales con pollo',
            'Pechuga de pollo a la plancha (120-150g)',
            'Arroz blanco o integral / Trigo (1 taza)',
            'Vegetales cocidos',
            'Ensalada fresca',
            'Jugo natural sin azúcar',
        ],
        'cena': [
            'Pescado al horno (120g)',
            'Pollo desmenuzado (120g)',
            'Puré de papa / Yautía / Batata / Plátano maduro',
            'Vegetales cocidos',
            'Huevo hervido',
            'Queso mozzarella o Gouda',
        ],
    },
    'blanda': {
        'desayuno': [
            'Avena en leche descremada',
            '2 huevos hervidos o revueltos',
            'Fruta blanda',
            'Té o café',
            'Yogurt Griego',
        ],
        'almuerzo': [
            'Vegetales cocidos',
            'Ensalada fresca',
            'Puré de papa / Yautía / Auyama / Plátano maduro',
            'Pollo desmenuzado (150-200g)',
            'Sopas licuadas',
        ],
        'cena': [
            'Pollo desmenuzado',
            'Pescado al horno',
            'Puré de papa / Plátano maduro / Yautía',
            'Vegetales cocidos',
            'Sopa de vegetales',
            'Huevo hervido',
            'Queso',
        ],
    },
    'diabetico': {
        'desayuno': [
            'Avena cocida sin azúcar',
            '2 huevos hervidos o revueltos',
            'Pan integral',
            'Fruta bajo índice glucémico (melón/fresa/manzana)',
            'Té o café sin azúcar',
        ],
        'almuerzo': [
            'Sopa de vegetales con pollo (sin papa)',
            'Pechuga de pollo a la plancha (120-150g)',
            'Arroz integral / Trigo (½ taza)',
            'Vegetales cocidos',
            'Ensalada fresca',
            'Agua o jugo sin azúcar',
        ],
        'cena': [
            'Pescado al horno (120g)',
            'Pollo desmenuzado (120g)',
            'Yautía / Batata / Plátano maduro (pequeña porción)',
            'Vegetales cocidos',
            'Huevo hervido',
            'Queso mozzarella bajo en grasa',
        ],
    },
    'otra': {
        'desayuno': [
            'Huevo', 'Queso', 'Leche', 'Pan integral',
            'Yogur Griego', 'Porción de fruta', 'Avena', 'Maicena', 'Harina del negrito',
        ],
        'almuerzo': [
            'Pollo', 'Pescado', 'Carne', 'Arroz', 'Trigo', 'Víveres', 'Vegetales',
        ],
        'cena': [
            'Pollo', 'Pescado', 'Carne', 'Puré de papa', 'Plátano maduro',
            'Yautía', 'Vegetales', 'Sopa de vegetales', 'Huevo hervido', 'Queso',
        ],
    },
}


# ─── TEMPLATE FILTERS ───────────────────────────────────────────────────────
@app.template_filter('fmt_time')
def fmt_time(value):
    """'2026-07-14T02:13:45' → '2:13 AM'"""
    if not value:
        return '—'
    try:
        if isinstance(value, datetime):
            dt = value
        else:
            dt = datetime.fromisoformat(str(value))
        return dt.strftime('%-I:%M %p')
    except Exception:
        return str(value)[11:16]

@app.template_filter('fmt_datetime')
def fmt_datetime(value):
    """'2026-07-14T02:13:45' → '2026-07-14  2:13 AM'"""
    if not value:
        return '—'
    try:
        if isinstance(value, datetime):
            dt = value
        else:
            dt = datetime.fromisoformat(str(value))
        return dt.strftime('%Y-%m-%d  %-I:%M %p')
    except Exception:
        return str(value)[:16].replace('T', ' ')


# ─── DATABASE ───────────────────────────────────────────────────────────────
def get_db():
    conn = psycopg2.connect(os.environ['DATABASE_URL'])
    return conn


def init_db():
    conn = get_db()
    cur = conn.cursor()
    cur.execute('''
        CREATE TABLE IF NOT EXISTS patients (
            id            SERIAL PRIMARY KEY,
            name          TEXT NOT NULL,
            floor         TEXT NOT NULL,
            room          TEXT NOT NULL,
            diet_type     TEXT NOT NULL DEFAULT 'corriente',
            condition     TEXT NOT NULL DEFAULT 'normal',
            edad          INTEGER,
            sexo          TEXT DEFAULT 'masculino',
            notes         TEXT DEFAULT '',
            active        INTEGER DEFAULT 1,
            registered_by TEXT,
            created_at    TEXT,
            updated_at    TEXT
        )
    ''')
    # Agregar columnas nuevas si no existen (para BD ya creada con esquema viejo)
    for stmt in [
        "ALTER TABLE patients ADD COLUMN IF NOT EXISTS edad INTEGER",
        "ALTER TABLE patients ADD COLUMN IF NOT EXISTS sexo TEXT DEFAULT 'masculino'",
        "ALTER TABLE patients ADD COLUMN IF NOT EXISTS active INTEGER DEFAULT 1",
        "ALTER TABLE patients ADD COLUMN IF NOT EXISTS registered_by TEXT",
        "ALTER TABLE patients ADD COLUMN IF NOT EXISTS updated_at TEXT",
        "ALTER TABLE patients ADD COLUMN IF NOT EXISTS updated_by TEXT",
        "ALTER TABLE patients ADD COLUMN IF NOT EXISTS transfer_to TEXT",
        "ALTER TABLE patients ADD COLUMN IF NOT EXISTS transfer_at TEXT",
        "ALTER TABLE patients ADD COLUMN IF NOT EXISTS transfer_by TEXT",
    ]:
        cur.execute(stmt)
    cur.execute('''
        CREATE TABLE IF NOT EXISTS meal_orders (
            id               SERIAL PRIMARY KEY,
            patient_id       INTEGER NOT NULL REFERENCES patients(id),
            order_date       TEXT NOT NULL,
            meal_date        TEXT,
            meal_time        TEXT NOT NULL,
            diet_type        TEXT DEFAULT 'corriente',
            condition        TEXT DEFAULT 'normal',
            meal_notes       TEXT DEFAULT '',
            dieta_cero       INTEGER DEFAULT 0,
            options_selected TEXT DEFAULT '[]',
            confirmed        INTEGER DEFAULT 0,
            confirmed_by     TEXT,
            confirmed_at     TEXT,
            extra_notes      TEXT DEFAULT '',
            delivery_status  TEXT DEFAULT 'pendiente',
            nurse_received   INTEGER DEFAULT 0
        )
    ''')
    # Agregar columnas nuevas a meal_orders si no existen
    for stmt in [
        "ALTER TABLE meal_orders ADD COLUMN IF NOT EXISTS diet_type TEXT DEFAULT 'corriente'",
        "ALTER TABLE meal_orders ADD COLUMN IF NOT EXISTS condition TEXT DEFAULT 'normal'",
        "ALTER TABLE meal_orders ADD COLUMN IF NOT EXISTS meal_notes TEXT DEFAULT ''",
        "ALTER TABLE meal_orders ADD COLUMN IF NOT EXISTS dieta_cero INTEGER DEFAULT 0",
        "ALTER TABLE meal_orders ADD COLUMN IF NOT EXISTS updated_at TEXT",
        "ALTER TABLE meal_orders ADD COLUMN IF NOT EXISTS updated_by TEXT",
        "ALTER TABLE meal_orders ADD COLUMN IF NOT EXISTS deleted_at TEXT DEFAULT NULL",
        "ALTER TABLE meal_orders ADD COLUMN IF NOT EXISTS deleted_by TEXT DEFAULT NULL",
        "ALTER TABLE meal_orders ADD COLUMN IF NOT EXISTS created_at TEXT DEFAULT NULL",
        "ALTER TABLE meal_orders ADD COLUMN IF NOT EXISTS created_by TEXT DEFAULT NULL",
    ]:
        cur.execute(stmt)
    conn.commit()
    cur.close()
    conn.close()


# ─── AUTH ────────────────────────────────────────────────────────────────────
@app.route('/', methods=['GET'])
def root():
    return redirect(url_for('dieta_login'))


@app.route('/login', methods=['GET', 'POST'])
def dieta_login():
    error = None
    if request.method == 'POST':
        pwd = request.form.get('password', '').strip()
        for role, secret in PASSWORDS.items():
            if pwd == secret:
                session['dieta_role'] = role
                if role == 'cafeteria':
                    return redirect(url_for('dieta_cafeteria'))
                elif role == 'gerencia':
                    return redirect(url_for('dieta_gerencia'))
                else:
                    return redirect(url_for('dieta_nurse'))
        error = 'Contraseña incorrecta'
    return render_template('dieta_login.html', error=error)


@app.route('/logout')
def dieta_logout():
    session.pop('dieta_role', None)
    return redirect(url_for('dieta_login'))


@app.route('/piso9-directo')
def piso9_directo():
    # Piso 9 se usa solo ocasionalmente (cuando los demás pisos están llenos),
    # así que su acceso no requiere contraseña — entra directo al panel de enfermería.
    session['dieta_role'] = 'piso9'
    return redirect(url_for('dieta_nurse'))


NURSE_ROLES = ('piso5', 'piso6', 'piso9', 'uci', 'emergencia', 'ucin')

# Pisos que pueden RECIBIR pacientes transferidos (piso5, piso6, piso9)
TRANSFER_DEST_FLOORS = ('piso5', 'piso6', 'piso9')
# Unidades que sirven de ORIGEN para transferencias (emergencia/uci/ucin/piso9)
TRANSFER_SOURCE_FLOORS = ('emergencia', 'uci', 'ucin', 'piso9')

HORAS_ALTA_RECIENTE = 48

def _corte_alta_reciente():
    """Hora límite (ISO, hora RD): las altas de UCI/emergencia posteriores a esta hora todavía se pueden
    recibir como traslado (alguien pudo marcar 'Alta' cuando en realidad el paciente pasó a otro piso)."""
    return (datetime.now(DR_TZ) - timedelta(hours=HORAS_ALTA_RECIENTE)).replace(tzinfo=None).isoformat(timespec='seconds')

def nurse_required():
    role = session.get('dieta_role')
    if role not in NURSE_ROLES:
        return redirect(url_for('dieta_login'))
    return None


# ─── NURSE VIEW ───────────────────────────────────────────────────────────────
@app.route('/api/nurse/select', methods=['POST'])
def select_nurse():
    if nurse_required(): return jsonify({'error': 'unauthorized'}), 403
    name = request.json.get('name', '').strip()
    if not name:
        return jsonify({'error': 'invalid'}), 400
    session['nurse_name'] = name
    return jsonify({'ok': True})


@app.route('/nurse')
def dieta_nurse():
    redir = nurse_required()
    if redir: return redir
    role = session['dieta_role']
    today_str = today_dr().strftime('%Y-%m-%d')
    today_day = DAY_NAMES[today_dr().weekday()]
    today_lbl = today_label_es()
    conn = get_db()
    cur = conn.cursor(cursor_factory=RealDictCursor)
    cur.execute(
        'SELECT * FROM patients WHERE floor=%s AND active=1 ORDER BY room', (role,)
    )
    patients = cur.fetchall()
    cur.execute(
        '''SELECT mo.* FROM meal_orders mo
           JOIN patients p ON mo.patient_id = p.id
           WHERE p.floor=%s AND p.active=1
           ORDER BY COALESCE(mo.meal_date, mo.order_date), mo.meal_time''',
        (role,)
    )
    orders = cur.fetchall()
    # Pacientes transferibles (piso5, piso6 y piso9 pueden recibir)
    transferable = []
    if role in TRANSFER_DEST_FLOORS:
        placeholders = ','.join(['%s'] * len(TRANSFER_SOURCE_FLOORS))
        cur.execute(
            f"""SELECT * FROM patients WHERE floor IN ({placeholders}) AND floor != %s
                AND transfer_to IS NULL
                AND (active=1 OR (active=0 AND updated_at >= %s))
                ORDER BY active DESC, floor, created_at DESC""",
            (*TRANSFER_SOURCE_FLOORS, role, _corte_alta_reciente())
        )
        transferable = cur.fetchall()
    # Traspasos dirigidos a ESTE piso: la enfermera de origen los marcó y aquí deben recibirse
    cur.execute(
        "SELECT * FROM patients WHERE active=1 AND transfer_to=%s AND floor != %s ORDER BY transfer_at",
        (role, role)
    )
    incoming = cur.fetchall()
    cur.close()
    conn.close()
    # orders_map: {patient_id: {date_str: {meal_time: order_dict}}}
    orders_map = {}
    for o in orders:
        row = dict(o)
        try:
            row['options_list'] = json.loads(row.get('options_selected') or '[]')
        except Exception:
            row['options_list'] = []
        meal_d = row.get('meal_date') or row.get('order_date') or today_str
        # Calcular el día de semana CORRECTO para esta comida específica
        try:
            meal_d_obj = date.fromisoformat(meal_d)
            row['meal_day'] = DAY_NAMES[meal_d_obj.weekday()]
        except Exception:
            row['meal_day'] = today_day
        pid = o['patient_id']
        if pid not in orders_map:
            orders_map[pid] = {}
        if meal_d not in orders_map[pid]:
            orders_map[pid][meal_d] = {}
        # Las comidas eliminadas se muestran como "Eliminada" (quedan registradas),
        # pero si el mismo horario tiene una comida activa, esa es la que se muestra.
        prev = orders_map[pid][meal_d].get(o['meal_time'])
        if prev is not None and not prev.get('deleted_at') and row.get('deleted_at'):
            continue
        orders_map[pid][meal_d][o['meal_time']] = row
    # Construir etiquetas de fecha para todas las fechas únicas en orders_map
    date_labels = {}
    for pid_map in orders_map.values():
        for d_str in pid_map.keys():
            if d_str not in date_labels:
                try:
                    d_obj = date.fromisoformat(d_str)
                    date_labels[d_str] = today_label_es(d_obj)
                except Exception:
                    date_labels[d_str] = d_str
    return render_template('dieta_nurse.html',
                           patients=patients,
                           orders_map=orders_map,
                           date_labels=date_labels,
                           transferable=transferable,
                           incoming=incoming,
                           nurse_roles=NURSE_ROLES,
                           role=role,
                           role_name=ROLE_NAMES[role],
                           floor_label=FLOOR_LABEL[role],
                           floor_label_map=FLOOR_LABEL,
                           today=today_str,
                           today_day=today_day,
                           today_label=today_lbl,
                           menu_normal=MENU_NORMAL,
                           menu_diabetico=MENU_DIABETICO,
                           diet_options=DIET_OPTIONS,
                           condition_notes=CONDITION_NOTES,
                           condition_label=CONDITION_LABEL,
                           condition_label_full=CONDITION_LABEL,
                           nurses=NURSES,
                           active_nurse=session.get('nurse_name', ''))


@app.route('/api/floor/status')
def floor_status():
    redir = nurse_required()
    if redir: return jsonify({'error': 'unauthorized'}), 403
    role = session['dieta_role']
    today_str = today_dr().strftime('%Y-%m-%d')
    conn = get_db()
    cur = conn.cursor(cursor_factory=RealDictCursor)
    cur.execute(
        '''SELECT mo.patient_id, mo.meal_time, mo.delivery_status,
                  COALESCE(mo.meal_date, mo.order_date) as meal_d
           FROM meal_orders mo
           JOIN patients p ON mo.patient_id = p.id
           WHERE p.floor=%s AND p.active=1 AND mo.deleted_at IS NULL''',
        (role,)
    )
    orders = cur.fetchall()
    cur.close()
    conn.close()
    result = {f"{o['patient_id']}_{o['meal_d']}_{o['meal_time']}": (o['delivery_status'] or 'pendiente') for o in orders}
    return jsonify(result)


_NOMBRE_RUIDO = {'de', 'del', 'la', 'las', 'los', 'el', 'y'}


def _tokens_nombre(s):
    s = unicodedata.normalize('NFD', (s or '').lower())
    s = ''.join(ch for ch in s if unicodedata.category(ch) != 'Mn')
    s = re.sub(r'[^a-z0-9 ]+', ' ', s)
    return {t for t in s.split() if t and t not in _NOMBRE_RUIDO}


def _paciente_duplicado(cur, name, floor, room):
    """Devuelve el paciente ACTIVO que parece ser el mismo (misma habitación en el piso, o
    nombre con 2+ palabras en común, o idéntico), o None. Evita el doble registro del mismo paciente."""
    nuevo = _tokens_nombre(name)
    room_n = re.sub(r'\s+', '', (room or '').lower())
    cur.execute('SELECT id, name, floor, room FROM patients WHERE active=1')
    for p in cur.fetchall():
        if p['floor'] == floor and room_n and re.sub(r'\s+', '', (p['room'] or '').lower()) == room_n:
            return {**p, 'motivo': 'habitacion'}
        otro = _tokens_nombre(p['name'])
        comunes = nuevo & otro
        if nuevo and otro and (len(comunes) >= 2 or (len(nuevo) == 1 and nuevo == otro)):
            return {**p, 'motivo': 'nombre'}
    return None


@app.route('/api/patient/add', methods=['POST'])
def add_patient():
    if nurse_required(): return jsonify({'error': 'unauthorized'}), 403
    d = request.json
    role = session['dieta_role']
    # La edad es obligatoria (cafetería la necesita en cada pedido) y la condición debe elegirse
    # (salvo dieta cero, donde no se prepara comida). Se valida aquí también, no solo en pantalla.
    try:
        edad = int(str(d.get('edad')).strip())
    except (TypeError, ValueError):
        edad = None
    if edad is None or not 0 <= edad <= 120:
        return jsonify({'ok': False, 'error': 'La edad del paciente es obligatoria (0 a 120).'}), 400
    if not d.get('dieta_cero') and d.get('condition') not in ('normal', 'diabetico', 'renal', 'disfagia', 'cardiopatia'):
        return jsonify({'ok': False, 'error': 'Elige la condición del paciente (o "Sin condición especial").'}), 400
    d['edad'] = edad
    conn = get_db()
    cur = conn.cursor(cursor_factory=RealDictCursor)
    # Anti-duplicados: mismo paciente anotado dos veces (nombre escrito distinto) inflaba los pedidos.
    if not d.get('confirmar_distinto'):
        dup = _paciente_duplicado(cur, d['name'], role, d['room'])
        if dup:
            cur.close(); conn.close()
            donde = f"{FLOOR_LABEL.get(dup['floor'], dup['floor'])}, hab/cama {dup['room']}"
            if dup['motivo'] == 'habitacion':
                msg = f"Ya hay un paciente activo en esa habitación: {dup['name']} ({donde})."
            else:
                msg = f"Ya existe un paciente activo con nombre parecido: {dup['name']} ({donde})."
            return jsonify({'ok': False, 'duplicado': True, 'error': msg, 'existente': {'id': dup['id'], 'name': dup['name'], 'floor': dup['floor']}}), 409
    nurse_name = session.get('nurse_name', role)
    now_str = now_dr()
    cur.execute(
        '''INSERT INTO patients (name, floor, room, diet_type, condition, edad, sexo, notes, registered_by, created_at)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id''',
        (d['name'].strip(), role, d['room'].strip(), d['diet_type'], d.get('condition', 'normal'),
         d.get('edad'), d.get('sexo', 'masculino'), d.get('notes', ''), nurse_name, now_str)
    )
    pid = cur.fetchone()['id']
    meal_time = d.get('meal_time', 'desayuno')
    today_str = today_dr().strftime('%Y-%m-%d')
    meal_date = d.get('meal_date', today_str)
    cur.execute(
        '''INSERT INTO meal_orders (patient_id, order_date, meal_date, meal_time, diet_type, condition, meal_notes, dieta_cero, options_selected, confirmed, extra_notes, created_at, created_by)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,0,%s,%s,%s)''',
        (pid, today_str, meal_date, meal_time,
         d.get('diet_type', 'corriente'), d.get('condition', 'normal'),
         d.get('meal_notes', ''), 1 if d.get('dieta_cero') else 0,
         '[]', d.get('notes', ''), now_str, nurse_name)
    )
    conn.commit()
    cur.close()
    conn.close()
    session.pop('nurse_name', None)
    return jsonify({'ok': True, 'id': pid})


@app.route('/api/patient/<int:pid>/update', methods=['POST'])
def update_patient(pid):
    if nurse_required(): return jsonify({'error': 'unauthorized'}), 403
    d = request.json
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        'UPDATE patients SET diet_type=%s, condition=%s, notes=%s, updated_at=%s WHERE id=%s',
        (d['diet_type'], d.get('condition', 'normal'), d.get('notes', ''), now_dr_iso(), pid)
    )
    conn.commit()
    cur.close()
    conn.close()
    return jsonify({'ok': True})


@app.route('/api/patient/<int:pid>/move', methods=['POST'])
def move_patient(pid):
    """Cambiar de habitación/cama a un paciente ya registrado, dentro del mismo
    piso o hacia otro piso distinto. Solo puede moverlo la enfermera del piso
    donde el paciente está activo actualmente. Cambio directo, sin confirmación
    del piso destino."""
    if nurse_required(): return jsonify({'error': 'unauthorized'}), 403
    role = session['dieta_role']
    d = request.json or {}
    new_floor = d.get('floor', '').strip()
    new_room  = d.get('room', '').strip()
    if not new_floor or new_floor not in FLOOR_LABEL:
        return jsonify({'error': 'Piso inválido'}), 400
    if not new_room:
        return jsonify({'error': 'Habitación o cama requerida'}), 400
    conn = get_db()
    cur = conn.cursor(cursor_factory=RealDictCursor)
    cur.execute('SELECT * FROM patients WHERE id=%s AND active=1', (pid,))
    patient = cur.fetchone()
    if not patient:
        cur.close(); conn.close()
        return jsonify({'error': 'Paciente no encontrado'}), 404
    if patient['floor'] != role:
        cur.close(); conn.close()
        return jsonify({'error': 'Solo el piso donde está activo el paciente puede moverlo'}), 403
    mover = session.get('nurse_name', role)
    cur.execute(
        'UPDATE patients SET floor=%s, room=%s, updated_at=%s, updated_by=%s WHERE id=%s',
        (new_floor, new_room, now_dr(), mover, pid)
    )
    conn.commit()
    cur.close()
    conn.close()
    return jsonify({'ok': True, 'from_floor': patient['floor'], 'to_floor': new_floor, 'room': new_room})


@app.route('/api/patient/<int:pid>/add-meal', methods=['POST'])
def add_meal(pid):
    """Agregar un pedido de comida a un paciente ya registrado (sin duplicar el paciente)."""
    if nurse_required(): return jsonify({'error': 'unauthorized'}), 403
    d = request.json
    today_str = today_dr().strftime('%Y-%m-%d')
    meal_time = d.get('meal_time', 'almuerzo')
    meal_date = d.get('meal_date', today_str)
    conn = get_db()
    cur = conn.cursor(cursor_factory=RealDictCursor)
    # Solo crear si no existe ya para este paciente/fecha/tiempo
    cur.execute(
        'SELECT id FROM meal_orders WHERE patient_id=%s AND COALESCE(meal_date, order_date)=%s AND meal_time=%s AND deleted_at IS NULL',
        (pid, meal_date, meal_time)
    )
    if not cur.fetchone():
        nurse_name = session.get('nurse_name', session.get('dieta_role', ''))
        cur.execute(
            '''INSERT INTO meal_orders (patient_id, order_date, meal_date, meal_time, diet_type, condition, meal_notes, dieta_cero, options_selected, confirmed, extra_notes, created_at, created_by)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,0,%s,%s,%s)''',
            (pid, today_str, meal_date, meal_time,
             d.get('diet_type', 'corriente'), d.get('condition', 'normal'),
             d.get('meal_notes', ''), 1 if d.get('dieta_cero') else 0,
             '[]', d.get('meal_notes', ''), now_dr(), nurse_name)
        )
        conn.commit()
        result = {'ok': True, 'created': True}
    else:
        result = {'ok': True, 'created': False, 'msg': 'Ya existe un pedido para ese tiempo de comida'}
    cur.close()
    conn.close()
    return jsonify(result)


@app.route('/api/patient/<int:pid>/discharge', methods=['POST'])
def discharge_patient(pid):
    if nurse_required(): return jsonify({'error': 'unauthorized'}), 403
    conn = get_db()
    cur = conn.cursor()
    nurse = session.get('nurse_name', session.get('dieta_role', ''))
    cur.execute('UPDATE patients SET active=0, transfer_to=NULL, transfer_at=NULL, transfer_by=NULL, updated_at=%s, updated_by=%s WHERE id=%s',
                (now_dr_iso('seconds'), nurse, pid))
    # Al dar de alta, se cancelan las comidas de FECHAS FUTURAS que ya estaban pedidas (por ejemplo el
    # desayuno de mañana pedido anoche). Así no se cuentan ni se facturan comidas que nunca se sirvieron.
    # Es una baja lógica (se puede restaurar); las comidas de hoy no se tocan.
    cur.execute(
        "UPDATE meal_orders SET deleted_at=%s, deleted_by=%s "
        "WHERE patient_id=%s AND deleted_at IS NULL AND COALESCE(meal_date, order_date) > %s",
        (now_dr_iso('seconds'), (nurse or '') + AUTO_ALTA_TAG, pid, today_dr().strftime('%Y-%m-%d'))
    )
    conn.commit()
    cur.close()
    conn.close()
    return jsonify({'ok': True})


@app.route('/api/meal/<int:order_id>/restore', methods=['POST'])
def restore_meal_order(order_id):
    """Restaura una comida eliminada sin querer (baja lógica). SOLO gerencia."""
    rol = session.get('dieta_role')
    if rol != 'gerencia':
        return jsonify({'error': 'unauthorized'}), 403
    quien = session.get('nurse_name', rol)
    conn = get_db()
    cur = conn.cursor(cursor_factory=RealDictCursor)
    cur.execute('SELECT * FROM meal_orders WHERE id=%s', (order_id,))
    o = cur.fetchone()
    if not o or not o['deleted_at']:
        cur.close(); conn.close()
        return jsonify({'error': 'Esa comida no está eliminada'}), 400
    cur.execute(
        """SELECT 1 FROM meal_orders WHERE patient_id=%s AND meal_time=%s AND deleted_at IS NULL
           AND COALESCE(meal_date, order_date)=COALESCE(%s, %s)""",
        (o['patient_id'], o['meal_time'], o['meal_date'], o['order_date'])
    )
    if cur.fetchone():
        cur.close(); conn.close()
        return jsonify({'error': 'Ya hay otra comida activa para ese horario'}), 400
    cur.execute('UPDATE meal_orders SET deleted_at=NULL, deleted_by=NULL WHERE id=%s', (order_id,))
    conn.commit()
    cur.close(); conn.close()
    print(f'[Dietas] Comida {order_id} restaurada por {quien}')
    return jsonify({'ok': True})


@app.route('/api/meal/<int:order_id>/delete', methods=['DELETE'])
def delete_meal_order(order_id):
    redir = nurse_required()
    if redir: return jsonify({'error': 'unauthorized'}), 403
    nurse = session.get('nurse_name', session.get('dieta_role', ''))
    now_str = now_dr_iso('seconds')
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        'UPDATE meal_orders SET deleted_at=%s, deleted_by=%s WHERE id=%s AND deleted_at IS NULL',
        (now_str, nurse, order_id)
    )
    conn.commit()
    cur.close()
    conn.close()
    return jsonify({'ok': True})


@app.route('/api/patient/<int:pid>/traspaso', methods=['POST'])
def traspaso_patient(pid):
    """Marca un traspaso a otro piso. El paciente sigue activo en su piso hasta que el destino lo reciba."""
    if nurse_required(): return jsonify({'error': 'unauthorized'}), 403
    role = session['dieta_role']
    destino = ((request.json or {}).get('to') or '').strip()
    if destino not in NURSE_ROLES or destino == role:
        return jsonify({'error': 'Elige un piso de destino válido'}), 400
    nurse = session.get('nurse_name', role)
    conn = get_db()
    cur = conn.cursor(cursor_factory=RealDictCursor)
    cur.execute('SELECT * FROM patients WHERE id=%s', (pid,))
    p = cur.fetchone()
    if not p or not p['active'] or p['floor'] != role:
        cur.close(); conn.close()
        return jsonify({'error': 'Paciente no disponible en este piso'}), 400
    cur.execute('UPDATE patients SET transfer_to=%s, transfer_at=%s, transfer_by=%s, updated_at=%s, updated_by=%s WHERE id=%s',
                (destino, now_dr_iso('seconds'), nurse, now_dr_iso('seconds'), nurse, pid))
    conn.commit()
    cur.close(); conn.close()
    return jsonify({'ok': True, 'to': destino, 'to_label': FLOOR_LABEL.get(destino, destino)})


@app.route('/api/patient/<int:pid>/traspaso/cancelar', methods=['POST'])
def traspaso_cancelar(pid):
    """Cancela un traspaso pendiente (lo puede hacer el piso de origen o el de destino)."""
    if nurse_required(): return jsonify({'error': 'unauthorized'}), 403
    role = session['dieta_role']
    nurse = session.get('nurse_name', role)
    conn = get_db()
    cur = conn.cursor(cursor_factory=RealDictCursor)
    cur.execute('SELECT * FROM patients WHERE id=%s', (pid,))
    p = cur.fetchone()
    if not p or not p['transfer_to'] or role not in (p['floor'], p['transfer_to']):
        cur.close(); conn.close()
        return jsonify({'error': 'No hay un traspaso pendiente para este paciente'}), 400
    cur.execute('UPDATE patients SET transfer_to=NULL, transfer_at=NULL, transfer_by=NULL, updated_at=%s, updated_by=%s WHERE id=%s',
                (now_dr_iso('seconds'), nurse, pid))
    conn.commit()
    cur.close(); conn.close()
    return jsonify({'ok': True})


@app.route('/api/transferable-patients')
def transferable_patients():
    """Pacientes en emergencia/UCI/UCIN disponibles para transferir a piso."""
    redir = nurse_required()
    if redir: return jsonify({'error': 'unauthorized'}), 403
    role = session['dieta_role']
    if role not in TRANSFER_DEST_FLOORS:
        return jsonify({'patients': []})
    conn = get_db()
    cur = conn.cursor(cursor_factory=RealDictCursor)
    placeholders = ','.join(['%s'] * len(TRANSFER_SOURCE_FLOORS))
    cur.execute(
        f"""SELECT * FROM patients WHERE floor IN ({placeholders}) AND floor != %s
            AND transfer_to IS NULL
            AND (active=1 OR (active=0 AND updated_at >= %s))
            ORDER BY active DESC, floor, created_at DESC""",
        (*TRANSFER_SOURCE_FLOORS, role, _corte_alta_reciente())
    )
    patients = [dict(p) for p in cur.fetchall()]
    cur.close()
    conn.close()
    return jsonify({'patients': patients})


@app.route('/api/patient/<int:pid>/transfer', methods=['POST'])
def transfer_patient(pid):
    """Transferir paciente de emergencia/UCI/UCIN a piso."""
    redir = nurse_required()
    if redir: return jsonify({'error': 'unauthorized'}), 403
    role = session['dieta_role']
    d = request.json
    new_room = d.get('room', '').strip()
    if not new_room:
        return jsonify({'error': 'Habitación requerida'}), 400
    conn = get_db()
    cur = conn.cursor(cursor_factory=RealDictCursor)
    # Verificar que el paciente está en una unidad transferible
    cur.execute('SELECT * FROM patients WHERE id=%s', (pid,))
    patient = cur.fetchone()
    # Traspaso dirigido a este piso: lo marcó la enfermera de origen y aquí se recibe
    dirigido = bool(patient) and patient['active'] and patient.get('transfer_to') == role and patient['floor'] != role
    if not dirigido and role not in TRANSFER_DEST_FLOORS:
        cur.close(); conn.close()
        return jsonify({'error': 'Solo enfermeras de piso pueden recibir transferencias'}), 403
    # Se acepta un paciente activo, o uno dado de alta hace poco (alguien pudo marcar «Alta» cuando en
    # realidad pasó a otro piso). En ese caso se reactiva al recibirlo.
    recien_alta = bool(patient) and not patient['active'] and (patient['updated_at'] or '') >= _corte_alta_reciente()
    if not dirigido and (not patient or patient['floor'] not in TRANSFER_SOURCE_FLOORS or patient['floor'] == role
            or not (patient['active'] or recien_alta)):
        cur.close(); conn.close()
        return jsonify({'error': 'Paciente no transferible'}), 400
    origin_floor = patient['floor']
    cur.execute(
        'UPDATE patients SET floor=%s, room=%s, active=1, transfer_to=NULL, transfer_at=NULL, transfer_by=NULL, updated_at=%s, updated_by=%s WHERE id=%s',
        (role, new_room, now_dr_iso(), session.get('nurse_name', role), pid)
    )
    # Si el "Alta" fue en realidad un traslado, se restauran las comidas futuras que el alta canceló sola.
    cur.execute(
        "UPDATE meal_orders SET deleted_at=NULL, deleted_by=NULL "
        "WHERE patient_id=%s AND deleted_by LIKE %s AND COALESCE(meal_date, order_date) >= %s",
        (pid, '%' + AUTO_ALTA_TAG, today_dr().strftime('%Y-%m-%d'))
    )
    conn.commit()
    cur.close()
    conn.close()
    return jsonify({'ok': True, 'from': origin_floor, 'to': role, 'room': new_room})


# ─── CAFETERÍA VIEW ──────────────────────────────────────────────────────────
@app.route('/cafeteria')
def dieta_cafeteria():
    if session.get('dieta_role') != 'cafeteria':
        return redirect(url_for('dieta_login'))
    today = request.args.get('date', today_dr().strftime('%Y-%m-%d'))
    today_date_obj = datetime.strptime(today, '%Y-%m-%d').date()
    today_day = DAY_NAMES[today_date_obj.weekday()]
    conn = get_db()
    cur = conn.cursor(cursor_factory=RealDictCursor)
    # También los pacientes dados de alta que tenían comida ese día: si no, desaparecen
    # del panel y cafetería no entiende por qué ya no está su pedido.
    cur.execute(
        "SELECT * FROM patients WHERE active=1 OR id IN ("
        "SELECT patient_id FROM meal_orders WHERE COALESCE(meal_date, order_date)=%s) ORDER BY floor, room",
        (today,)
    )
    patients = cur.fetchall()
    cur.execute("SELECT * FROM meal_orders WHERE COALESCE(meal_date, order_date)=%s AND deleted_at IS NULL", (today,))
    orders = cur.fetchall()
    # Comidas eliminadas por enfermería: cafetería debe ver que fueron eliminadas
    cur.execute(
        "SELECT patient_id, meal_time, deleted_by, deleted_at, diet_type, delivery_status FROM meal_orders "
        "WHERE COALESCE(meal_date, order_date)=%s AND deleted_at IS NOT NULL ORDER BY deleted_at",
        (today,)
    )
    deleted_rows = cur.fetchall()
    cur.close()
    conn.close()
    deleted_map = {(d['patient_id'], d['meal_time']): dict(d) for d in deleted_rows}
    pat_by_id = {p['id']: p for p in patients}
    deleted_panel = []
    for d in sorted(deleted_rows, key=lambda r: r['deleted_at'] or '', reverse=True):
        p = pat_by_id.get(d['patient_id'])
        if p:
            deleted_panel.append({**dict(d), 'patient_name': p['name'], 'floor': p['floor'], 'room': p['room'], 'edad': p.get('edad')})
    altas_panel = [p for p in patients if not p['active']]
    orders_map = {}
    for o in orders:
        row = dict(o)
        try:
            row['options_list'] = json.loads(row.get('options_selected') or '[]')
        except Exception:
            row['options_list'] = []
        orders_map[(o['patient_id'], o['meal_time'])] = row
    return render_template('dieta_cafeteria.html',
                           deleted_map=deleted_map, deleted_panel=deleted_panel, altas_panel=altas_panel,
                           patients=patients,
                           orders_map=orders_map,
                           today=today,
                           today_day=today_day,
                           menu_normal=MENU_NORMAL,
                           menu_diabetico=MENU_DIABETICO,
                           meal_times=MEAL_TIMES,
                           diet_options=DIET_OPTIONS,
                           cafeteria_options=CAFETERIA_OPTIONS,
                           condition_notes=CONDITION_NOTES,
                           condition_label=CONDITION_LABEL,
                           floor_label=FLOOR_LABEL)


@app.route('/api/order/nurse-received', methods=['POST'])
def nurse_received():
    redir = nurse_required()
    if redir: return jsonify({'error': 'unauthorized'}), 403
    d = request.json
    today_str = today_dr().strftime('%Y-%m-%d')
    meal_date = d.get('meal_date') or today_str
    conn = get_db()
    cur = conn.cursor(cursor_factory=RealDictCursor)
    cur.execute(
        'SELECT id FROM meal_orders WHERE patient_id=%s AND COALESCE(meal_date, order_date)=%s AND meal_time=%s AND deleted_at IS NULL',
        (d['patient_id'], meal_date, d['meal_time'])
    )
    existing = cur.fetchone()
    if existing:
        # Solo actualizar — nunca crear pedidos automáticos
        cur.execute('UPDATE meal_orders SET nurse_received=1 WHERE id=%s', (existing['id'],))
        conn.commit()
    cur.close()
    conn.close()
    return jsonify({'ok': True})


@app.route('/api/order/delivery-status', methods=['POST'])
def update_delivery_status():
    if session.get('dieta_role') != 'cafeteria':
        return jsonify({'error': 'unauthorized'}), 403
    d = request.json
    status = d['status']  # recibido, en_proceso, en_camino, entregado
    confirmed = 1 if status == 'entregado' else 0
    now = now_dr_iso()
    conn = get_db()
    cur = conn.cursor(cursor_factory=RealDictCursor)
    cur.execute(
        'SELECT id FROM meal_orders WHERE patient_id=%s AND COALESCE(meal_date, order_date)=%s AND meal_time=%s AND deleted_at IS NULL',
        (d['patient_id'], d['date'], d['meal_time'])
    )
    existing = cur.fetchone()
    if existing:
        # Solo actualizar — nunca crear pedidos automáticos desde cafetería
        cur.execute(
            'UPDATE meal_orders SET delivery_status=%s, confirmed=%s, confirmed_by=%s, confirmed_at=%s WHERE id=%s',
            (status, confirmed, 'cafeteria', now, existing['id'])
        )
        conn.commit()
    cur.close()
    conn.close()
    return jsonify({'ok': True})


@app.route('/api/meal/<int:order_id>/edit', methods=['POST'])
def edit_meal_order(order_id):
    if nurse_required(): return jsonify({'error': 'unauthorized'}), 403
    d = request.json
    nurse = session.get('nurse_name') or session.get('dieta_role', 'enfermería')
    now_str = now_dr_iso('seconds')
    dieta_cero = bool(d.get('dieta_cero'))
    diet_type = 'cero' if dieta_cero else d.get('diet_type', 'corriente')
    conn = get_db()
    cur = conn.cursor()
    meal_date = d.get('meal_date') or None
    cur.execute(
        '''UPDATE meal_orders
           SET diet_type=%s, condition=%s, meal_notes=%s, dieta_cero=%s,
               meal_date=%s, updated_at=%s, updated_by=%s
           WHERE id=%s''',
        (diet_type, d.get('condition', 'normal'), d.get('meal_notes', ''),
         1 if dieta_cero else 0, meal_date, now_str, nurse, order_id)
    )
    conn.commit()
    cur.close()
    conn.close()
    return jsonify({'ok': True, 'updated_at': now_str, 'updated_by': nurse})


@app.route('/api/order/save', methods=['POST'])
def save_order():
    if session.get('dieta_role') != 'cafeteria':
        return jsonify({'error': 'unauthorized'}), 403
    d = request.json
    now = now_dr_iso()
    conn = get_db()
    cur = conn.cursor(cursor_factory=RealDictCursor)
    cur.execute(
        "SELECT id FROM meal_orders WHERE patient_id=%s AND COALESCE(meal_date, order_date)=%s AND meal_time=%s",
        (d['patient_id'], d['date'], d['meal_time'])
    )
    existing = cur.fetchone()
    if not existing:
        cur.close()
        conn.close()
        return jsonify({'ok': False, 'error': 'pedido no encontrado'})
    cur.execute(
        'UPDATE meal_orders SET options_selected=%s, confirmed=1, confirmed_by=%s, confirmed_at=%s, extra_notes=%s WHERE id=%s',
        (json.dumps(d['options']), 'cafeteria', now, d.get('notes', ''), existing['id'])
    )
    conn.commit()
    cur.close()
    conn.close()
    return jsonify({'ok': True})


# ─── GERENCIA VIEW ────────────────────────────────────────────────────────────
@app.route('/gerencia')
def dieta_gerencia():
    if session.get('dieta_role') != 'gerencia':
        return redirect(url_for('dieta_login'))
    today = request.args.get('date', today_dr().strftime('%Y-%m-%d'))
    floor_filter = request.args.get('floor', 'all')
    today_day = DAY_NAMES[datetime.strptime(today, '%Y-%m-%d').weekday()]
    conn = get_db()
    cur = conn.cursor(cursor_factory=RealDictCursor)
    if floor_filter == 'all':
        cur.execute('SELECT * FROM patients WHERE active=1 ORDER BY floor, room')
    else:
        cur.execute('SELECT * FROM patients WHERE active=1 AND floor=%s ORDER BY room', (floor_filter,))
    patients = cur.fetchall()
    cur.execute("SELECT * FROM meal_orders WHERE COALESCE(meal_date, order_date)=%s AND deleted_at IS NULL", (today,))
    orders = cur.fetchall()
    # Pacientes activos por piso
    floor_counts = {}
    for fk in FLOOR_LABEL:
        cur.execute('SELECT COUNT(*) as cnt FROM patients WHERE active=1 AND floor=%s', (fk,))
        floor_counts[fk] = cur.fetchone()['cnt']
    # Conteos por estado de entrega (basados en meal_date del día seleccionado)
    status_counts = {}
    for st in ('recibido', 'en_proceso', 'en_camino', 'entregado'):
        cur.execute(
            "SELECT COUNT(*) as cnt FROM meal_orders WHERE COALESCE(meal_date, order_date)=%s AND delivery_status=%s AND deleted_at IS NULL", (today, st)
        )
        status_counts[st] = cur.fetchone()['cnt']
    cur.execute(
        "SELECT COUNT(*) as cnt FROM meal_orders WHERE COALESCE(meal_date, order_date)=%s AND nurse_received=1 AND deleted_at IS NULL", (today,)
    )
    status_counts['nurse_received'] = cur.fetchone()['cnt']
    cur.execute(
        "SELECT COUNT(*) as cnt FROM meal_orders WHERE COALESCE(meal_date, order_date)=%s AND dieta_cero=1 AND deleted_at IS NULL", (today,)
    )
    status_counts['dieta_cero'] = cur.fetchone()['cnt']
    cur.execute(
        "SELECT COUNT(*) as cnt FROM meal_orders WHERE COALESCE(meal_date, order_date)=%s AND diet_type='otra' AND deleted_at IS NULL", (today,)
    )
    status_counts['dieta_otra'] = cur.fetchone()['cnt']
    cur.execute(
        "SELECT COUNT(*) as cnt FROM meal_orders WHERE COALESCE(meal_date, order_date)=%s AND deleted_at IS NULL", (today,)
    )
    status_counts['total_orders'] = cur.fetchone()['cnt']
    # Comidas eliminadas por enfermería (quedan registradas para auditoría)
    if floor_filter == 'all':
        cur.execute(
            '''SELECT mo.id, mo.meal_time, mo.created_by, mo.created_at, mo.deleted_by, mo.deleted_at, mo.delivery_status,
                      p.name AS patient_name, p.floor, p.room
               FROM meal_orders mo JOIN patients p ON mo.patient_id = p.id
               WHERE COALESCE(mo.meal_date, mo.order_date)=%s AND mo.deleted_at IS NOT NULL
               ORDER BY mo.deleted_at DESC''', (today,))
    else:
        cur.execute(
            '''SELECT mo.id, mo.meal_time, mo.created_by, mo.created_at, mo.deleted_by, mo.deleted_at, mo.delivery_status,
                      p.name AS patient_name, p.floor, p.room
               FROM meal_orders mo JOIN patients p ON mo.patient_id = p.id
               WHERE COALESCE(mo.meal_date, mo.order_date)=%s AND mo.deleted_at IS NOT NULL AND p.floor=%s
               ORDER BY mo.deleted_at DESC''', (today, floor_filter))
    deleted_orders = cur.fetchall()
    cur.close()
    conn.close()
    orders_map = {}
    for o in orders:
        row = dict(o)
        try:
            row['options_list'] = json.loads(row.get('options_selected') or '[]')
        except Exception:
            row['options_list'] = []
        meal_d = row.get('meal_date') or row.get('order_date') or today
        try:
            meal_d_obj = date.fromisoformat(meal_d)
            row['meal_day'] = DAY_NAMES[meal_d_obj.weekday()]
        except Exception:
            row['meal_day'] = today_day
        orders_map[(o['patient_id'], o['meal_time'])] = row
    return render_template('dieta_gerencia.html',
                           deleted_orders=deleted_orders,
                           patients=patients,
                           orders_map=orders_map,
                           today=today,
                           today_day=today_day,
                           floor_filter=floor_filter,
                           floor_counts=floor_counts,
                           status_counts=status_counts,
                           meal_times=MEAL_TIMES,
                           diet_options=DIET_OPTIONS,
                           menu_normal=MENU_NORMAL,
                           menu_diabetico=MENU_DIABETICO,
                           condition_notes=CONDITION_NOTES,
                           condition_label=CONDITION_LABEL,
                           floor_label=FLOOR_LABEL)


# ─── CONCILIACIÓN DE COMIDAS (formato "Control diario de servicios de comida") ─
PRECIOS_COMIDA = {'desayuno': 450, 'almuerzo': 640, 'cena': 370}   # RD$ sin ITBIS
ITBIS_COMIDA = 0.18
UNIDADES_CONCIL = ['piso5', 'piso6', 'piso9', 'uci', 'emergencia', 'ucin']


def _conciliacion_comidas(inicio, fin):
    """Comidas por unidad y por día de la comida (meal_date), contando una sola vez cada
    paciente+día+tiempo (aunque haya pedidos repetidos), con subtotal, ITBIS y total en RD$."""
    conn = get_db()
    cur = conn.cursor(cursor_factory=RealDictCursor)
    cur.execute(
        '''SELECT DISTINCT mo.patient_id, mo.meal_date, mo.meal_time, p.floor
           FROM meal_orders mo JOIN patients p ON mo.patient_id = p.id
           WHERE mo.deleted_at IS NULL AND mo.meal_date BETWEEN %s AND %s
             AND mo.meal_time IN ('desayuno','almuerzo','cena')''',
        (inicio, fin))
    rows = cur.fetchall()
    cur.close(); conn.close()
    por_dia, tot_u = {}, {}
    for r in rows:
        u = r['floor']
        por_dia.setdefault(r['meal_date'], {}).setdefault(u, {'desayuno': 0, 'almuerzo': 0, 'cena': 0})[r['meal_time']] += 1
        tot_u.setdefault(u, {'desayuno': 0, 'almuerzo': 0, 'cena': 0})[r['meal_time']] += 1
    unidades = [u for u in UNIDADES_CONCIL if u in tot_u] + sorted(u for u in tot_u if u not in UNIDADES_CONCIL)
    tot = {m: sum(tot_u[u][m] for u in unidades) for m in PRECIOS_COMIDA}
    dinero = {}
    for m, precio in PRECIOS_COMIDA.items():
        sub = tot[m] * precio
        dinero[m] = {'precio': precio, 'cant': tot[m], 'sub': sub, 'itbis': round(sub * ITBIS_COMIDA, 2), 'total': round(sub * (1 + ITBIS_COMIDA), 2)}
    dinero['todo'] = {k: round(sum(dinero[m][k] for m in PRECIOS_COMIDA), 2) for k in ('cant', 'sub', 'itbis', 'total')}
    return {'unidades': unidades, 'dias': sorted(por_dia), 'por_dia': por_dia, 'tot_u': tot_u, 'tot': tot, 'dinero': dinero}


# ─── REPORTE GERENCIA ─────────────────────────────────────────────────────────
@app.route('/gerencia/reporte')
def gerencia_reporte():
    if session.get('dieta_role') != 'gerencia':
        return redirect(url_for('dieta_login'))
    today_str = today_dr().strftime('%Y-%m-%d')
    inicio = request.args.get('inicio', today_str)
    fin    = request.args.get('fin',    today_str)
    conn = get_db()
    cur = conn.cursor(cursor_factory=RealDictCursor)
    # Use LEFT(created_at, 10) for safe date-string comparison
    cur.execute(
        "SELECT * FROM patients WHERE LEFT(created_at, 10) BETWEEN %s AND %s ORDER BY floor, created_at",
        (inicio, fin)
    )
    patients = cur.fetchall()
    cur.execute(
        '''SELECT mo.*, p.name as patient_name, p.floor, p.room, p.diet_type,
                  p.condition, p.edad, p.sexo, p.registered_by
           FROM meal_orders mo
           JOIN patients p ON mo.patient_id = p.id
           WHERE mo.order_date BETWEEN %s AND %s AND mo.deleted_at IS NULL
           ORDER BY mo.order_date, p.floor, mo.meal_time''',
        (inicio, fin)
    )
    orders = cur.fetchall()
    cur.close()
    conn.close()
    # Estadísticas
    total_pacientes = len(patients)
    total_pedidos   = len(orders)
    confirmados     = sum(1 for o in orders if o['confirmed'])
    # Totales diarios por tipo de comida (Desayuno/Almuerzo/Cena), con total del período al final
    daily_meal_counts = {}
    for o in orders:
        d = o['meal_date'] or o['order_date']
        mt = o['meal_time']
        if mt not in ('desayuno', 'almuerzo', 'cena'):
            continue
        if d not in daily_meal_counts:
            daily_meal_counts[d] = {'desayuno': 0, 'almuerzo': 0, 'cena': 0}
        daily_meal_counts[d][mt] += 1
    sorted_days = sorted(daily_meal_counts.keys())
    month_meal_totals = {'desayuno': 0, 'almuerzo': 0, 'cena': 0}
    for d in sorted_days:
        for mt in ('desayuno', 'almuerzo', 'cena'):
            month_meal_totals[mt] += daily_meal_counts[d][mt]
    concil = _conciliacion_comidas(inicio, fin)
    return render_template('dieta_reporte.html',
                           concil=concil,
                           patients=patients,
                           orders=orders,
                           inicio=inicio,
                           fin=fin,
                           total_pacientes=total_pacientes,
                           total_pedidos=total_pedidos,
                           confirmados=confirmados,
                           daily_meal_counts=daily_meal_counts,
                           sorted_days=sorted_days,
                           month_meal_totals=month_meal_totals,
                           now=datetime.now(DR_TZ).strftime('%Y-%m-%d %H:%M'),
                           floor_label=FLOOR_LABEL,
                           condition_label=CONDITION_LABEL,
                           MEAL_TIMES=MEAL_TIMES)


# Inicializar DB al arrancar (gunicorn o directo)
init_db()

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5001))
    app.run(host='0.0.0.0', port=port, debug=False)
