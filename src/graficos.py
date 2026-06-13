"""Generación de gráficos de gastos (imagen PNG) para enviar por Telegram."""
import tempfile

import matplotlib
matplotlib.use("Agg")  # backend sin pantalla (servidor)
import matplotlib.pyplot as plt

import sheets

# Colores por categoría (consistentes con las categorías de gasto del bot)
COLORES = {
    "Alimentación": "#E74C3C",
    "Transporte": "#3498DB",
    "Servicios": "#F1C40F",
    "Salud": "#1ABC9C",
    "Educación": "#2ECC71",
    "Entretenimiento": "#9B59B6",
    "Ropa": "#E67E22",
    "Otros": "#95A5A6",
}

def generar_grafico_mes():
    """Genera un PNG con torta por categoría + barras por día del mes actual.
    Devuelve la ruta del archivo temporal, o None si no hay gastos este mes."""
    gastos = sheets.obtener_gastos_mes()
    if not gastos:
        return None

    por_categoria = {}
    por_dia = {}
    for r in gastos:
        try:
            monto = float(r.get("Monto", 0) or 0)
        except (ValueError, TypeError):
            continue
        cat = str(r.get("Categoría", "Otros")).strip() or "Otros"
        por_categoria[cat] = por_categoria.get(cat, 0) + monto
        fecha = str(r.get("Fecha", "")).strip()
        dia = fecha[:2] if len(fecha) >= 2 else "?"
        por_dia[dia] = por_dia.get(dia, 0) + monto

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 5))
    total = sum(por_categoria.values()) or 1

    # ── Torta por categoría ──
    cats = list(por_categoria.keys())
    valores = [por_categoria[c] for c in cats]
    colores = [COLORES.get(c, "#7F8C8D") for c in cats]
    ax1.pie(
        valores, labels=cats, colors=colores, startangle=90,
        autopct=lambda p: f"S/ {p * total / 100:.0f}",
        textprops={"fontsize": 10},
    )
    ax1.set_title(f"Gastos por categoría · {sheets.mes_actual()}", fontsize=13, fontweight="bold")

    # ── Barras por día ──
    dias = sorted(por_dia.keys(), key=lambda d: int(d) if d.isdigit() else 99)
    ax2.bar(dias, [por_dia[d] for d in dias], color="#4C72B0")
    ax2.set_title("Gastos por día", fontsize=13, fontweight="bold")
    ax2.set_xlabel("Día del mes")
    ax2.set_ylabel("S/")
    ax2.grid(axis="y", alpha=0.3)

    fig.suptitle(f"Total del mes: S/ {sum(por_categoria.values()):.2f}", fontsize=12)
    fig.tight_layout(rect=[0, 0, 1, 0.96])

    tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
    fig.savefig(tmp.name, dpi=120, bbox_inches="tight")
    plt.close(fig)
    tmp.close()
    return tmp.name
