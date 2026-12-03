"""Génération des PDF : facture / reçu de séjour et rapport financier mensuel.

Mise en page commune :
- en-tête : logo (proportions conservées) | coordonnées de l'établissement | titre du document,
  aligné verticalement au centre, souligné d'un double filet aux couleurs de la marque ;
- pied de page sur chaque page : identité légale + numéro de page ;
- toutes les cellules de tableau sont des paragraphes (retour à la ligne, aucun débordement).
"""
import io
import os
from datetime import datetime
from xml.sax.saxutils import escape

from flask import current_app
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import (
    HRFlowable, Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)

from app.models import Company
from app.models.base import to_local

# Couleurs de la marque (identiques au reçu imprimé du back-office)
PRIMARY = colors.HexColor("#22006F")
GOLD = colors.HexColor("#B8860B")
INK = colors.HexColor("#1D1B2E")
MUTED = colors.HexColor("#5B5873")
LINE = colors.HexColor("#E4E1F0")
SOFT = colors.HexColor("#F6F4FB")
GOOD = colors.HexColor("#138A52")
BAD = colors.HexColor("#C92A2A")

PAGE_W, PAGE_H = A4
MARGIN_X = 1.8 * cm
FRAME_PAD = 6  # marge intérieure par défaut des cadres reportlab
CONTENT_W = PAGE_W - 2 * MARGIN_X - 2 * FRAME_PAD
FOOTER_H = 1.4 * cm

METHOD_LABELS = {
    "especes": "Espèces", "orange_money": "Orange Money", "mtn_momo": "MTN MoMo",
    "carte": "Carte bancaire", "virement": "Virement", "cheque": "Chèque",
}


def _style(name, size=9, color=INK, bold=False, align=TA_LEFT, leading=None, italic=False, space_after=0):
    font = "Helvetica-BoldOblique" if bold and italic else "Helvetica-Bold" if bold else \
        "Helvetica-Oblique" if italic else "Helvetica"
    return ParagraphStyle(name, fontName=font, fontSize=size, leading=leading or size * 1.3, textColor=color,
                          alignment=align, spaceAfter=space_after)


ST = {
    "co_name": _style("co_name", 13, PRIMARY, bold=True, leading=16),
    "co_slogan": _style("co_slogan", 8.5, GOLD, italic=True, leading=11),
    "co_line": _style("co_line", 8.3, MUTED, leading=11),
    "doc_title": _style("doc_title", 15, PRIMARY, bold=True, align=TA_RIGHT, leading=18),
    "doc_sub": _style("doc_sub", 10, INK, bold=True, align=TA_RIGHT, leading=13),
    "doc_meta": _style("doc_meta", 8.3, MUTED, align=TA_RIGHT, leading=11),
    "h2": _style("h2", 10.5, PRIMARY, bold=True, leading=13),
    "label": _style("label", 7.5, MUTED, bold=True, leading=10),
    "cell": _style("cell", 8.8, INK, leading=11.5),
    "cell_r": _style("cell_r", 8.8, INK, align=TA_RIGHT, leading=11.5),
    "cell_b": _style("cell_b", 8.8, INK, bold=True, leading=11.5),
    "cell_br": _style("cell_br", 8.8, INK, bold=True, align=TA_RIGHT, leading=11.5),
    "th": _style("th", 8.5, colors.white, bold=True, leading=11),
    "th_r": _style("th_r", 8.5, colors.white, bold=True, align=TA_RIGHT, leading=11),
    "big_r": _style("big_r", 11, PRIMARY, bold=True, align=TA_RIGHT, leading=14),
    "big": _style("big", 11, PRIMARY, bold=True, leading=14),
    "note": _style("note", 8.3, MUTED, italic=True, align=TA_CENTER, leading=11),
}


def fmt(amount, company):
    return f"{float(amount or 0):,.0f}".replace(",", " ") + f" {company.currency_symbol or ''}".rstrip()


def P(text, style="cell"):
    """Paragraphe sûr (texte échappé)."""
    return Paragraph(escape(str(text if text is not None else "")), ST[style])


