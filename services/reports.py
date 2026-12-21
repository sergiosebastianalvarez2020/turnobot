"""Generación de reportes automáticos (PDF y Excel/CSV) para el módulo
"Mi agenda y avisos".

Implementa generación de reportes profesionales usando únicamente la
biblioteca estándar de Python, de modo que no haya dependencias externas
adicionales. Los reportes incluyen:

- Nombre del comercio
- Fecha del reporte
- Detalle de citas (cliente, servicio, profesional, estado, horario)
- Resúmenes por estado

Si estuviera disponible `reportlab` o `openpyxl` en el entorno, se usarían;
de lo contrario se usan implementaciones nativas (PDF mínimo + CSV para Excel).
"""

from __future__ import annotations

import csv
import io
from datetime import date, datetime
from typing import Any

from services.agenda import get_today_appointments


def _esc_html(value: Any) -> str:
    if value is None:
        return ""
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def generate_appointment_report_pdf(
    business_id: int, *, report_date: str | None = None, business_name: str = "Mi negocio"
) -> bytes:
    """Genera un reporte PDF de citas para una fecha dada.

    Devuelve los bytes del PDF. Usa una implementación nativa mínima
    (PDF 1.4) para no depender de librerías externas.
    """
    target_date = report_date or date.today().isoformat()
    appointments = get_today_appointments(business_id)

    # Agrupar por estado
    confirmed = [a for a in appointments if a["status"] == "confirmed"]
    pending = [a for a in appointments if a["status"] == "pending"]
    cancelled = [a for a in appointments if a["status"] == "cancelled"]

    pdf = _PDFWriter()
    pdf.set_title(f"Reporte de Agenda - {business_name}")
    pdf.add_page()

    # Encabezado
    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 12, f"Reporte de Agenda - {_esc_html(business_name)}", ln=True, align="C")
    pdf.set_font("Helvetica", "", 11)
    pdf.cell(0, 8, f"Fecha: {target_date}", ln=True, align="C")
    pdf.cell(0, 8, f"Generado: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", ln=True, align="C")
    pdf.ln(6)

    # Resumen
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, "Resumen", ln=True)
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, f"Total de citas: {len(appointments)}", ln=True)
    pdf.cell(0, 6, f"Confirmadas: {len(confirmed)}", ln=True)
    pdf.cell(0, 6, f"Pendientes: {len(pending)}", ln=True)
    pdf.cell(0, 6, f"Canceladas: {len(cancelled)}", ln=True)
    pdf.ln(4)

    # Tabla de citas
    if appointments:
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(0, 8, "Detalle de Citas", ln=True)
        pdf.set_font("Helvetica", "", 9)

        # Encabezado de tabla
        col_widths = [16, 45, 35, 22, 22, 22]
        headers = ["ID", "Cliente", "Servicio", "Profesional", "Horario", "Estado"]
        for w, h in zip(col_widths, headers):
            pdf.cell(w, 7, h, border=1, align="C")
        pdf.ln()

        for a in appointments:
            pdf.cell(col_widths[0], 6, str(a["id"]), border=1)
            pdf.cell(col_widths[1], 6, _esc_html(a["customer_name"] or ""), border=1)
            pdf.cell(col_widths[2], 6, _esc_html(a["service"] or ""), border=1)
            pdf.cell(col_widths[3], 6, _esc_html(a["professional"] or ""), border=1)
            pdf.cell(col_widths[4], 6, a["appointment_time"], border=1)
            pdf.cell(col_widths[5], 6, a["status"], border=1)
            pdf.ln()
    else:
        pdf.set_font("Helvetica", "", 10)
        pdf.cell(0, 8, "No hay citas registradas para esta fecha.", ln=True)

    return pdf.output()


def generate_appointment_report_excel(
    business_id: int, *, report_date: str | None = None, business_name: str = "Mi negocio"
) -> bytes:
    """Genera un reporte Excel (CSV compatible) de citas para una fecha dada.

    Devuelve los bytes del archivo CSV (abierto nativamente por Excel).
    Incluye hoja de resumen y hoja de detalle.
    """
    target_date = report_date or date.today().isoformat()
    appointments = get_today_appointments(business_id)

    output = io.StringIO()
    writer = csv.writer(output, delimiter=",", quoting=csv.QUOTE_MINIMAL, lineterminator="\n")

    # Hoja 1: Resumen
    confirmed = [a for a in appointments if a["status"] == "confirmed"]
    pending = [a for a in appointments if a["status"] == "pending"]
    cancelled = [a for a in appointments if a["status"] == "cancelled"]

    writer.writerow(["Reporte de Agenda", business_name])
    writer.writerow(["Fecha", target_date])
    writer.writerow(["Generado", datetime.now().strftime("%Y-%m-%d %H:%M:%S")])
    writer.writerow([])
    writer.writerow(["RESUMEN", ""])
    writer.writerow(["Total de citas", len(appointments)])
    writer.writerow(["Confirmadas", len(confirmed)])
    writer.writerow(["Pendientes", len(pending)])
    writer.writerow(["Canceladas", len(cancelled)])
    writer.writerow([])

    # Hoja 2: Detalle
    writer.writerow(["DETALLE DE CITAS", ""])
    writer.writerow(
        [
            "ID",
            "Cliente",
            "Servicio",
            "Profesional",
            "Fecha",
            "Horario",
            "Fin",
            "Estado",
            "Email",
            "Teléfono",
        ]
    )
    for a in appointments:
        writer.writerow(
            [
                a["id"],
                a["customer_name"] or "",
                a["service"] or "",
                a["professional"] or "",
                a["appointment_date"],
                a["appointment_time"],
                a["appointment_end"] or "",
                a["status"],
                a["customer_email"] or "",
                a["customer_phone"] or "",
            ]
        )

    return output.getvalue().encode("utf-8")


