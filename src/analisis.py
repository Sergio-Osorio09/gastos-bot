"""Análisis sin categorías: usa el comercio que viene en la descripción.

- comercio(desc): agrupa variantes del mismo comercio ("TAMBO COLONIAL-C49", "TAMBO DAVINCI" -> Tambo).
- top(): comercios donde más gastaste en un mes.
- suscripciones(): cobros que se repiten cada mes (monto parecido, día parecido) y su estado.
- ritmo(): gasto del mes vs. el mes pasado a la misma fecha, y proyección al cierre.
- alerta_suscripcion(): aviso cuando un cobro recurrente sube de precio (lo usa el lector de correos).

Trabaja sobre los registros del Sheet (dicts de get_all_records); solo cuenta Tipo = Gasto
(las devoluciones son gastos negativos y restan).
"""
import re
import calendar
import unicodedata
from collections import defaultdict
from datetime import date, datetime
from statistics import median

import sheets

PERSONAS = ("personas", "Pagos a personas (Plin/Yape/QR)")
CUADRE = ("cuadre", "Gastos sin detalle (cuadre)")
CONECTORES = {"a", "de", "del", "la", "el", "en", "y"}
# Nombres más claros para algunos comercios conocidos (clave = primera palabra).
ALIAS = {"pvea": "Plaza Vea", "anthropic": "Claude (Anthropic)", "pyu": "Cineplanet"}

# ── Utilidades ────────────────────────────────────────────────────────────────

def _norm(s) -> str:
    return unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()

def _md(texto) -> str:
    return re.sub(r"([_*`\[])", r"\\\1", str(texto))

def _fecha(r):
    try:
        return datetime.strptime(str(r.get("Fecha", "")).strip(), "%d/%m/%Y").date()
    except ValueError:
        return None

def _gastos(regs):
    """[(fecha, monto, descripcion)] de los Gastos con fecha válida."""
    salida = []
    for r in regs:
        if str(r.get("Tipo", "")).strip().lower() != "gasto":
            continue
        f = _fecha(r)
        if f:
            salida.append((f, sheets._monto(r), str(r.get("Descripción", ""))))
    return salida

def mes_anterior(y, m):
    return (y - 1, 12) if m == 1 else (y, m - 1)

def nombre_mes(y, m) -> str:
    return f"{sheets.MESES_ES[m]} {y}"

def parsear_mes(arg, hoy: date):
    """'11', 'noviembre', 'nov', '11/2026' -> (año, mes) más reciente que no sea futuro; None si no se entiende."""
    s = _norm(arg).lower().strip()
    m = y = None
    g = re.fullmatch(r"(\d{1,2})(?:[/-](\d{4}))?", s)
    if g:
        m, y = int(g.group(1)), int(g.group(2)) if g.group(2) else None
    else:
        s = "septiembre" if s.startswith("set") else s
        if len(s) >= 3:
            m = next((num for num, nombre in sheets.MESES_ES.items() if nombre.lower().startswith(s)), None)
    if not m or not 1 <= m <= 12:
        return None
    if y is None:
        y = hoy.year if m <= hoy.month else hoy.year - 1
    return y, m

# ── Comercios ─────────────────────────────────────────────────────────────────

def _tokens(desc):
    s = _norm(desc).strip()
    s = re.sub(r"^(devolucion|pago servicio)\s*:\s*", "", s, flags=re.I)
    s = re.sub(r"^[A-Za-z]{2,4}\s?\*\s?", "", s)          # IZI*, PYU*, DLC*, WL * (pasarelas)
    s = re.sub(r"[*\-_/.,:;()#]", " ", s)
    toks = s.split()
    return [t for t in toks if not any(c.isdigit() for c in t)]  # "135 PVEA", "KFC-143", "SB078"

def comercio(desc):
    """(clave, nombre_visible_base) del comercio de una descripción."""
    n = _norm(desc).lower().strip()
    if "(cuadre)" in n:
        return CUADRE
    n = re.sub(r"^devolucion\s*:\s*", "", n)
    if re.match(r"^(plin[-\s]|yape a |pago qr a |transferencia a )", n):
        return PERSONAS
    toks = _tokens(desc)
    if not toks:
        return "otros", "Otros"
    return toks[0].lower(), None

