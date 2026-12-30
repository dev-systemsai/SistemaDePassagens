from io import BytesIO
import os
import shutil
import subprocess
from xml.sax.saxutils import escape

from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph


def receipt_pdf(company, trip, ticket, price, day, hour, payment, decree):
    def safe(value):
        return escape(str(value or "—"))

    width = 80 * mm
    margin = 3 * mm
    content = width - 2 * margin
    text = ParagraphStyle("Bilhete", fontName="Helvetica", fontSize=9, leading=12)
    center = ParagraphStyle("Empresa", parent=text, alignment=TA_CENTER)
    right = ParagraphStyle("Direita", parent=text, alignment=TA_RIGHT)
    entries = []

    def upper(value):
        return safe(str(value).upper() if value else value)

    def line(markup, style=text, aside=None):
        paragraph = Paragraph(markup, style)
        size = paragraph.wrap(content, 1000)[1] + 1
        if aside:
            side = Paragraph(aside, right)
            side.wrap(content, 1000)
            paragraph = (paragraph, side)
        entries.append((paragraph, size))

    def rule():
        entries.append((None, 5))

    line(f"<b>{safe(company['B01_Nome_Fantasia'])}</b>", center)
    line(safe(company["B01_Razao_Social"]), center)
    rule()
    cep = f"{company['B01_CEP']:08d}"
    address = company['B01_Endereco']
    if company['B01_Numero_End']:
        address += f", {company['B01_Numero_End']}"
    line(f"{safe(address)} | {cep[:2]}.{cep[2:5]}-{cep[5:]}", center)
    if company["B01_CGC"]:
        n = f"{company['B01_CGC']:014d}"
        line(f"CNPJ: {n[:2]}.{n[2:5]}.{n[5:8]}/{n[8:12]}-{n[12:]}", center)
    line(f"Fone: {safe(company['B01_Telefone'])} | {safe(company['B01_Cidade'])}-{safe(company['B01_UF'])}", center)
    rule()
    line(f"Embarque | Data: <b>{day(trip['HPA_Data'])}</b> &nbsp; Hora: <b>{hour(trip['HPA_HoraSaida'])}</b>")
    line(f"Passagem: <b>{ticket['DPA_NoPassagem']}</b> &nbsp; Atend: <b>{upper(ticket['DPA_UsuarioInc'])}</b>")
    line(f"Carro: <b>{safe(trip['autorizacao'])}</b>")
    line(f"Proprietário: <b>{upper(trip['PRO_Nome'])}</b>")
    line(f"Origem: <b>{safe(company['B01_Cidade'])}</b> &nbsp; Destino: <b>{upper(ticket['ROT_Descricao'])}</b>")
    line(f"Valor: <b>{price(ticket['DPA_ValorPassagem'])}</b>", aside=safe(payment))
    line(f"Emissão: <b>{day(ticket['DPA_DataInc'])} - {hour(ticket['DPA_HoraInc'])}</b>")
    if ticket["DPA_PromocaoIdaVolta"] in ("I", "V"):
        line("Passagem promocional de " + ("ida." if ticket["DPA_PromocaoIdaVolta"] == "I" else "volta."))
    elif ticket["DPA_PromocaoIdaVolta"] == "S":
        line("Passagem promocional de ida e volta.")
    if decree:
        line(safe(decree))
    rule()
    height = 2 * margin + sum(size for _, size in entries)
    buffer = BytesIO()
    canvas = Canvas(buffer, pagesize=(width, height))
    canvas.setTitle(f"Passagem {ticket['DPA_NoPassagem']}")
    y = height - margin
    for paragraph, size in entries:
        y -= size
        if paragraph:
            for part in paragraph if isinstance(paragraph, tuple) else (paragraph,):
                part.drawOn(canvas, margin, y + 1)
        else:
            canvas.line(margin, y + 2, width - margin, y + 2)
    canvas.save()
    return buffer.getvalue()


def windows_printer(configured):
    import win32print
    queues = win32print.EnumPrinters(win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS, None, 2)
    available = []
    for queue in queues:
        description = " ".join(queue[field] or "" for field in ("pPrinterName", "pDriverName", "pPortName")).casefold()
        if any(word in description for word in ("pdf", "onenote", "evernote", "xps", "fax", "anydesk", "portprompt:", "file:", "nul:")):
            continue
        if queue["Status"] & (1 | 2 | 8 | 16 | 128 | 4096 | 1048576):
            continue
        available.append(queue["pPrinterName"])
    if configured:
        return configured if configured in available else None
    if len(available) == 1:
        return available[0]
    if available:
        default = win32print.GetDefaultPrinter()
        return default if default in available else None


def print_receipt(pdf, title):
    configured = os.getenv("ATAC_PRINTER", "")
    if configured.upper() == "PDF":
        return False
    if os.name != "nt":
        if not shutil.which("lp"):
            return False
        args = ["lp", "-t", title]
        if configured:
            args += ["-d", configured]
        return subprocess.run(args, input=pdf, capture_output=True, timeout=15).returncode == 0

    import pypdfium2 as pdfium
    import win32ui
    from PIL import ImageWin

    printer = windows_printer(configured)
    if not printer:
        return False
    # PDFium is not thread-safe. Serialize rendering across Waitress workers.
    with render_lock:
        document = pdfium.PdfDocument(pdf)
        try:
            page = document[0]
            image = page.render(scale=3).to_pil().convert("RGB")
        finally:
            document.close()
    dc = win32ui.CreateDC()
    try:
        dc.CreatePrinterDC(printer)
        scale = min(dc.GetDeviceCaps(88) / 216, dc.GetDeviceCaps(8) / image.width,
                    dc.GetDeviceCaps(10) / image.height)
        dc.StartDoc(title)
        try:
            dc.StartPage()
            ImageWin.Dib(image).draw(dc.GetHandleOutput(), (0, 0, int(image.width * scale), int(image.height * scale)))
            dc.EndPage()
            dc.EndDoc()
        except Exception:
            dc.AbortDoc()
            raise
    finally:
        dc.DeleteDC()
    return True


from threading import Lock
render_lock = Lock()
