import datetime as dt
import tempfile
import unittest
from pathlib import Path

import pymupdf
from openpyxl import load_workbook

from alidade.tools import invoices
from alidade.processes import ConversionError


class Invoices(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def pdf(self, name, texts, image=False) -> Path:
        with pymupdf.open() as d:
            p = d.new_page()
            for x, y, t, text in texts:
                p.insert_text((x, y), text, fontsize=t, fontname="arial", fontfile=r"C:\Windows\Fonts\arial.ttf")
            if image:
                path = self.dir / f"{name}.png"
                p.get_pixmap(dpi=200).save(path)
                return path
            d.save(self.dir / f"{name}.pdf")
        return self.dir / f"{name}.pdf"

    SPAIN = [(50, 60, 18, "Talleres Núñez, S.L."), (50, 80, 9, "CIF: B-12345678"), (50, 92, 9, "Calle Mayor 3, Madrid"),
              (400, 60, 12, "FACTURA Nº: 2026/0147"), (400, 78, 10, "Fecha: 05/03/2026"), (400, 92, 10, "Vencimiento: 05/04/2026"),
              (50, 140, 10, "Cliente: Comercial Pérez S.A."), (50, 152, 10, "NIF: A87654321"),
              (50, 220, 10, "Reparación"), (450, 220, 10, "1.000,00"),
              (350, 400, 10, "Base imponible"), (450, 400, 10, "1.000,00 €"), (350, 415, 10, "IVA 21%"), (450, 415, 10, "210,00 €"),
              (350, 435, 12, "TOTAL A PAGAR"), (450, 435, 12, "1.210,00 €")]

    def verify(self, f, **fields):
        self.assertEqual({k: getattr(f, k) for k in fields}, fields)

    def test_amounts(self):
        for text, value in {"1.234,56": 1234.56, "1,234.56": 1234.56, "12,5": 12.5, "1.234": 1234, "1 234,50": 1234.5, "-3,20": -3.2, "1.234.567": 1234567}.items():
            self.assertEqual(invoices.money(text), value)

    def test_spain(self):
        self.verify(invoices.read(self.pdf("a", self.SPAIN)), date_text=dt.date(2026, 3, 5), number="2026/0147", vendor="Talleres Núñez, S.L.",
                       fiscal="B-12345678", base=1000, tax=210, total=1210, currency="EUR", review=[])

    def test_dominican_and_american(self):
        f = invoices.read(self.pdf("b", [
            (50, 60, 16, "Ferretería El Clavo SRL"), (50, 80, 10, "RNC: 1-01-12345-6"), (50, 95, 10, "NCF: B0100000123"), (50, 110, 10, "15 de enero de 2026"),
            (300, 300, 10, "Subtotal"), (450, 300, 10, "RD$ 2,500.00"), (300, 315, 10, "ITBIS 18%"), (450, 315, 10, "450.00"),
            (300, 330, 10, "Total"), (450, 330, 10, "RD$ 2,950.00")]))
        self.verify(f, date_text=dt.date(2026, 1, 15), number="B0100000123", vendor="Ferretería El Clavo SRL", fiscal="1-01-12345-6",
                       base=2500, tax=450, total=2950, currency="DOP", review=[])
        f = invoices.read(self.pdf("c", [
            (50, 60, 20, "Acme Tools Inc."), (400, 60, 12, "Invoice #INV-2041"), (400, 78, 10, "Date: March 7, 2026"), (50, 120, 10, "Bill to: Someone LLC"),
            (300, 300, 10, "Subtotal"), (450, 300, 10, "$1,200.00"), (300, 315, 10, "Tax (8%)"), (450, 315, 10, "$96.00"),
            (300, 330, 10, "Amount due"), (450, 330, 10, "$1,296.00")]))
        self.verify(f, date_text=dt.date(2026, 3, 7), number="INV-2041", vendor="Acme Tools Inc.", base=1200, tax=96, total=1296, currency="USD", review=[])

    def test_header_above_amount_and_two_taxes(self):
        f = invoices.read(self.pdf("d", [
            (50, 60, 16, "Papelería Sol, S.A."), (400, 60, 10, "Factura: F-9"), (400, 75, 10, "Fecha 01-02-2026"),
            (100, 300, 10, "Base imponible"), (250, 300, 10, "Cuota IVA"), (400, 300, 10, "Total factura"),
            (100, 315, 10, "100,00"), (250, 315, 10, "21,00"), (400, 315, 10, "121,00")]))
        self.verify(f, base=100, tax=21, total=121, number="F-9", review=[])
        f = invoices.read(self.pdf("e", [
            (50, 60, 16, "Súper Uno, S.L."), (400, 75, 10, "Fecha 01-02-2026"), (300, 280, 10, "Base imponible"), (450, 280, 10, "150,00"),
            (300, 300, 10, "IVA 10%"), (450, 300, 10, "5,00"), (300, 315, 10, "IVA 21%"), (450, 315, 10, "21,00"),
            (300, 330, 10, "Total"), (450, 330, 10, "176,00")]))
        self.verify(f, base=150, tax=26, total=176, review=[])

    def test_doubtful_values_are_flagged(self):
        bad = [t if t[3] != "210,00 €" else (*t[:3], "999,00 €") for t in self.SPAIN]
        self.assertIn("Base + tax doesn't add up to the total", invoices.read(self.pdf("f", bad)).review)

    def test_receipt_by_ocr(self):
        f = invoices.read(self.pdf("g", self.SPAIN, image=True))
        self.verify(f, date_text=dt.date(2026, 3, 5), base=1000, tax=210, total=1210)
        self.assertIn("Read from an image", f.review)

    def test_excel(self):
        a, b = self.pdf("a", self.SPAIN), self.pdf("copy_of", self.SPAIN)
        nothing = self.pdf("letter", [(50, 60, 12, "Querida Ana, te escribo para contarte")])
        sheet = load_workbook(invoices.to_excel([a, b, nothing], self.dir / "x.xlsx")).active
        rows = list(sheet.iter_rows(min_row=2, max_row=4, values_only=True))
        self.assertEqual((rows[0][6], rows[0][9]), (1210, None))
        self.assertIn("Duplicate: same as a.pdf", rows[1][9])
        self.assertIn("Couldn't find the total", rows[2][9])
        self.assertIn("SUMIFS", sheet["G6"].value)
        with self.assertRaises(ConversionError):
            invoices.to_excel([nothing], self.dir / "y.xlsx")


if __name__ == "__main__":
    unittest.main()
