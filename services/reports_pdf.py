"""
RideMatch — relatórios em PDF (rentabilidade e reservas), gerados no servidor com ReportLab.

Usa exatamente os mesmos números dos ecrãs e dos CSV (calculados pelo backend). Os valores são estimativas de
gestão, não contabilidade oficial — o rodapé diz isso em todas as páginas.
"""
import datetime
import io
import os

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

BLUE = colors.HexColor("#1B54F0")
NAVY = colors.HexColor("#0B1E78")
SOFT = colors.HexColor("#5B6474")
LINE = colors.HexColor("#D9DEE8")
ZEBRA = colors.HexColor("#F3F6FC")
LOGO = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "brand", "ridematch-logo.png")


def _mt(v):
    return "MT " + f"{float(v or 0):,.2f}".replace(",", " ").replace(".", ",")


def _pct(v):
    return "—" if v is None else f"{v:.1f}%".replace(".", ",")


def _styles():
    ss = getSampleStyleSheet()
    return {
        "title": ParagraphStyle("t", parent=ss["Title"], fontName="Helvetica-Bold", fontSize=16, textColor=NAVY,
                                alignment=0, spaceAfter=2),
        "sub": ParagraphStyle("s", parent=ss["Normal"], fontSize=9, textColor=SOFT, leading=12),
        "cell": ParagraphStyle("c", parent=ss["Normal"], fontSize=8, leading=10),
        "cellr": ParagraphStyle("cr", parent=ss["Normal"], fontSize=8, leading=10, alignment=TA_RIGHT),
        "kpi_v": ParagraphStyle("kv", parent=ss["Normal"], fontName="Helvetica-Bold", fontSize=13, textColor=NAVY, leading=16),
        "kpi_l": ParagraphStyle("kl", parent=ss["Normal"], fontSize=7.5, textColor=SOFT, leading=9),
        "note": ParagraphStyle("n", parent=ss["Normal"], fontSize=7.5, textColor=SOFT, leading=10),
    }


def _doc(buf, title):
    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(SOFT)
        canvas.drawString(15 * mm, 9 * mm, f"RideMatch · {title} · gerado a {datetime.date.today().strftime('%d/%m/%Y')} · "
                                           "estimativa de gestão, não substitui a contabilidade oficial")
        canvas.drawRightString(doc.pagesize[0] - 15 * mm, 9 * mm, f"Página {doc.page}")
        canvas.restoreState()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=15 * mm, rightMargin=15 * mm, topMargin=12 * mm,
                            bottomMargin=16 * mm, title=title, author="RideMatch")
    return doc, footer


def _header(st, title, owner_name, period_from, period_to):
    parts = []
    if os.path.exists(LOGO):
        logo = Image(LOGO, width=46 * mm, height=13 * mm)
        logo.hAlign = "LEFT"
        parts.append(logo)
        parts.append(Spacer(1, 4 * mm))
    parts.append(Paragraph(title, st["title"]))
    parts.append(Paragraph(f"{owner_name} · período de {period_from.strftime('%d/%m/%Y')} a {period_to.strftime('%d/%m/%Y')}", st["sub"]))
    parts.append(Spacer(1, 5 * mm))
    return parts


def _kpis(st, items):
    cells = [[Paragraph(v, st["kpi_v"]) for v, _ in items], [Paragraph(label, st["kpi_l"]) for _, label in items]]
    t = Table(cells, colWidths=[(267 * mm) / len(items)] * len(items))
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.5, LINE), ("INNERGRID", (0, 0), (-1, -1), 0, colors.white),
                           ("LINEAFTER", (0, 0), (-2, -1), 0.5, LINE), ("BACKGROUND", (0, 0), (-1, -1), ZEBRA),
                           ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                           ("LEFTPADDING", (0, 0), (-1, -1), 7)]))
    return t


