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