def generate_report_filename(
    business_id: int, report_type: str, report_date: str | None = None
) -> str:
    """Genera un nombre de archivo seguro para el reporte."""
    target_date = report_date or date.today().isoformat()
    safe_date = target_date.replace("-", "")
    ext = "pdf" if report_type == "pdf" else "csv"
    return f"turnobot_reporte_{business_id}_{safe_date}.{ext}"


# ============================================================
# Minimal PDF writer (standard library only)
# ============================================================


class _PDFWriter:
    """Escritor de PDF mínimo (PDF 1.4) sin dependencias externas.

    Soporta: texto, fuentes base (Helvetica), celdas con borde, saltos de página.
    Suficiente para reportes tabulares simples.
    """

    def __init__(self) -> None:
        self._pages: list[list[str]] = []
        self._page_num = 1
        self._font = "Helvetica"
        self._font_style = ""
        self._font_size = 12
        self._y: float = 720.0  # Punto de inicio (alto de página A4 en puntos)
        self._x: float = 54.0  # Margen izquierdo
        self._content: list[str] = []
        self._resources: set = set()

    def set_title(self, title: str) -> None:
        self._title = title

    def set_font(self, font: str, style: str, size: int) -> None:
        self._font = font
        self._font_style = style
        self._font_size = size

    def add_page(self) -> None:
        # Vuelca el contenido acumulado en la página actual antes de abrir otra.
        if self._content:
            self._pages.append(self._content)
            self._content = []
        self._y = 720
        self._x = 54

    def cell(
        self,
        w: float,
        h: float,
        text: str = "",
        border: int = 0,
        align: str = "L",
        ln: bool = False,
    ) -> None:
        text = _esc_pdf_text(text)
        if align == "C":
            tx = self._x + (w - self._font_size * len(text) * 0.5) / 2
        elif align == "R":
            tx = self._x + w - self._font_size * len(text)
        else:
            tx = self._x
        font = "/F2" if self._font_style else "/F1"
        self._content.append(
            f"BT {font} {self._font_size} Tf {self._font_size} TL {tx} {self._y} Td ({text}) Tj ET"
        )
        if border:
            self._content.append(f"{self._x} {self._y} {w} {h} re S")
        self._x += w
        if ln:
            self._x = 54
            self._y -= h

    def ln(self, h: float = 0) -> None:
        self._x = 54
        self._y -= h or self._font_size

    def output(self) -> bytes:
        """Devuelve los bytes del PDF."""
        header = b"%PDF-1.4\n"
        objects: list[bytes] = []
        xref_offsets: list[int] = []

        # Todas las páginas: las ya volcadas más el contenido actual.
        page_contents = self._pages + [self._content]

        # Object 1: Catalog
        obj1 = b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        objects.append(obj1)
        xref_offsets.append(len(header))

        # Object 2: Pages
        page_count = len(page_contents)
        kids = " ".join(f"{i + 3} 0 R" for i in range(page_count))
        obj2 = f"2 0 obj\n<< /Type /Pages /Kids [{kids}] /Count {page_count} >>\nendobj\n".encode()
        objects.append(obj2)
        xref_offsets.append(len(header) + sum(len(o) for o in objects[:1]))

        # Build page objects and content streams
        for page_idx in range(page_count):
            # Content stream
            content = "\n".join(page_contents[page_idx])
            content_stream = f"stream\n{content}\nendstream\n".encode()
            content_len = len(content_stream)
            # Page object references content stream
            cs_obj_num = 3 + page_count + page_idx
            page_obj = (
                f"{3 + page_idx} 0 obj\n"
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
                f"/Contents {cs_obj_num} 0 R "
                f"/Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> >>\n"
                f"endobj\n"
            ).encode()
            objects.append(page_obj)
            xref_offsets.append(len(header) + sum(len(o) for o in objects[:-1]))
            # Content stream object
            cs_obj = (
                f"{cs_obj_num} 0 obj\n"
                f"<< /Length {content_len} >>\n"
                f"{content_stream.decode('latin-1', errors='replace')}"
                f"endobj\n"
            ).encode()
            objects.append(cs_obj)
            xref_offsets.append(len(header) + sum(len(o) for o in objects[:-1]))

        # Object 4: regular font, Object 5: bold font
        font_obj = b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n"
        objects.append(font_obj)
        xref_offsets.append(len(header) + sum(len(o) for o in objects[:-1]))
        font_obj_bold = (
            b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>\nendobj\n"
        )
        objects.append(font_obj_bold)
        xref_offsets.append(len(header) + sum(len(o) for o in objects[:-1]))

        # Assemble
        xref_start = len(header) + sum(len(o) for o in objects)
        xref_entries = "\n".join(f"{i} {off} n" for i, off in enumerate(xref_offsets))
        xref = (
            f"xref\n0 {len(objects)}\n0000000000 65535 f \n"
            f"{xref_entries}\n"
            f"trailer\n<< /Size {len(objects)} /Root 1 0 R >>\n"
            f"startxref\n{xref_start}\n%%EOF\n"
        ).encode()

        return header + b"".join(objects) + xref


def _esc_pdf_text(text: str) -> str:
    """Escapa texto para incluir en una cadena PDF."""
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