def _bonito(tok: str) -> str:
    if tok.lower() in CONECTORES:
        return tok.lower()
    return tok if tok.isupper() and len(tok) <= 3 else tok.capitalize()

def _nombre_grupo(descs) -> str:
    """Prefijo común de las descripciones del grupo: 'TAMBO DAVINCI' + 'TAMBO COLONIAL' -> 'Tambo'."""
    listas = [_tokens(d) for d in descs]
    listas = [l for l in listas if l]
    if not listas:
        return "Otros"
    comun = []
    for palabras in zip(*listas):
        if len({p.lower() for p in palabras}) == 1:
            comun.append(palabras[0])
        else:
            break
    while len(comun) > 1 and comun[-1].lower() in CONECTORES:
        comun.pop()
    return " ".join(_bonito(t) for t in comun[:4])

def agrupar(gastos):
    """{clave: {"nombre", "total", "n", "items": [(fecha, monto, desc)]}}"""
    g = defaultdict(lambda: {"items": []})
    for f, monto, desc in gastos:
        clave, nombre = comercio(desc)
        g[clave]["items"].append((f, monto, desc))
        if nombre:
            g[clave]["nombre"] = nombre
    for clave, d in g.items():
        d["total"] = round(sum(m for _, m, _ in d["items"]), 2)
        d["n"] = sum(1 for _, m, _ in d["items"] if m > 0)
        d.setdefault("nombre", ALIAS.get(clave) or _nombre_grupo([x for _, _, x in d["items"]]))
    return dict(g)

# ── /top ──────────────────────────────────────────────────────────────────────

def top(regs, y, m, n=10) -> str:
    gastos = [g for g in _gastos(regs) if (g[0].year, g[0].month) == (y, m)]
    titulo = f"*Top comercios · {nombre_mes(y, m)}*"
    if not gastos:
        return f"{titulo}\n\nNo hay gastos en ese mes."
    grupos = sorted(agrupar(gastos).values(), key=lambda d: -d["total"])
    total = sum(d["total"] for d in grupos)
    L = [titulo, ""]
    for i, d in enumerate(grupos[:n], 1):
        pct = d["total"] / total * 100 if total > 0 else 0
        veces = f" · {d['n']} veces" if d["n"] > 1 else ""
        L.append(f"{i}. {_md(d['nombre'])}: S/ {d['total']:.2f} ({pct:.0f}%){veces}")
    resto = grupos[n:]
    if resto:
        L.append(f"   y {len(resto)} comercios mas: S/ {sum(d['total'] for d in resto):.2f}")
    L.append(f"\nTotal gastos: S/ {total:.2f}")
    return "\n".join(L)

# ── Suscripciones ─────────────────────────────────────────────────────────────

def _sumar_mes(f: date, dia: int) -> date:
    y, m = (f.year + 1, 1) if f.month == 12 else (f.year, f.month + 1)
    return date(y, m, min(dia, calendar.monthrange(y, m)[1]))