def pct(v):
    return f"{float(v or 0):.2f}".rstrip("0").rstrip(".").replace(".", ",") + " %"


def method_label(m):
    return METHOD_LABELS.get(m, (m or "").replace("_", " ").capitalize())


# ------------------------------------------------------------------------------------------------
# En-tête et pied de page
# ------------------------------------------------------------------------------------------------
def _logo(company, max_w=3.4 * cm, max_h=2.6 * cm):
    """Logo redimensionné sans déformation (None si absent / illisible / SVG)."""
    if not company.logo:
        return None
    path = os.path.join(current_app.config["UPLOAD_FOLDER"], company.logo)
    if not os.path.isfile(path) or path.lower().endswith(".svg"):
        return None
    try:
        from reportlab.lib.utils import ImageReader
        iw, ih = ImageReader(path).getSize()
        scale = min(max_w / iw, max_h / ih)
        img = Image(path, width=iw * scale, height=ih * scale, mask="auto")
        img.hAlign = "LEFT"
        return img
    except Exception:  # image illisible : on ignore le logo
        return None


def _company_block(company):
    lines = [Paragraph(f"<b>{escape(company.name or '')}</b>", ST["co_name"])]
    if company.slogan:
        lines.append(P(company.slogan, "co_slogan"))
    place = ", ".join(x for x in (company.address,
                                  company.city if company.city and company.city not in (company.address or "") else None,
                                  company.country) if x)
    phones = " / ".join(x for x in (company.phone, company.phone2) if x)
    for v in (place, phones and f"Tél. : {phones}", company.email, company.website):
        if v:
            lines.append(P(v, "co_line"))
    legal = " · ".join(x for x in (company.tax_id and f"NIU : {company.tax_id}",
                                   company.trade_register and f"RCCM : {company.trade_register}") if x)
    if legal:
        lines.append(P(legal, "co_line"))
    return lines


def _header(company, title, subtitle=None, meta=()):
    """En-tête : logo | établissement | titre du document (aligné à droite)."""
    logo = _logo(company)
    doc_block = [P(title.upper(), "doc_title")]
    if subtitle:
        doc_block.append(Spacer(1, 2))
        doc_block.append(P(subtitle, "doc_sub"))
    for m in meta:
        doc_block.append(P(m, "doc_meta"))

    logo_w = (logo.drawWidth + 0.45 * cm) if logo else 0
    doc_w = 6.3 * cm
    co_w = CONTENT_W - logo_w - doc_w
    cells = ([logo] if logo else []) + [_company_block(company), doc_block]
    widths = ([logo_w] if logo else []) + [co_w, doc_w]
    t = Table([cells], colWidths=widths)
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    return [
        t,
        Spacer(1, 0.35 * cm),
        HRFlowable(width="100%", thickness=2.4, color=PRIMARY, spaceBefore=0, spaceAfter=1.5),
        HRFlowable(width="100%", thickness=0.8, color=GOLD, spaceBefore=0, spaceAfter=0.55 * cm),
    ]


def _footer_painter(company, footer_text=None):
    legal = " · ".join(x for x in (company.legal_name or company.name,
                                   company.tax_id and f"NIU {company.tax_id}",
                                   company.trade_register and f"RCCM {company.trade_register}",
                                   company.phone) if x)
    printed = f"Édité le {datetime.now():%d/%m/%Y à %H:%M}"

    def paint(canvas, doc):
        canvas.saveState()
        y = FOOTER_H - 0.35 * cm
        canvas.setStrokeColor(LINE)
        canvas.setLineWidth(0.6)
        x0, x1 = MARGIN_X + FRAME_PAD, PAGE_W - MARGIN_X - FRAME_PAD
        canvas.line(x0, y + 0.35 * cm, x1, y + 0.35 * cm)
        canvas.setFont("Helvetica", 7.3)
        canvas.setFillColor(MUTED)
        canvas.drawString(x0, y, legal[:140])
        canvas.drawRightString(x1, y, f"Page {doc.page}")
        canvas.drawString(x0, y - 0.33 * cm, printed)
        if footer_text:
            canvas.drawRightString(x1, y - 0.33 * cm, footer_text[:110])
        canvas.restoreState()
    return paint


