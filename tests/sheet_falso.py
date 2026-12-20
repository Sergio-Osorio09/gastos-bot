"""Hoja 'Movimientos' en memoria que se comporta como Google Sheets, para las pruebas.

- Guarda lo que se escribe como lo mostraría Google: 15.0 -> "15", y la Fecha (número de
  serie en una columna con formato dd/mm/aaaa) como "20/12/2026".
- update() solo cambia las celdas de su rango (A2:J2 no toca Origen / Op banco / Ref).
- crudas: lo que el bot mandó a escribir, sin formatear (para revisar los tipos).
"""
import re
import sheets

class SheetFalso:
    def __init__(self):
        self.rows = [sheets.ENCABEZADOS[:]]
        self.crudas = []

    @staticmethod
    def _fmt(x):
        return str(int(x)) if isinstance(x, float) and x.is_integer() else str(x)

    def _pantalla(self, fila):
        fila = [self._fmt(x) for x in fila]
        if fila:
            fila[0] = sheets.fecha_txt(fila[0])
        return fila

    def append_row(self, fila, value_input_option=None):
        self.crudas.append(list(fila)); self.rows.append(self._pantalla(fila)); n = len(self.rows)
        return {"updates": {"updatedRange": f"Movimientos!A{n}:M{n}"}}

    def append_rows(self, filas, value_input_option=None):
        n0 = len(self.rows) + 1
        for f in filas:
            self.crudas.append(list(f)); self.rows.append(self._pantalla(f))
        return {"updates": {"updatedRange": f"Movimientos!A{n0}:M{len(self.rows)}"}}

    def get_all_values(self):
        ancho = max(len(r) for r in self.rows)
        return [r[:] + [""] * (ancho - len(r)) for r in self.rows]

    def get_all_records(self):
        enc = self.rows[0]
        return [{k: (float(v) if k == "Monto" else v) for k, v in zip(enc, r)} for r in self.get_all_values()[1:]]

    def delete_rows(self, i):
        del self.rows[i - 1]

    def update(self, range_name, values, value_input_option=None):
        m = re.match(r"([A-Z])(\d+)", range_name)
        col, i = ord(m[1]) - ord("A"), int(m[2])
        fila = self.rows[i - 1]
        fila += [""] * (col + len(values[0]) - len(fila))
        for j, v in enumerate(values[0]):
            fila[col + j] = self._fmt(v)
        if col == 0:
            fila[0] = sheets.fecha_txt(fila[0])
