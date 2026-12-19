from io import BytesIO

from django.views.decorators.debug import sensitive_variables
from reportlab.graphics.barcode.code128 import Code128
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas


@sensitive_variables("badge")
def build_cashier_badge(badge):
    width, height = 85.6 * mm, 54 * mm
    buffer = BytesIO()
    pdf = Canvas(buffer, pagesize=(width, height), pageCompression=1)
    pdf.setTitle("Badge caisse")
    barcode = Code128(badge, barWidth=0.37 * mm, barHeight=18 * mm)
    barcode.drawOn(pdf, (width - barcode.width) / 2, (height - barcode.height) / 2)
    pdf.showPage()
    pdf.save()
    buffer.seek(0)
    return buffer