def _doc(buf, title):
    return SimpleDocTemplate(buf, pagesize=A4, leftMargin=MARGIN_X, rightMargin=MARGIN_X,
                             topMargin=1.3 * cm, bottomMargin=FOOTER_H + 0.6 * cm, title=title,
                             author="", creator="")


# ------------------------------------------------------------------------------------------------
# Tableaux
# ------------------------------------------------------------------------------------------------
def _grid(rows, widths, right_cols=(), header=True, zebra=True):
    """Tableau stylé : en-tête coloré, lignes fines, colonnes numériques alignées à droite."""
    data = []
    for i, row in enumerate(rows):
        out = []
        for j, v in enumerate(row):
            if not isinstance(v, str):
                out.append(v)
                continue
            if header and i == 0:
                out.append(P(v, "th_r" if j in right_cols else "th"))
            else:
                out.append(P(v, "cell_r" if j in right_cols else "cell"))
        data.append(out)
    t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
    style = [
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("LINEBELOW", (0, 0), (-1, -1), 0.5, LINE),
    ]
    if header:
        style += [("BACKGROUND", (0, 0), (-1, 0), PRIMARY), ("LINEBELOW", (0, 0), (-1, 0), 0, PRIMARY)]
    if zebra:
        for i in range(1 if header else 0, len(data)):
            if (i - (1 if header else 0)) % 2 == 1:
                style.append(("BACKGROUND", (0, i), (-1, i), SOFT))
    t.setStyle(TableStyle(style))
    return t


def _info_box(title, pairs, width):
    """Encadré « libellé : valeur » (client, séjour…)."""
    rows = [[P(title.upper(), "label"), ""]] + [[P(k, "cell"), P(v, "cell_b")] for k, v in pairs if v]
    t = Table(rows, colWidths=[2.6 * cm, width - 2.6 * cm])
    t.setStyle(TableStyle([
        ("SPAN", (0, 0), (-1, 0)),
        ("BOX", (0, 0), (-1, -1), 0.6, LINE),
        ("BACKGROUND", (0, 0), (-1, 0), SOFT),
        ("LINEBELOW", (0, 0), (-1, 0), 0.6, LINE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 3.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 7), ("RIGHTPADDING", (0, 0), (-1, -1), 7),
    ]))
    return t


def _side_by_side(left, right, gap=0.5 * cm):
    w = (CONTENT_W - gap) / 2
    t = Table([[left, "", right]], colWidths=[w, gap, w])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                           ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    return t


def _section(title):
    return [Spacer(1, 0.45 * cm), P(title, "h2"), Spacer(1, 0.18 * cm)]


