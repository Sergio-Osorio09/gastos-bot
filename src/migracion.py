"""Migración única de la hoja 'Movimientos' (diciembre 2026):

1. Fecha: de texto "20/12/2026" a fecha real (número de serie con formato dd/mm/aaaa), para
   que ordenar, filtrar y las tablas dinámicas funcionen en el Sheet.
2. Observaciones: los datos internos pasan a columnas propias al final:
   Origen (Correo / Manual / Atajo / Cuadre / Ingreso fijo), Op banco y Ref (transferencias).
   Observaciones queda solo con notas (p. ej. "Tarj. ****1234").

Solo toca las columnas A (Fecha), H (Observaciones) y K:M (nuevas). Antes de escribir, copia la
pestaña completa como respaldo; después relee todo y, si algo no cuadra, deshace los cambios.

Uso, con el bot y el lector de correos DETENIDOS (nada debe escribir mientras tanto):
    python src/migracion.py            # simulacro: muestra qué cambiaría, no escribe nada
    python src/migracion.py --aplicar  # respalda, migra y verifica
"""
import os
import sys
from collections import Counter

if __name__ == "__main__":  # .env antes de importar sheets (lee SPREADSHEET_ID al importarse)
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.getcwd(), ".env"))

import sheets

ANTIGUOS = sheets.ENCABEZADOS[:10]
NUEVAS = sheets.ENCABEZADOS[10:]

class YaMigrado(Exception):
    pass

def _completa(fila, n=13):
    return [str(x) for x in fila] + [""] * (n - len(fila))

def planear(valores):
    """valores: get_all_values() de la hoja sin migrar. Devuelve el plan:
    {"fechas": [[serie]], "obs": [[notas]], "extra": [[origen, op, ref]], "problemas": [...]}"""
    if not valores:
        raise ValueError("La hoja está vacía (sin encabezados).")
    enc = _completa(valores[0], max(13, len(valores[0])))
    if enc[:13] == sheets.ENCABEZADOS:
        raise YaMigrado()
    if enc[:10] != ANTIGUOS or any(x.strip() for x in enc[10:]):
        raise ValueError(f"Encabezados inesperados: {valores[0]}")
    plan = {"fechas": [], "obs": [], "extra": [], "problemas": []}
    for n, fila in enumerate(valores[1:], start=2):
        fila = _completa(fila, max(13, len(fila)))
        if any(x.strip() for x in fila[10:]):
            plan["problemas"].append(f"fila {n}: hay datos después de la columna J")
        if not any(x.strip() for x in fila[:10]):  # fila en blanco: se deja igual
            plan["fechas"].append([fila[0]]); plan["obs"].append([fila[7]]); plan["extra"].append(["", "", ""])
            continue
        serie = sheets.fecha_celda(sheets.fecha_txt(fila[0]))
        if not isinstance(serie, int):
            plan["problemas"].append(f"fila {n}: fecha '{fila[0]}' no reconocida")
        fuente, op, notas, ref = sheets.separar_obs(fila[7])
        if sheets.obs_legada(fuente, op, notas, ref) != fila[7]:
            plan["problemas"].append(f"fila {n}: Observaciones '{fila[7]}' no se puede separar sin perder datos")
        plan["fechas"].append([serie])
        plan["obs"].append([notas])
        plan["extra"].append([fuente, op, ref])
    return plan

def resumen(valores, plan) -> str:
    extra = plan["extra"]
    origenes = Counter(e[0] for e in extra if e[0])
    notas = [o[0] for o in plan["obs"] if o[0]]
    fechas = [f[0] for f in plan["fechas"] if isinstance(f[0], int)]
    L = [f"Filas: {len(valores) - 1}",
         "Origen: " + ", ".join(f"{k} {v}" for k, v in origenes.most_common()),
         f"Con Op banco: {sum(1 for e in extra if e[1])} (con cero a la izquierda: {sum(1 for e in extra if e[1].startswith('0'))})",
         f"Con Ref (filas de transferencia): {sum(1 for e in extra if e[2])}",
         f"Observaciones que quedan con notas: {len(notas)} {sorted(set(notas))[:5]}"]
    if fechas:
        L.append(f"Fechas: {sheets.fecha_txt(min(fechas))} a {sheets.fecha_txt(max(fechas))}")
    for i, fila in enumerate(valores[1:4], start=2):
        L.append(f"  ej. fila {i}: '{fila[0]}' -> {plan['fechas'][i - 2][0]} · '{fila[7]}' -> "
                 f"Obs '{plan['obs'][i - 2][0]}' | {plan['extra'][i - 2]}")
    return "\n".join(L)

