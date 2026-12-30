"""Resumo de fechamento no formato do impresso de caixa."""
from collections import defaultdict
from decimal import Decimal
from io import BytesIO
from pathlib import Path

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas


def movement_pdf(company, row, tickets, issued_at, brl, brdate, brtime, payments):
    output = BytesIO()
    canvas = Canvas(output, pagesize=(595, 842))
    canvas.setTitle(f"Movimento {row['HPA_Controle']:010d}")
    regular, bold = "Helvetica", "Helvetica-Bold"
    fonts = Path("C:/Windows/Fonts")
    if all((fonts / name).exists() for name in ("verdana.ttf", "verdanab.ttf")):
        regular, bold = "Verdana", "Verdana-Bold"
        if bold not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(regular, str(fonts / "verdana.ttf")))
            pdfmetrics.registerFont(TTFont(bold, str(fonts / "verdanab.ttf")))

    def text(x, y, value, heavy=False, align="left", width=200, size=8):
        font = bold if heavy else regular
        value = str(value or "") if value != 0 else "0"
        length = pdfmetrics.stringWidth(value, font, size)
        canvas.setFont(font, size * min(1, width / max(length, 1)))
        draw = {"left": canvas.drawString, "right": canvas.drawRightString, "center": canvas.drawCentredString}
        draw[align](x, 842-y, value)

    def rule(y, start=0, end=204):
        canvas.setLineWidth(.75)
        canvas.line(start, 842-y, end, 842-y)

    def money(value):
        return brl(value).replace("R$ ", "")

    text(104, 56, company["B01_Nome_Fantasia"], True, "center")
    words = company["B01_Razao_Social"].split()
    split = len(words)
    while split > 1 and pdfmetrics.stringWidth(" ".join(words[:split]), regular, 8) > 194:
        split -= 1
    text(104, 68, " ".join(words[:split]), align="center")
    text(104, 77, " ".join(words[split:]), align="center")
    rule(82)
    cep = str(company["B01_CEP"] or "").zfill(8)
    cnpj = str(company["B01_CGC"] or "").zfill(14)
    text(108, 95, f"{company['B01_Endereco']} | {cep[:2]}.{cep[2:5]}-{cep[5:]}", align="center")
    text(108, 104, f"CNPJ: {cnpj[:2]}.{cnpj[2:5]}.{cnpj[5:8]}/{cnpj[8:12]}-{cnpj[12:]}", align="center")
    text(108, 115, f"Fone: {company['B01_Telefone']} | {company['B01_Cidade']}-{company['B01_UF']}", align="center")
    rule(119)
    for i, (label, x, value) in enumerate([
        ("Controle", 48, f"{row['HPA_Controle']:010d}"), ("Data", 37, issued_at.strftime("%d/%m/%Y - %H:%M")),
        ("Saída", 37, f"{brdate(row['HPA_Data'])} - {brtime(row['HPA_HoraSaida'])}"),
        ("Autorização", 62, row["autorizacao"]), ("Proprietário", 62, row["PRO_Nome"]),
        ("Operador", 62, row["HPA_UsuarioInc"])]):
        text(5, 129+14*i, label+":")
        text(x, 129+14*i, value, True, width=204-x)
    rule(207)
    destinations = defaultdict(list)
    cancelled, promotions = [], []
    for ticket in reversed(tickets):
        if ticket["DPA_Situacao"] == "Cancelada":
            cancelled.append(ticket)
        elif ticket["DPA_Promocao"] == "S" and ticket["DPA_PromocaoIdaVolta"] == "V":
            promotions.append(ticket)
        else:
            destinations[ticket["ROT_Descricao"]].append(ticket)

    def total(items):
        return sum(Decimal(str(t["DPA_ValorPagar"])) for t in items)

    net, association, extra = (Decimal(str(row[k])) for k in ("HPA_ValorMovimento","HPA_TaxaAssociacao","HPA_TaxaAdicional"))
    sold = row["HPA_QtdePassVendidas"]
    for y, label, value, right, qty in [
        (217,"Total Passagens",net,"Vagas",row["HPA_QtdeVagas"]),
        (231,"Taxa Associação",association,"Vendidas",sold),
        (246,"Taxa Adicional",extra,"Reservadas",row["HPA_QtdeVagasReser"]),
        (260,"Promoções",total(promotions),"",0),
        (280,"Total Receber",net-association-extra-total(promotions),"Disponíveis",row["HPA_QtdeVagasDisp"]-sold)]:
        text(5,y,label+":",y==280)
        text(121,y,money(value),True,"right",48)
        if right:
            text(127,y,right+":",y==280)
            text(204,y,qty,True,"right")
    canvas.line(125,842-207,125,842-266)
    rule(266,82)
    rule(286)
    y = 297

    def heading(columns):
        for x, caption in columns:
            text(x,y,caption,True)
        rule(y+4)

    columns = [(5,"Destino"),(145,"Qtd"),(178,"Total")]
    heading(columns)
    for route, items in sorted(destinations.items()):
        y += 17
        if y > 785:
            canvas.showPage()
            y = 55
            heading(columns)
            y += 17
        text(5,y,route,width=135)
        text(161,y,f"{len(items):02d}",align="right")
        text(201,y,money(total(items)),align="right")
    rule(y+5)
    for title, items in [("Passagens Canceladas...",cancelled),("Passagens - Promoção...",promotions)]:
        if not items:
            continue
        y += 47
        if y > 745:
            canvas.showPage()
            y = 55
        text(5,y,title,True)
        rule(y+4,end=207)
        y += 17
        columns = [(5,"Seq."),(33,"Tipo"),(90,"F.Pagto"),(183,"Valor")]
        heading(columns)
        for t in items:
            y += 15
            if y > 785:
                canvas.showPage()
                y = 55
                text(5,y,title,True)
                y += 17
                heading(columns)
                y += 15
            text(8,y,f"{t['DPA_Sequencia']:02d}")
            text(33,y,"Isento" if t["DPA_TipoPassagem"]==2 else "Normal")
            text(90,y,payments.get(t["DPA_FormaPagto"],""))
            text(207,y,money(t["DPA_ValorPagar"]),align="right")
        rule(y+9,end=207)
        y += 20
        text(48,y,"Total...",True)
        text(125,y,f"{len(items):02d}",align="right")
        text(207,y,money(total(items)),align="right")
        y -= 16
    canvas.save()
    output.seek(0)
    return output