def suscripciones(regs, hoy: date = None):
    """Cobros que se repiten: >= 3 meses distintos con monto parecido (±15 % de la mediana),
    como mucho ~1 por mes y en un día del mes parecido. Devuelve dicts ordenados por monto."""
    hoy = hoy or sheets.ahora().date()
    salida = []
    for clave, d in agrupar(_gastos(regs)).items():
        if clave in (PERSONAS[0], CUADRE[0], "otros"):
            continue
        items = sorted((f, m) for f, m, _ in d["items"] if m > 0 and f <= hoy)
        if len(items) < 3:
            continue
        med = median(m for _, m in items)
        similares = [(f, m) for f, m in items if abs(m - med) <= 0.15 * med]
        meses = {(f.year, f.month) for f, _ in similares}
        if len(meses) < 3 or len(similares) / len(meses) > 1.5:
            continue
        dia = int(median(f.day for f, _ in similares))
        desvio = max(abs(f.day - dia) for f, _ in similares)
        if desvio > 8:
            continue
        margen = desvio + 2  # días de tolerancia antes de considerar que no se cobró
        # Último cobro "de la suscripción" aunque haya cambiado de precio (día parecido, >= 50 % del monto).
        candidatos = [(f, m) for f, m in items if m >= 0.5 * med and abs(f.day - dia) <= 8]
        ult_f, ult_m = candidatos[-1]
        previos = [m for f, m in similares if f < ult_f]
        ref = median(previos) if previos else med
        esperado = _sumar_mes(ult_f, dia)
        if (hoy - esperado).days <= margen:
            estado = "activa"
        elif (hoy - _sumar_mes(esperado, dia)).days <= margen:
            estado = "atrasada"      # faltó 1 cobro: ¿falló el pago o la cancelaste?
        else:
            estado = "inactiva"      # faltaron 2 o más cobros
        salida.append({
            "clave": clave, "nombre": d["nombre"], "monto": round(ult_m, 2), "antes": round(ref, 2),
            "subio": ult_m > ref * 1.05, "dia": dia, "ultimo": ult_f, "proximo": esperado,
            "estado": estado, "cobrada_mes": (ult_f.year, ult_f.month) == (hoy.year, hoy.month),
        })
    return sorted(salida, key=lambda s: -s["monto"])

def texto_suscripciones(regs, hoy: date = None) -> str:
    hoy = hoy or sheets.ahora().date()
    subs = suscripciones(regs, hoy)
    if not subs:
        return "No detecte cobros que se repitan cada mes (se necesitan al menos 3 meses)."
    L = ["*Suscripciones detectadas*", "_cobros que se repiten cada mes_", ""]
    for s in subs:
        linea = f"*{_md(s['nombre'])}*: S/ {s['monto']:.2f} · dia ~{s['dia']}"
        if s["subio"]:
            linea += f" · subio (antes S/ {s['antes']:.2f})"
        L.append(linea)
        if s["estado"] == "activa":
            cuando = "ya se cobro este mes" if s["cobrada_mes"] else f"proximo cobro ~{s['proximo']:%d/%m}"
            L.append(f"   Ultimo {s['ultimo']:%d/%m} · {cuando}")
        elif s["estado"] == "atrasada":
            L.append(f"   No se cobro el {s['proximo']:%d/%m} (fallo el pago o la cancelaste?)")
        else:
            L.append(f"   Sin cobros desde el {s['ultimo']:%d/%m}: parece cancelada")
    activas = [s for s in subs if s["estado"] != "inactiva"]
    L.append(f"\nTotal mensual (activas y atrasadas): S/ {sum(s['monto'] for s in activas):.2f}")
    return "\n".join(L)

def alerta_suscripcion(descripcion, monto, regs, hoy: date = None):
    """Texto de aviso si este cobro es de una suscripción y subió de precio; si no, None."""
    hoy = hoy or sheets.ahora().date()
    clave, _ = comercio(descripcion)
    for s in suscripciones(regs, hoy):
        if s["clave"] == clave and s["subio"] and s["ultimo"] == hoy and abs(s["monto"] - monto) < 0.01:
            return (f"Tu suscripcion {s['nombre']} subio de precio: S/ {s['monto']:.2f} "
                    f"(antes ~S/ {s['antes']:.2f}).")
    return None

# ── Ritmo del mes y proyección ────────────────────────────────────────────────