def aplicar(ws, valores, plan):
    n = len(valores)
    if n >= 2:
        ws.batch_update([
            {"range": f"A2:A{n}", "values": plan["fechas"]},
            {"range": f"H2:H{n}", "values": plan["obs"]},
            {"range": f"K1:M{n}", "values": [NUEVAS] + plan["extra"]},
        ], raw=True)
    else:
        ws.batch_update([{"range": "K1:M1", "values": [NUEVAS]}], raw=True)
    ws.format(f"A2:A{max(ws.row_count, n)}", {"numberFormat": sheets.FORMATO_FECHA})

def verificar(ws, antes) -> list:
    """Relee la hoja y compara fila por fila con lo que había. Devuelve la lista de diferencias."""
    despues = ws.get_all_values()
    err = []
    if len(despues) != len(antes):
        return [f"Cantidad de filas: antes {len(antes)}, ahora {len(despues)}"]
    if _completa(despues[0])[:13] != sheets.ENCABEZADOS:
        err.append(f"Encabezados: {despues[0]}")
    crudas = ws.get(f"A2:A{len(antes)}", value_render_option="UNFORMATTED_VALUE") if len(antes) > 1 else []
    for n, (a, d) in enumerate(zip(antes[1:], despues[1:]), start=2):
        a, d = _completa(a), _completa(d)
        if not any(x.strip() for x in a[:10]):
            continue
        if d[0] != sheets.fecha_txt(a[0]):
            err.append(f"fila {n}: Fecha se ve '{d[0]}' (antes '{a[0]}')")
        c = crudas[n - 2][0] if n - 2 < len(crudas) and crudas[n - 2] else None
        if not isinstance(c, (int, float)):
            err.append(f"fila {n}: Fecha no quedó como fecha real ({c!r})")
        for i in (1, 2, 3, 4, 5, 6, 8, 9):
            if d[i] != a[i]:
                err.append(f"fila {n}: {sheets.ENCABEZADOS[i]} cambió: '{a[i]}' -> '{d[i]}'")
        if sheets.obs_legada(d[10], d[11], d[7], d[12]) != a[7]:
            err.append(f"fila {n}: Observaciones '{a[7]}' -> '{d[7]}' | {d[10:13]}")
    return err

def deshacer(ws, antes):
    """Vuelve a poner A y H como estaban y vacía K:M."""
    n = len(antes)
    datos = [{"range": f"K1:M{n}", "values": [["", "", ""]] * n}]
    if n >= 2:
        datos += [{"range": f"A2:A{n}", "values": [[_completa(f)[0]] for f in antes[1:]]},
                  {"range": f"H2:H{n}", "values": [[_completa(f)[7]] for f in antes[1:]]}]
    ws.batch_update(datos, raw=True)
    ws.format(f"A2:A{max(ws.row_count, n)}", {"numberFormat": {"type": "TEXT"}})

def respaldar(ws, fecha_txt) -> str:
    """Copia la pestaña completa al final del libro. Devuelve el nombre de la copia."""
    libro = ws.spreadsheet
    nombres = {w.title for w in libro.worksheets()}
    nombre = f"Respaldo {ws.title} {fecha_txt}"
    k = 2
    while nombre in nombres:
        nombre = f"Respaldo {ws.title} {fecha_txt} ({k})"
        k += 1
    libro.duplicate_sheet(ws.id, insert_sheet_index=len(nombres), new_sheet_name=nombre)
    return nombre

def main(argv) -> int:
    ws = sheets.get_sheet()
    valores = ws.get_all_values()
    try:
        plan = planear(valores)
    except YaMigrado:
        print("La hoja ya está migrada; no hay nada que hacer.")
        return 0
    print(resumen(valores, plan))
    if plan["problemas"]:
        print("\nNO se migra; problemas:\n- " + "\n- ".join(plan["problemas"]))
        return 1
    if "--aplicar" not in argv:
        print("\nSimulacro: no se escribió nada. Para migrar: --aplicar")
        return 0
    if len(ws.get_all_values()) != len(valores):
        print("La hoja cambió mientras se planeaba (¿el bot o el lector siguen corriendo?). No se migra.")
        return 1
    copia = respaldar(ws, sheets.ahora().strftime("%d-%m-%Y %H%M"))
    print(f"\nRespaldo: pestaña '{copia}'")
    aplicar(ws, valores, plan)
    err = verificar(ws, valores)
    if err:
        print("La verificación falló; deshago los cambios:\n- " + "\n- ".join(err[:20]))
        deshacer(ws, valores)
        return 1
    print(f"Migración aplicada y verificada ({len(valores) - 1} filas).")
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