# ------------------------------------------------------------------------------------------------
# Facture / reçu de séjour
# ------------------------------------------------------------------------------------------------
def invoice_pdf(reservation):
    company = Company.get()
    buf = io.BytesIO()
    r, c, a = reservation, reservation.client, reservation.accommodation
    number = r.invoice_number or r.reference
    doc = _doc(buf, f"Facture {number}")
    elems = _header(company, "Facture", f"N° {number}",
                    meta=(f"Date : {datetime.now():%d/%m/%Y}", f"Réservation : {r.reference}"))

    box_w = (CONTENT_W - 0.5 * cm) / 2
    client = _info_box("Facturé à", [
        ("Client", c.full_name), ("Téléphone", c.phone), ("E-mail", c.email),
        ("Pièce", " ".join(x for x in (c.id_type, c.id_number) if x)),
    ], box_w)
    stay = _info_box("Séjour", [
        ("Hébergement", f"{a.name} ({a.code})"),
        ("Arrivée", f"{r.check_in:%d/%m/%Y}"), ("Départ", f"{r.check_out:%d/%m/%Y}"),
        ("Durée", f"{r.nights} nuit{'s' if r.nights > 1 else ''}"),
        ("Personnes", f"{r.adults} adulte(s)" + (f", {r.children} enfant(s)" if r.children else "")),
    ], box_w)
    elems += [_side_by_side(client, stay), Spacer(1, 0.55 * cm)]

    rows = [["Désignation", "Qté", "Prix unitaire", "Montant"],
            [f"Hébergement {a.name} — {r.nights} nuit(s)", str(r.nights), fmt(r.nightly_rate, company),
             fmt(r.accommodation_amount, company)]]
    if r.extra_beds:
        rows.append(["Lit(s) supplémentaire(s)", str(r.extra_beds * r.nights),
                     fmt(a.extra_bed_price, company), fmt(r.extra_beds_amount, company)])
    for ch in r.charges:
        rows.append([f"{ch.category} — {ch.description}", str(ch.quantity),
                     fmt(ch.unit_price, company), fmt(ch.total, company)])
    if r.discount_amount:
        rows.append([f"Remise {r.discount_reason or ''}".strip(), "", "", f"- {fmt(r.discount_amount, company)}"])
    elems.append(_grid(rows, [8.9 * cm, 1.6 * cm, 3.5 * cm, CONTENT_W - 14.0 * cm], right_cols=(1, 2, 3)))

    # Totaux : bloc aligné à droite
    tax_label = f"TVA {float(company.tax_rate or 0):g} %" + (" (incluse)" if company.prices_include_tax else "")
    tot = [[P(tax_label), P(fmt(r.tax_amount, company), "cell_r")]]
    if r.tourist_tax_amount:
        tot.append([P("Taxe de séjour"), P(fmt(r.tourist_tax_amount, company), "cell_r")])
    tot += [[P("TOTAL", "big"), P(fmt(r.total_amount, company), "big_r")],
            [P("Montant payé"), P(fmt(r.amount_paid, company), "cell_r")],
            [P("RESTE À PAYER", "cell_b"), Paragraph(
                f"<font color='{'#C92A2A' if r.balance > 0 else '#138A52'}'><b>{escape(fmt(r.balance, company))}</b></font>",
                ST["cell_br"])]]
    total_row = len(tot) - 3
    tt = Table(tot, colWidths=[4.6 * cm, 3.6 * cm], hAlign="RIGHT")
    tt.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("LINEBELOW", (0, 0), (-1, -1), 0.5, LINE),
        ("BACKGROUND", (0, total_row), (-1, total_row), SOFT),
        ("LINEABOVE", (0, total_row), (-1, total_row), 1.2, PRIMARY),
        ("LINEBELOW", (0, total_row), (-1, total_row), 1.2, PRIMARY),
    ]))
    elems += [Spacer(1, 0.25 * cm), tt]

    payments = [p for p in r.payments if not getattr(p, "is_refund", False)]
    if payments:
        prow = [["Date", "N° de reçu", "Mode de paiement", "Montant"]] + [
            [f"{to_local(p.paid_at):%d/%m/%Y %H:%M}", p.receipt_number, method_label(p.method), fmt(p.amount, company)]
            for p in payments]
        elems += _section("Paiements reçus")
        elems.append(_grid(prow, [3.8 * cm, 5 * cm, 4.4 * cm, CONTENT_W - 13.2 * cm], right_cols=(3,)))

    bank = [x for x in (company.bank_name and company.bank_account and f"{company.bank_name} : {company.bank_account}",
                        company.mobile_money_numbers and f"Mobile Money : {company.mobile_money_numbers}") if x]
    if bank and r.balance > 0:
        elems += _section("Moyens de paiement")
        elems += [P(b, "co_line") for b in bank]
    if company.invoice_footer:
        elems += [Spacer(1, 0.8 * cm), P(company.invoice_footer, "note")]
    elems += [Spacer(1, 0.4 * cm), P("Merci pour votre confiance.", "note")]
    doc.build(elems, onFirstPage=_footer_painter(company), onLaterPages=_footer_painter(company))
    buf.seek(0)
    return buf