def ritmo(regs, hoy: date = None) -> str:
    """Comparación con el mes pasado a la misma fecha y proyección al cierre (solo mes en curso)."""
    hoy = hoy or sheets.ahora().date()
    gastos = _gastos(regs)
    y, m, d = hoy.year, hoy.month, hoy.day
    py, pm = mes_anterior(y, m)
    d_prev = min(d, calendar.monthrange(py, pm)[1])
    actual = [(f, mo, de) for f, mo, de in gastos if (f.year, f.month) == (y, m) and f <= hoy]
    va = sum(mo for _, mo, _ in actual)
    prev_fecha = sum(mo for f, mo, _ in gastos if (f.year, f.month) == (py, pm) and f.day <= d_prev)
    prev_total = sum(mo for f, mo, _ in gastos if (f.year, f.month) == (py, pm))

    L = ["*Ritmo del mes*", f"Vas S/ {va:.2f} en gastos al dia {d}."]
    if prev_total:
        if prev_fecha:
            dif = (va - prev_fecha) / prev_fecha * 100
            comp = "casi igual" if abs(dif) < 1 else f"vas {abs(dif):.0f}% {'mas' if dif > 0 else 'menos'}"
            L.append(f"{sheets.MESES_ES[pm]} a esta fecha: S/ {prev_fecha:.2f} ({comp}). "
                     f"Cerro en S/ {prev_total:.2f}.")
        else:
            L.append(f"{sheets.MESES_ES[pm]} cerro en S/ {prev_total:.2f}.")

    proy, por_cobrar = proyeccion(regs, hoy)
    nota = " (aun es temprano, es aproximado)" if d < 7 else ""
    L.append(f"Proyeccion al cierre: ~S/ {proy:.2f}{nota}")
    if por_cobrar:
        L.append(f"   incluye S/ {por_cobrar:.2f} de suscripciones por cobrar")
    return "\n".join(L)

def proyeccion(regs, hoy: date = None):
    """(gasto proyectado al cierre del mes en curso, suscripciones aún por cobrar incluidas):
    lo variable al ritmo diario actual + lo recurrente ya cobrado + lo que falta cobrar."""
    hoy = hoy or sheets.ahora().date()
    y, m, d = hoy.year, hoy.month, hoy.day
    actual = [(f, mo, de) for f, mo, de in _gastos(regs) if (f.year, f.month) == (y, m) and f <= hoy]
    va = sum(mo for _, mo, _ in actual)
    dias_mes = calendar.monthrange(y, m)[1]
    subs = suscripciones(regs, hoy)
    claves = {s["clave"] for s in subs if s["estado"] != "inactiva"}
    recurrente = sum(mo for _, mo, de in actual if comercio(de)[0] in claves)
    por_cobrar = sum(s["monto"] for s in subs
                     if s["estado"] == "activa" and not s["cobrada_mes"]
                     and (s["proximo"].year, s["proximo"].month) == (y, m))
    variable = va - recurrente
    return round(variable / d * dias_mes + recurrente + por_cobrar, 2), round(por_cobrar, 2)

def totales_por_mes(regs, hoy: date = None, n=6):
    """[(año, mes, gastos, ingresos)] de los últimos n meses (incluye el actual)."""
    hoy = hoy or sheets.ahora().date()
    meses = []
    y, m = hoy.year, hoy.month
    for _ in range(n):
        meses.append((y, m))
        y, m = mes_anterior(y, m)
    meses.reverse()
    gas, ing = defaultdict(float), defaultdict(float)
    for r in regs:
        f = _fecha(r)
        if not f:
            continue
        tipo = str(r.get("Tipo", "")).strip().lower()
        if tipo == "gasto":
            gas[(f.year, f.month)] += sheets._monto(r)
        elif tipo == "ingreso":
            ing[(f.year, f.month)] += sheets._monto(r)
    return [(y, m, round(gas[(y, m)], 2), round(ing[(y, m)], 2)) for y, m in meses]

def comparar_mes(regs, y, m) -> str:
    """Para un mes ya cerrado: total de gastos vs. el mes anterior."""
    py, pm = mes_anterior(y, m)
    gastos = _gastos(regs)
    tot = sum(mo for f, mo, _ in gastos if (f.year, f.month) == (y, m))
    prev = sum(mo for f, mo, _ in gastos if (f.year, f.month) == (py, pm))
    if not prev:
        return ""
    dif = (tot - prev) / prev * 100
    comp = "casi igual" if abs(dif) < 1 else f"{abs(dif):.0f}% {'mas' if dif > 0 else 'menos'}"
    return f"Gastos vs. {nombre_mes(py, pm)}: S/ {tot:.2f} vs S/ {prev:.2f} ({comp})"
