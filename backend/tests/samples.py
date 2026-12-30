"""Synthetic statements. Nothing here comes from a real account."""
import io

import openpyxl
import pikepdf
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas


def money(p):
    return f"{p:,.2f}"


def kotak_csv(rows, opening=100000.0):
    """rows: (date, narration, ref, signed rupees)"""
    out = ["Kotak Mahindra Bank,,,,,,,", "Account No,XXXX1111,,,,,,", ",,,,,,,",
           "Sl. No.,Transaction Date,Value Date,Description,Chq / Ref No.,Amount,Dr / Cr,Balance,Dr / Cr"]
    bal = opening
    for i, (d, n, r, a) in enumerate(rows, 1):
        bal += a
        out.append(f'{i},{d},{d},"{n}",{r},"{money(abs(a))}",{"CR" if a > 0 else "DR"},"{money(bal)}",CR')
    return ("\n".join(out) + f'\n,,,Closing balance,,,,"{money(bal)}",CR\n').encode()


def card_csv(rows, prev, due_date="20/11/2026", stmt_date="31/10/2026", total=None):
    total = prev - sum(a for *_, a in rows) if total is None else total
    out = [f"Statement Date: {stmt_date}", f"Payment Due Date: {due_date}", f"Previous Balance: Rs. {prev:.2f}",
           f"Total Amount Due: Rs. {total:.2f}", "Minimum Amount Due: Rs. 2500.00", "Date,Description,Amount,Type"]
    out += [f'{d},"{n}","{abs(a):.2f}",{"Cr" if a > 0 else "Dr"}' for d, n, a in rows]
    return "\n".join(out).encode()


def xlsx(rows):
    wb = openpyxl.Workbook()
    for r in rows:
        wb.active.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def pdf(draw, password=None):
    b = io.BytesIO()
    c = canvas.Canvas(b, pagesize=A4)
    draw(c)
    c.save()
    if not password:
        return b.getvalue()
    out = io.BytesIO()
    with pikepdf.open(io.BytesIO(b.getvalue())) as p:
        p.save(out, encryption=pikepdf.Encryption(owner="own", user=password))
    return out.getvalue()


def bank_pdf(rows, opening, closing=None, per_page=12, password=None):
    """Kotak-like: no ruled lines, right-aligned amounts, narrations wrapped over two lines."""
    def draw(c):
        bal, y = opening, 0
        c.setFont("Helvetica", 8)
        c.drawString(40, 800, "Kotak Mahindra Bank   Statement of account")
        c.drawString(40, 788, "Period : 01/10/2026 to 31/10/2026")
        c.drawString(40, 776, f"Opening Balance : {money(opening)}")

        def header():
            c.setFont("Helvetica", 8)
            for x, t in ((40, "Date"), (100, "Narration"), (300, "Chq/Ref No")):
                c.drawString(x, 750, t)
            for x, t in ((430, "Withdrawal (Dr)"), (500, "Deposit (Cr)"), (570, "Balance")):
                c.drawRightString(x, 750, t)
        header()
        y = 735
        for i, (d, n, r, a) in enumerate(rows):
            if i and i % per_page == 0:
                c.showPage()
                header()
                y = 735
            bal += a
            c.drawString(40, y, d)
            c.drawString(100, y, n[:34])
            c.drawString(300, y, r)
            c.drawRightString(430 if a < 0 else 500, y, money(abs(a)))
            c.drawRightString(570, y, money(bal))
            y -= 11
            if n[34:]:
                c.drawString(100, y, n[34:])
                y -= 11
            y -= 4
        c.drawString(40, y - 20, f"Closing Balance : {money(bal if closing is None else closing)}")
    return pdf(draw, password)


def card_pdf(rows, prev, total=None, password=None):
    """HDFC-card-like: date, description, amount with a trailing Cr; no usable column header."""
    def draw(c):
        c.setFont("Helvetica", 9)
        for i, t in enumerate(["HDFC Bank Credit Card Statement", "Statement Date: 31/10/2026", "Payment Due Date: 20/11/2026",
                               f"Previous Balance {money(prev)}", f"Total Amount Due {money(total if total is not None else prev - sum(r[2] for r in rows))}",
                               "Minimum Amount Due 2,500.00", "Domestic Transactions"]):
            c.drawString(40, 800 - 13 * i, t)
        y = 690
        for d, n, a in rows:
            c.drawString(40, y, d)
            c.drawString(120, y, n)
            c.drawRightString(540, y, money(abs(a)) + (" Cr" if a > 0 else ""))
            y -= 14
    return pdf(draw, password)
