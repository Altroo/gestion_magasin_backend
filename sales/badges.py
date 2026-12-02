from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from django.views.decorators.debug import sensitive_variables
from reportlab.graphics.barcode.code128 import Code128
from reportlab.lib.colors import HexColor, black, white
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph


FONT_NAME = "BadgePoppins"
FONT_PATH = Path(__file__).resolve().parents[1] / "static" / "fonts" / "Poppins-Bold.ttf"
INK = HexColor("#19161B")
GOLD = HexColor("#DBB763")
EDGE = HexColor("#E4D2AB")


@sensitive_variables("badge")
def build_cashier_badge(full_name, badge):
    width, height = 85.6 * mm, 54 * mm
    buffer = BytesIO()
    pdf = Canvas(buffer, pagesize=(width, height), pageCompression=1)
    pdf.setTitle("Badge caisse")
    if FONT_NAME not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(FONT_NAME, str(FONT_PATH)))

    inset = 1.25 * mm
    panel_width, panel_height = width - 2 * inset, height - 2 * inset
    split = 26.8 * mm
    pdf.saveState()
    frame = pdf.beginPath()
    frame.roundRect(inset, inset, panel_width, panel_height, 3.2 * mm)
    pdf.clipPath(frame, stroke=0)
    pdf.setFillColor(INK)
    pdf.rect(inset, split, panel_width, height - split, fill=1, stroke=0)
    pdf.setFillColor(GOLD)
    pdf.rect(inset, split, panel_width, 0.55 * mm, fill=1, stroke=0)
    pdf.restoreState()
    pdf.setStrokeColor(EDGE)
    pdf.setLineWidth(0.35)
    pdf.roundRect(inset, inset, panel_width, panel_height, 3.2 * mm, fill=0, stroke=1)

    pdf.saveState()
    title = pdf.beginText(7 * mm, 46.8 * mm)
    title.setFont(FONT_NAME, 7)
    title.setFillColor(GOLD)
    title.setCharSpace(1.4)
    title.textOut("E.B.H  /  CAISSE")
    pdf.drawText(title)
    pdf.restoreState()
    pdf.setStrokeColor(GOLD)
    pdf.setLineWidth(1.1)
    for offset in (0, 3, 6):
        x = (73 + offset) * mm
        pdf.line(x - 2.1 * mm, 46.2 * mm, x, 49.2 * mm)

    name_width = width - 14 * mm
    for size in (17, 15, 13, 11, 9, 8):
        name = Paragraph(escape(full_name), ParagraphStyle(
            "CashierName", fontName=FONT_NAME, fontSize=size, leading=size * 1.15,
            alignment=TA_CENTER, textColor=white,
        ))
        _, name_height = name.wrap(name_width, 15 * mm)
        if name_height <= 15 * mm:
            break
    name.drawOn(pdf, 7 * mm, 36.8 * mm - name_height / 2)

    pdf.setFillColor(black)
    barcode = Code128(badge, barWidth=0.37 * mm, barHeight=15 * mm, humanReadable=False)
    barcode.drawOn(pdf, (width - barcode.width) / 2, 6.1 * mm)
    pdf.showPage()
    pdf.save()
    buffer.seek(0)
    return buffer