def _table(st, header, rows, widths, right_cols=(), total_row=False):
    # cabeçalho branco sobre azul (a cor vai no próprio texto: os parágrafos não herdam a cor da célula)
    data = [[Paragraph(f"<font color='white'><b>{h}</b></font>", st["cell"]) for h in header]]
    for r in rows:
        data.append([Paragraph(str(c), st["cellr"] if i in right_cols else st["cell"]) for i, c in enumerate(r)])
    style = [("BACKGROUND", (0, 0), (-1, 0), NAVY),
             ("LINEBELOW", (0, 0), (-1, -1), 0.3, LINE), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
             ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
    for i in range(1, len(data)):
        if i % 2 == 0:
            style.append(("BACKGROUND", (0, i), (-1, i), ZEBRA))
    if total_row and len(data) > 1:
        style += [("BACKGROUND", (0, len(data) - 1), (-1, len(data) - 1), colors.HexColor("#E4EBFF")),
                  ("LINEABOVE", (0, len(data) - 1), (-1, len(data) - 1), 0.8, BLUE)]
    t = Table(data, colWidths=widths, repeatRows=1)
    t.setStyle(TableStyle(style))
    return t


def profitability_pdf(owner_name, period_from, period_to, rows, totals, note, billing_active):
    buf = io.BytesIO()
    st = _styles()
    doc, footer = _doc(buf, "Relatório de rentabilidade")
    util = _pct(totals.get("utilization"))
    story = _header(st, "Relatório de rentabilidade da frota", owner_name, period_from, period_to)
    story.append(_kpis(st, [(util, f"Ocupação ({totals['rented_days']} de {totals['available_days']} dias disponíveis)"),
                            (_mt(totals["gross"]), "Receita bruta (aluguer + motorista)"),
                            (_mt(totals["costs"]), "Despesas e manutenção"),
                            (_mt(totals["result"]), "Resultado estimado")]))
    story.append(Spacer(1, 5 * mm))
    comm_label = "Comissão" if billing_active else "Comissão estimada (não cobrada)"
    header = ["Veículo", "Matrícula", "Ocupação", "Dias alugados", "Reservas", "Receita bruta", comm_label, "Líquido",
              "Despesas", "Resultado"]
    body = []
    for r in rows:
        body.append([f"{r.get('marca') or ''} {r['name']}".strip(), r["plate"],
                     _pct(r["utilization"]),
                     f"{r['rented_days']} / {r['available_days']}", r["bookings"], _mt(r["gross"]),
                     _mt(r["commission"] if billing_active else r["commission_estimate"]), _mt(r["net"]), _mt(r["costs"]),
                     _mt(r["result"])])
    body.append(["<b>TOTAL</b>", "", util, f"{totals['rented_days']} / {totals['available_days']}", totals["bookings"],
                 f"<b>{_mt(totals['gross'])}</b>", _mt(totals["commission"] if billing_active else totals["commission_estimate"]),
                 f"<b>{_mt(totals['net'])}</b>", _mt(totals["costs"]), f"<b>{_mt(totals['result'])}</b>"])
    story.append(_table(st, header, body, [48 * mm, 24 * mm, 18 * mm, 22 * mm, 19 * mm, 27 * mm, 31 * mm, 27 * mm,
                                           25 * mm, 26 * mm], right_cols=(2, 3, 4, 5, 6, 7, 8, 9), total_row=True))
    story.append(Spacer(1, 4 * mm))
    story.append(Paragraph(note, st["note"]))
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


def bookings_pdf(owner_name, period_from, period_to, bookings, status_labels):
    buf = io.BytesIO()
    st = _styles()
    doc, footer = _doc(buf, "Relatório de reservas")
    story = _header(st, "Relatório de reservas", owner_name, period_from, period_to)
    counted = [b for b in bookings if b["status"] in ("confirmada", "em_curso", "concluida")]
    gross = sum(float(b["total_price"] or 0) - float(b["discount_amount"] or 0) + float(b["delivery_fee"] or 0)
                + float(b["driver_fee_amount"] or 0) for b in counted)
    story.append(_kpis(st, [(str(len(bookings)), "Reservas no período"),
                            (str(sum(1 for b in bookings if b["status"] == "concluida")), "Concluídas"),
                            (str(sum(1 for b in bookings if b["status"] == "cancelada")), "Canceladas"),
                            (_mt(gross), "Valor das reservas confirmadas")]))
    story.append(Spacer(1, 5 * mm))
    body = []
    for b in bookings:
        total = float(b["total_price"] or 0) - float(b["discount_amount"] or 0) + float(b["delivery_fee"] or 0) + float(b["driver_fee_amount"] or 0)
        body.append([f"#{b['id']}", f"{b['marca'] or ''} {b['vehicle_name']}".strip(), b["plate"], b["customer_name"],
                     f"{b['start_date']} → {b['end_date']}", "Sim" if b["with_driver"] else "Não",
                     status_labels.get(b["status"], b["status"]), _mt(total)])
    story.append(_table(st, ["Reserva", "Veículo", "Matrícula", "Cliente", "Período", "Motorista", "Estado", "Valor"],
                        body or [["—", "Sem reservas neste período", "", "", "", "", "", ""]],
                        [18 * mm, 50 * mm, 26 * mm, 50 * mm, 45 * mm, 20 * mm, 26 * mm, 32 * mm], right_cols=(7,)))
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


def _esc(s):
    return (str(s or "")).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _photo_grid(paths, cols=4, width=62 * mm):
    """Fotos da inspeção em grelha (as que não abrirem são ignoradas)."""
    from reportlab.lib.utils import ImageReader
    cells = []
    for p in paths:
        try:
            iw, ih = ImageReader(p).getSize()
            h = min(width * ih / iw, 48 * mm)
            img = Image(p, width=h * iw / ih, height=h)
            cells.append(img)
        except Exception:  # noqa: BLE001 — ficheiro em falta ou formato não suportado
            continue
    if not cells:
        return None
    rows = [cells[i:i + cols] + [""] * (cols - len(cells[i:i + cols])) for i in range(0, len(cells), cols)]
    t = Table(rows, colWidths=[width + 4 * mm] * cols)
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    return t


def booking_document_pdf(number, owner_name, period_from, period_to, contract_title, contract_text, legal_note,
                         accepted, operation, inspections, signature_path=None, signed_by=None, closing=None):
    """Documento da reserva: contrato aceite + inspeções de entrega/devolução (com fotos) + comparação.
    inspections: [{label, created_at, odometer, fuel, accessories, damages, notes, customer_response, photo_paths}]"""
    from reportlab.lib.pagesizes import A4 as PORTRAIT
    buf = io.BytesIO()
    st = _styles()
    st["body"] = ParagraphStyle("b", parent=st["sub"], fontSize=9, textColor=colors.black, leading=12.5)
    st["h2"] = ParagraphStyle("h2", parent=st["title"], fontSize=12.5, spaceBefore=8, spaceAfter=4)
    title = f"Reserva {number}"

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(SOFT)
        canvas.drawString(15 * mm, 9 * mm, f"RideMatch · {title} · gerado a {datetime.date.today().strftime('%d/%m/%Y')}")
        canvas.drawRightString(doc.pagesize[0] - 15 * mm, 9 * mm, f"Página {doc.page}")
        canvas.restoreState()
    doc = SimpleDocTemplate(buf, pagesize=PORTRAIT, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=12 * mm,
                            bottomMargin=16 * mm, title=title, author="RideMatch")
    global_width = PORTRAIT[0] - 30 * mm
    story = _header(st, f"{_esc(contract_title)} — {number}", owner_name, period_from, period_to)
    story.append(Paragraph(_esc(accepted), st["sub"]))
    story.append(Spacer(1, 4 * mm))
    for para in (contract_text or "").split("\n"):
        story.append(Paragraph(_esc(para) if para.strip() else "&nbsp;", st["body"]))
    story.append(Spacer(1, 3 * mm))
    if signature_path and os.path.exists(signature_path):
        try:
            story.append(Paragraph(f"Assinatura do cliente ({_esc(signed_by or '')}):", st["body"]))
            story.append(Image(signature_path, width=70 * mm, height=28 * mm, hAlign="LEFT"))
        except Exception:  # noqa: BLE001 — assinatura ilegível: o resto do documento continua
            pass
    story.append(Paragraph(_esc(legal_note), st["note"]))

    story.append(Paragraph("Inspeções do veículo", st["h2"]))
    if not inspections:
        story.append(Paragraph("Ainda não há inspeções registadas para esta reserva.", st["body"]))
    for ins in inspections:
        story.append(Paragraph(f"<b>{_esc(ins['label'])}</b> · {_esc(ins['created_at'])}", st["body"]))
        rows = [["Quilometragem", f"{ins['odometer']:,} km".replace(",", " ") if ins.get("odometer") is not None else "—"],
                ["Combustível", ins.get("fuel") or "—"],
                ["Acessórios presentes", ", ".join(ins.get("accessories") or []) or "—"],
                ["Danos registados", ins.get("damages") or "Nenhum"],
                ["Observações", ins.get("notes") or "—"],
                ["Confirmação do cliente", ins.get("customer_response") or "Ainda sem resposta"]]
        t = Table([[Paragraph(f"<b>{_esc(a)}</b>", st["cell"]), Paragraph(_esc(b), st["cell"])] for a, b in rows],
                  colWidths=[45 * mm, global_width - 45 * mm])
        t.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.3, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("BACKGROUND", (0, 0), (0, -1), ZEBRA)]))
        story.append(t)
        grid = _photo_grid(ins.get("photo_paths") or [], cols=3, width=(global_width / 3) - 6 * mm)
        if grid:
            story.append(Spacer(1, 2 * mm))
            story.append(grid)
        story.append(Spacer(1, 4 * mm))
    if operation and operation.get("delivery") and operation.get("return"):
        story.append(Paragraph("Comparação entrega / devolução", st["h2"]))
        fuel = operation.get("fuel_change")
        fuel_txt = "igual" if fuel == 0 else ("—" if fuel is None else (f"{abs(fuel)} nível(is) {'acima' if fuel > 0 else 'abaixo'}"))
        rows = [["Quilómetros percorridos", f"{operation['km_driven']:,} km".replace(",", " ") if operation.get("km_driven") is not None else "—"],
                ["Combustível na devolução", fuel_txt],
                ["Acessórios em falta", ", ".join(operation.get("missing_accessories") or []) or "Nenhum"]]
        t = Table([[Paragraph(f"<b>{_esc(a)}</b>", st["cell"]), Paragraph(_esc(b), st["cell"])] for a, b in rows],
                  colWidths=[45 * mm, global_width - 45 * mm])
        t.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.3, LINE), ("BACKGROUND", (0, 0), (0, -1), ZEBRA)]))
        story.append(t)
    if closing:
        story.append(Paragraph("Fecho do contrato", st["h2"]))
        rows = [[x["label"] + (f" — {x['detail']}" if x.get("detail") else ""), _mt(x["amount"])] for x in closing.get("lines", [])]
        rows += [["Total de extras", _mt(closing.get("extras_total"))], ["Caução recebida", _mt(closing.get("deposit"))],
                 ["Caução retida", _mt(closing.get("retained"))], ["Caução devolvida", _mt(closing.get("returned"))]]
        if closing.get("balance_due"):
            rows.append(["Valor ainda em falta", _mt(closing["balance_due"])])
        t = Table([[Paragraph(_esc(a), st["cell"]), Paragraph(_esc(b), st["cellr"])] for a, b in rows],
                  colWidths=[global_width - 40 * mm, 40 * mm])
        t.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.3, LINE), ("BACKGROUND", (0, -4), (-1, -1), ZEBRA)]))
        story.append(t)
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