# ------------------------------------------------------------------------------------------------
# Rapport financier mensuel
# ------------------------------------------------------------------------------------------------
def _kpi_cards(cards):
    """Rangée de cartes chiffres-clés."""
    w = CONTENT_W / len(cards)
    cells = []
    for label, value, color in cards:
        cells.append([P(label.upper(), "label"), Spacer(1, 2),
                      Paragraph(f"<font color='{color}'><b>{escape(value)}</b></font>",
                                _style("kv", 12.5, INK, leading=15))])
    t = Table([cells], colWidths=[w] * len(cards))
    style = [("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("BACKGROUND", (0, 0), (-1, -1), SOFT),
             ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
             ("LEFTPADDING", (0, 0), (-1, -1), 9), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
             ("LINEBEFORE", (1, 0), (-1, -1), 2, colors.white),
             ("LINEABOVE", (0, 0), (-1, 0), 2, PRIMARY)]
    t.setStyle(TableStyle(style))
    return t


def monthly_report_pdf(pnl, occupancy, title):
    company = Company.get()
    buf = io.BytesIO()
    doc = _doc(buf, title)
    # « Rapport financier - Novembre 2026 » → titre + sous-titre
    import re
    main, period = (re.split(r"\s+[-–—]\s+", title, maxsplit=1) + [None])[:2]
    elems = _header(company, main or title, period or None, meta=(f"Édité le {datetime.now():%d/%m/%Y}",))

    profit = pnl["is_profitable"]
    color = "#138A52" if profit else "#C92A2A"
    elems.append(_kpi_cards([
        ("Encaissements nets", fmt(pnl["revenue"]["net_collected"], company), "#22006F"),
        ("Dépenses", fmt(pnl["expenses"]["total"], company), "#1D1B2E"),
        (f"Résultat ({pnl['result_label'].lower()})", fmt(pnl["net_result"], company), color),
        ("Taux d'occupation", pct(occupancy['occupancy_rate']), "#1D1B2E"),
    ]))

    elems += _section("Synthèse")
    elems.append(_grid([
        ["Indicateur", "Valeur"],
        ["Encaissements bruts", fmt(pnl["revenue"]["gross_collected"], company)],
        ["Remboursements", fmt(pnl["revenue"]["refunds"], company)],
        ["Encaissements nets", fmt(pnl["revenue"]["net_collected"], company)],
        ["Total dépenses", fmt(pnl["expenses"]["total"], company)],
        ["Résultat net", fmt(pnl["net_result"], company)],
        ["Marge", pct(pnl['margin_rate'])],
        ["Taux d'occupation", pct(occupancy['occupancy_rate'])],
        ["Nuits vendues", str(occupancy["nights_sold"])],
        ["Prix moyen / nuit (ADR)", fmt(occupancy["adr"], company)],
        ["Revenu par hébergement disponible (RevPAR)", fmt(occupancy["revpar"], company)],
    ], [CONTENT_W - 5.5 * cm, 5.5 * cm], right_cols=(1,)))

    items = [[e["category"], str(e["count"]), fmt(e["amount"], company), pct(e['percentage'])]
             for e in pnl["expenses"]["by_category"]]
    rows = [["Catégorie", "Nb", "Montant", "Part"]] + (items or [["Aucune dépense sur la période", "", "", ""]])
    elems.append(KeepTogether(_section("Dépenses par catégorie") +
                              [_grid(rows, [CONTENT_W - 9.5 * cm, 1.8 * cm, 4.7 * cm, 3 * cm], right_cols=(1, 2, 3))]))

    methods = [[method_label(m["method"]), str(m["count"]), fmt(m["amount"], company)]
               for m in pnl["revenue"]["by_method"]]
    rows = [["Mode de paiement", "Nb", "Montant"]] + (methods or [["Aucun encaissement sur la période", "", ""]])
    elems.append(KeepTogether(_section("Encaissements par mode de paiement") +
                              [_grid(rows, [CONTENT_W - 6.5 * cm, 1.8 * cm, 4.7 * cm], right_cols=(1, 2))]))
    doc.build(elems, onFirstPage=_footer_painter(company), onLaterPages=_footer_painter(company))
    buf.seek(0)
    return buf
