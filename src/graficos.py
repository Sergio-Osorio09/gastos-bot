"""Generación de gráficos de movimientos (imagen PNG) para enviar por Telegram."""
import tempfile

import matplotlib
matplotlib.use("Agg")  # backend sin pantalla (servidor)
import matplotlib.pyplot as plt

import sheets

def generar_grafico_mes():
    """Genera un PNG con Ingresos/Gastos/Ahorro + gastos por día del mes actual.
    Devuelve la ruta del archivo temporal, o None si no hay movimientos este mes."""
    movs = sheets.obtener_movimientos_mes()
    if not movs:
        return None

    ingresos = sum(sheets._monto(r) for r in sheets._por_tipo(movs, "Ingreso"))
    gastos_l = sheets._por_tipo(movs, "Gasto")
    gastos = sum(sheets._monto(r) for r in gastos_l)
    ahorro = sum(sheets._monto(r) for r in sheets._por_tipo(movs, "Ahorro"))

    por_dia = {}
    for r in gastos_l:
        fecha = str(r.get("Fecha", "")).strip()
        dia = fecha[:2] if len(fecha) >= 2 else "?"
        por_dia[dia] = por_dia.get(dia, 0) + sheets._monto(r)

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 5))

    # ── Ingresos / Gastos / Ahorro ──
    etiquetas = ["Ingresos", "Gastos", "Ahorro"]
    valores = [ingresos, gastos, ahorro]
    colores = ["#2E9E5B", "#E74C3C", "#4C72B0"]
    barras = ax1.bar(etiquetas, valores, color=colores)
    ax1.set_title(f"Resumen · {sheets.mes_actual()}", fontsize=13, fontweight="bold")
    ax1.set_ylabel("S/")
    ax1.grid(axis="y", alpha=0.3)
    for b, v in zip(barras, valores):
        ax1.text(b.get_x() + b.get_width() / 2, v, f"S/ {v:.0f}", ha="center", va="bottom", fontsize=10)

    # ── Gastos por día ──
    dias = sorted(por_dia.keys(), key=lambda d: int(d) if d.isdigit() else 99)
    ax2.bar(dias, [por_dia[d] for d in dias], color="#E67E22")
    ax2.set_title("Gastos por día", fontsize=13, fontweight="bold")
    ax2.set_xlabel("Día del mes")
    ax2.set_ylabel("S/")
    ax2.grid(axis="y", alpha=0.3)

    saldo = ingresos - gastos
    fig.suptitle(f"Saldo del mes (ingresos - gastos): S/ {saldo:.2f}", fontsize=12)
    fig.tight_layout(rect=[0, 0, 1, 0.96])

    tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
    fig.savefig(tmp.name, dpi=120, bbox_inches="tight")
    plt.close(fig)
    tmp.close()
    return tmp.name

def generar_tendencia(totales, proyeccion=None):
    """Barras de gastos (e ingresos si hay) de los últimos meses. totales: [(año, mes, gastos, ingresos)].
    El mes en curso va en otro tono; 'proyeccion' (opcional) se marca encima. Devuelve la ruta del PNG."""
    etiquetas = [f"{sheets.MESES_ES[m][:3]} {str(y)[2:]}" for y, m, _, _ in totales]
    etiquetas[-1] += "\n(en curso)"
    gastos = [g for _, _, g, _ in totales]
    ingresos = [i for _, _, _, i in totales]
    hay_ing = any(ingresos)
    x = list(range(len(totales)))
    ancho = 0.4 if hay_ing else 0.6

    fig, ax = plt.subplots(figsize=(10, 5))
    colores = ["#E74C3C"] * (len(x) - 1) + ["#F1948A"]
    off = -ancho / 2 if hay_ing else 0
    barras = ax.bar([i + off for i in x], gastos, ancho, color=colores, label="Gastos")
    for b, v in zip(barras, gastos):
        ax.text(b.get_x() + b.get_width() / 2, v, f"S/ {v:.0f}", ha="center", va="bottom", fontsize=9)
    if hay_ing:
        ax.bar([i + ancho / 2 for i in x], ingresos, ancho, color="#2E9E5B", label="Ingresos")
    if proyeccion:
        ax.plot([x[-1] + off], [proyeccion], marker="_", markersize=40, color="#922B21", mew=2,
                label=f"Proyeccion: S/ {proyeccion:.0f}")
    validos = [g for g in gastos[:-1] if g]
    if validos:
        prom = sum(validos) / len(validos)
        ax.axhline(prom, color="#555", linestyle="--", linewidth=1, label=f"Promedio meses cerrados: S/ {prom:.0f}")
    ax.set_xticks(x)
    ax.set_xticklabels(etiquetas)
    ax.set_ylabel("S/")
    ax.set_title("Tendencia de los ultimos meses", fontsize=13, fontweight="bold")
    ax.grid(axis="y", alpha=0.3)
    ax.legend(fontsize=9)
    fig.tight_layout()

    tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
    fig.savefig(tmp.name, dpi=120, bbox_inches="tight")
    plt.close(fig)
    tmp.close()
    return tmp.name
