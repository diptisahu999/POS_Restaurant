# -*- coding: utf-8 -*-
import io
import os
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .xlsx_exporter import REPORT_TITLES


def _register_fonts():
    """Register Unicode TTF fonts (e.g., Arial on Windows) so currency symbols like ₹ render cleanly."""
    font_reg = 'Helvetica'
    font_bold = 'Helvetica-Bold'
    supports_unicode = False
    candidates = [
        (r'C:\Windows\Fonts\arial.ttf', r'C:\Windows\Fonts\arialbd.ttf', 'ArialUni', 'ArialUni-Bold'),
        (r'C:\Windows\Fonts\segoeui.ttf', r'C:\Windows\Fonts\segoeuib.ttf', 'SegoeUI', 'SegoeUI-Bold'),
        ('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf', 'DejaVuSans', 'DejaVuSans-Bold'),
    ]
    for reg_path, bold_path, reg_name, bold_name in candidates:
        if os.path.exists(reg_path):
            try:
                if reg_name not in pdfmetrics.getRegisteredFontNames():
                    pdfmetrics.registerFont(TTFont(reg_name, reg_path))
                font_reg = reg_name
                if os.path.exists(bold_path):
                    if bold_name not in pdfmetrics.getRegisteredFontNames():
                        pdfmetrics.registerFont(TTFont(bold_name, bold_path))
                    font_bold = bold_name
                else:
                    font_bold = reg_name
                supports_unicode = True
                break
            except Exception:
                continue
    return font_reg, font_bold, supports_unicode


def generate_sale_details_pdf(payload):
    """Build a crisp, printable, filter-aware PDF for any of the 9 report types."""
    font_reg, font_bold, supports_unicode = _register_fonts()
    meta = payload.get('meta', {})
    summary = payload.get('summary', {})
    money_flow = payload.get('money_flow') or {}
    report_type = meta.get('report_type', 'complete_sales')
    title = REPORT_TITLES.get(report_type, 'POS Sale Details Report')

    raw_sym = meta.get('currency_symbol', '₹')
    sym = raw_sym if supports_unicode else ('Rs.' if raw_sym == '₹' else raw_sym)

    def fmt_cur(val):
        if val is None or val == '-':
            return '-'
        if isinstance(val, str):
            return val
        num = float(val or 0.0)
        if num < 0:
            return f"-{sym}{abs(num):,.2f}"
        return f"{sym}{num:,.2f}"

    def fmt_num(val):
        if val is None or val == '-':
            return '-'
        f = float(val or 0.0)
        return str(int(f)) if f.is_integer() else f"{f:,.2f}"

    use_landscape = report_type in ('complete_sales', 'date_wise', 'order_wise', 'product_wise', 'refund_cancellation', 'pos_session', 'cash_collection', 'cover_analysis', 'cashier_wise', 'nc_summary', 'pending_kot_check')
    pagesize = landscape(A4) if use_landscape else A4
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=pagesize,
        leftMargin=10 * mm,
        rightMargin=10 * mm,
        topMargin=12 * mm,
        bottomMargin=12 * mm,
        title=title,
    )

    base_styles = getSampleStyleSheet()
    st_title = ParagraphStyle('SDTitle', parent=base_styles['Normal'], fontName=font_bold, fontSize=14, textColor=colors.HexColor('#0F172A'), spaceAfter=2)
    st_sub = ParagraphStyle('SDSub', parent=base_styles['Normal'], fontName=font_reg, fontSize=8.5, textColor=colors.HexColor('#475569'), spaceAfter=6)
    st_sec = ParagraphStyle('SDSec', parent=base_styles['Normal'], fontName=font_bold, fontSize=10.5, textColor=colors.HexColor('#1E3A8A'), spaceBefore=8, spaceAfter=4)
    st_cell = ParagraphStyle('SDCell', parent=base_styles['Normal'], fontName=font_reg, fontSize=7.5, leading=9.5, textColor=colors.HexColor('#0F172A'))
    st_cell_r = ParagraphStyle('SDCellR', parent=st_cell, alignment=2)
    st_cell_c = ParagraphStyle('SDCellC', parent=st_cell, alignment=1)
    st_hdr = ParagraphStyle('SDHdr', parent=base_styles['Normal'], fontName=font_bold, fontSize=7.5, leading=9.5, textColor=colors.white)
    st_hdr_r = ParagraphStyle('SDHdrR', parent=st_hdr, alignment=2)
    st_hdr_c = ParagraphStyle('SDHdrC', parent=st_hdr, alignment=1)
    st_tot = ParagraphStyle('SDTot', parent=base_styles['Normal'], fontName=font_bold, fontSize=7.8, leading=9.5, textColor=colors.HexColor('#0F172A'))
    st_tot_r = ParagraphStyle('SDTotR', parent=st_tot, alignment=2)

    elements = []
    elements.append(Paragraph(f"{meta.get('company_name', '')} — {title}", st_title))
    elements.append(Paragraph(
        f"<b>Period:</b> {meta.get('period', '')} &nbsp;&nbsp;|&nbsp;&nbsp; "
        f"<b>Employee Scope:</b> {meta.get('employee_scope', '')} &nbsp;&nbsp;|&nbsp;&nbsp; "
        f"<b>Generated:</b> {meta.get('generated_on', '')} by {meta.get('generated_by', '')}<br/>"
        f"<b>Filters:</b> {meta.get('active_filters', 'Default')}",
        st_sub
    ))

    avail_w = doc.width

    def make_table(headers, body_rows, col_ratios, alignments, total_row=None):
        widths = [avail_w * r for r in col_ratios]
        tdata = []
        hdr_cells = []
        for idx, h in enumerate(headers):
            al = alignments[idx]
            style = st_hdr_r if al == 'r' else (st_hdr_c if al == 'c' else st_hdr)
            hdr_cells.append(Paragraph(str(h), style))
        tdata.append(hdr_cells)

        for row in body_rows:
            rcells = []
            for idx, val in enumerate(row):
                al = alignments[idx]
                style = st_cell_r if al == 'r' else (st_cell_c if al == 'c' else st_cell)
                rcells.append(Paragraph(str(val if val is not None else '-'), style))
            tdata.append(rcells)

        if total_row:
            tcells = []
            for idx, val in enumerate(total_row):
                al = alignments[idx]
                style = st_tot_r if al == 'r' else st_tot
                tcells.append(Paragraph(str(val if val is not None else ''), style))
            tdata.append(tcells)

        tbl = Table(tdata, colWidths=widths, repeatRows=1)
        style_cmds = [
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1E3A8A')),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('GRID', (0, 0), (-1, -1), 0.35, colors.HexColor('#CBD5E1')),
            ('ROWBACKGROUNDS', (0, 1), (-1, -2 if total_row else -1), [colors.white, colors.HexColor('#F8FAFC')]),
            ('TOPPADDING', (0, 0), (-1, -1), 3.5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 3.5),
            ('LEFTPADDING', (0, 0), (-1, -1), 4),
            ('RIGHTPADDING', (0, 0), (-1, -1), 4),
        ]
        if total_row:
            style_cmds += [
                ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#E2E8F0')),
                ('LINEABOVE', (0, -1), (-1, -1), 1.0, colors.HexColor('#334155')),
            ]
        tbl.setStyle(TableStyle(style_cmds))
        return tbl

    # Summary Banner Block for all reports
    kpi_rows = [
        ['Total Orders', fmt_num(summary.get('total_orders', 0)), 'Completed', fmt_num(summary.get('completed_orders', 0)), 'Cancelled', fmt_num(summary.get('cancelled_orders', 0)), 'Refunded', fmt_num(summary.get('refunded_orders', 0))],
        ['Gross Sales', fmt_cur(summary.get('gross_sales', 0)), 'Discounts', fmt_cur(summary.get('total_discounts', 0)), 'Net Sales', fmt_cur(summary.get('net_sales', 0)), 'Tax Collected', fmt_cur(summary.get('total_tax', 0))],
        ['Total Sales', fmt_cur(summary.get('total_sales', 0)), 'Collected', fmt_cur(summary.get('total_payments_collected', 0)), 'Pending', fmt_cur(summary.get('pending_payments', 0)), 'Cash / Card / UPI', f"{fmt_cur(summary.get('cash_collected', 0))} / {fmt_cur(summary.get('card_payments', 0))} / {fmt_cur(summary.get('upi_payments', 0))}"],
    ]
    kpi_tbl = Table([[Paragraph(str(c), st_cell) for c in row] for row in kpi_rows], colWidths=[avail_w * 0.11, avail_w * 0.12, avail_w * 0.10, avail_w * 0.12, avail_w * 0.10, avail_w * 0.12, avail_w * 0.12, avail_w * 0.21])
    kpi_tbl.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#F1F5F9')),
        ('BACKGROUND', (2, 0), (2, -1), colors.HexColor('#F1F5F9')),
        ('BACKGROUND', (4, 0), (4, -1), colors.HexColor('#F1F5F9')),
        ('BACKGROUND', (6, 0), (6, -1), colors.HexColor('#F1F5F9')),
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#CBD5E1')),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
    ]))
    elements.append(kpi_tbl)
    elements.append(Spacer(1, 6))

    if report_type == 'complete_sales':
        if money_flow and money_flow.get('cash_management'):
            cm = money_flow['cash_management']
            elements.append(Paragraph('Cash Management Overview', st_sec))
            cm_rows = [[
                fmt_cur(cm.get('opening_balance')),
                fmt_cur(cm.get('cash_sales')),
                fmt_cur(cm.get('cash_in')),
                fmt_cur(cm.get('cash_out')),
                fmt_cur(cm.get('cash_refunds')),
                fmt_cur(cm.get('expected_closing')),
                fmt_cur(cm.get('actual_closing')) if cm.get('actual_closing') is not None else 'Open',
                fmt_cur(cm.get('cash_difference')) if cm.get('cash_difference') is not None else '-',
            ]]
            elements.append(make_table(
                ['Opening Cash', 'Cash Sales', 'Cash In', 'Cash Out', 'Cash Refunds', 'Expected Closing', 'Actual Closing', 'Difference'],
                cm_rows,
                [0.125] * 8,
                ['r'] * 8,
            ))
            elements.append(Spacer(1, 6))

        elements.append(Paragraph('Date-Wise Sales Summary', st_sec))
        _append_date_wise_pdf(elements, payload.get('date_wise', []), make_table, fmt_cur, fmt_num)
        elements.append(Spacer(1, 8))
        elements.append(Paragraph('Order-Wise Sales Details', st_sec))
        _append_order_wise_pdf(elements, payload.get('orders', []), make_table, fmt_cur, fmt_num)

    elif report_type == 'date_wise':
        _append_date_wise_pdf(elements, payload.get('date_wise', []), make_table, fmt_cur, fmt_num)

    elif report_type == 'order_wise':
        _append_order_wise_pdf(elements, payload.get('orders', []), make_table, fmt_cur, fmt_num)

    elif report_type == 'product_wise':
        rows = payload.get('product_wise', [])
        body = [[
            x['product_name'], x['category_name'], fmt_num(x['orders_count']),
            fmt_num(x['sold_qty']), fmt_num(x['refunded_qty']), fmt_num(x['net_qty']),
            fmt_cur(x['avg_price']), fmt_cur(x['gross_amount']), fmt_cur(x['discount_amount']),
            fmt_cur(x['net_subtotal']), fmt_cur(x['tax_amount']), fmt_cur(x['total_amount']),
        ] for x in rows]
        tot = [
            f"TOTAL ({len(rows)})", '', '',
            fmt_num(sum(x['sold_qty'] for x in rows)),
            fmt_num(sum(x['refunded_qty'] for x in rows)),
            fmt_num(sum(x['net_qty'] for x in rows)),
            '',
            fmt_cur(sum(x['gross_amount'] for x in rows)),
            fmt_cur(sum(x['discount_amount'] for x in rows)),
            fmt_cur(sum(x['net_subtotal'] for x in rows)),
            fmt_cur(sum(x['tax_amount'] for x in rows)),
            fmt_cur(sum(x['total_amount'] for x in rows)),
        ]
        elements.append(make_table(
            ['Product', 'Category', 'Orders', 'Sold Qty', 'Ref Qty', 'Net Qty', 'Avg Price', 'Gross', 'Discount', 'Net Sub', 'Tax', 'Total'],
            body,
            [0.20, 0.12, 0.06, 0.06, 0.06, 0.06, 0.08, 0.08, 0.07, 0.07, 0.06, 0.08],
            ['l', 'l', 'r', 'r', 'r', 'r', 'r', 'r', 'r', 'r', 'r', 'r'],
            tot,
        ))

    elif report_type == 'category_wise':
        rows = payload.get('category_wise', [])
        body = [[
            x['category_name'], fmt_num(x['products_count']), fmt_num(x['net_qty']),
            fmt_cur(x['gross_amount']), fmt_cur(x['discount_amount']), fmt_cur(x['net_subtotal']),
            fmt_cur(x['tax_amount']), fmt_cur(x['total_amount']), f"{x['share_pct']:.1f}%",
        ] for x in rows]
        tot = [
            f"TOTAL ({len(rows)})", '', fmt_num(sum(x['net_qty'] for x in rows)),
            fmt_cur(sum(x['gross_amount'] for x in rows)),
            fmt_cur(sum(x['discount_amount'] for x in rows)),
            fmt_cur(sum(x['net_subtotal'] for x in rows)),
            fmt_cur(sum(x['tax_amount'] for x in rows)),
            fmt_cur(sum(x['total_amount'] for x in rows)),
            '100.0%' if rows else '0.0%',
        ]
        elements.append(make_table(
            ['Category', 'Items', 'Net Qty', 'Gross', 'Discount', 'Net Sub', 'Tax', 'Total', 'Share'],
            body,
            [0.22, 0.07, 0.08, 0.11, 0.10, 0.11, 0.10, 0.13, 0.08],
            ['l', 'r', 'r', 'r', 'r', 'r', 'r', 'r', 'r'],
            tot,
        ))

    elif report_type == 'payment_method_wise':
        rows = payload.get('payment_method_wise', [])
        body = [[
            x['method_name'], x['bucket'], fmt_num(x['tx_count']), fmt_num(x['split_count']),
            fmt_cur(x['gross_collected']), fmt_cur(x['refund_amount']), fmt_cur(x['net_collected']), f"{x['share_pct']:.1f}%",
        ] for x in rows]
        tot = [
            'TOTAL', '', fmt_num(sum(x['tx_count'] for x in rows)), fmt_num(sum(x['split_count'] for x in rows)),
            fmt_cur(sum(x['gross_collected'] for x in rows)), fmt_cur(sum(x['refund_amount'] for x in rows)),
            fmt_cur(sum(x['net_collected'] for x in rows)), '100.0%' if rows else '0.0%',
        ]
        elements.append(make_table(
            ['Payment Method', 'Type', 'Txns', 'Split', 'Gross', 'Refunds', 'Net Collected', 'Share'],
            body,
            [0.22, 0.10, 0.08, 0.08, 0.14, 0.13, 0.16, 0.09],
            ['l', 'c', 'r', 'r', 'r', 'r', 'r', 'r'],
            tot,
        ))

    elif report_type == 'refund_cancellation':
        rows = payload.get('refund_cancellation', [])
        body = [[
            x['record_type'], x['order_number'], x['receipt_number'], x['date_order'],
            x['employee_name'], x['customer_name'], x['table_label'], x['original_order_ref'],
            fmt_cur(x['total_amount']), x['payment_method'], x['reason'], x['status'],
        ] for x in rows]
        tot = [
            f"TOTAL ({len(rows)})", '', '', '', '', '', '', '',
            fmt_cur(sum(x['total_amount'] for x in rows)), '', '', '',
        ]
        elements.append(make_table(
            ['Type', 'Order #', 'Receipt #', 'Date', 'Employee', 'Customer', 'Table', 'Orig Ref', 'Value', 'Payment', 'Reason', 'Status'],
            body,
            [0.07, 0.07, 0.10, 0.10, 0.09, 0.09, 0.06, 0.09, 0.08, 0.09, 0.09, 0.07],
            ['c', 'c', 'c', 'c', 'l', 'l', 'c', 'c', 'r', 'l', 'l', 'c'],
            tot,
        ))

    elif report_type == 'pos_session':
        rows = payload.get('pos_session', [])
        body = [[
            x['session_name'], x['config_name'], x['opened_by'], x['start_at'], x['stop_at'],
            x['state'], fmt_num(x['total_orders']), fmt_cur(x['gross_sales']), fmt_cur(x['discounts']),
            fmt_cur(x['net_sales']), fmt_cur(x['tax']), fmt_cur(x['total_sales']), fmt_cur(x['payments_collected']),
        ] for x in rows]
        tot = [
            f"TOTAL ({len(rows)})", '', '', '', '', '',
            fmt_num(sum(x['total_orders'] for x in rows)),
            fmt_cur(sum(x['gross_sales'] for x in rows)),
            fmt_cur(sum(x['discounts'] for x in rows)),
            fmt_cur(sum(x['net_sales'] for x in rows)),
            fmt_cur(sum(x['tax'] for x in rows)),
            fmt_cur(sum(x['total_sales'] for x in rows)),
            fmt_cur(sum(x['payments_collected'] for x in rows)),
        ]
        elements.append(make_table(
            ['Session', 'Outlet', 'Opened By', 'Start', 'Stop', 'State', 'Orders', 'Gross', 'Disc', 'Net', 'Tax', 'Total', 'Collected'],
            body,
            [0.10, 0.10, 0.08, 0.09, 0.09, 0.06, 0.05, 0.07, 0.06, 0.07, 0.07, 0.08, 0.08],
            ['l', 'l', 'l', 'c', 'c', 'c', 'r', 'r', 'r', 'r', 'r', 'r', 'r'],
            tot,
        ))

    elif report_type == 'cash_collection':
        cc = payload.get('cash_collection', {})
        sess_rows = cc.get('sessions', [])
        body = [[
            s['session_name'], s['config_name'], s['opened_by'],
            'Shared' if s.get('drawer_restricted') else s['state'].title(),
            fmt_cur(s['opening_balance']), fmt_cur(s['cash_sales']),
            fmt_cur(s['cash_in']), fmt_cur(s['cash_out']),
            fmt_cur(s['cash_refunds']), fmt_cur(s['expected_closing']),
            fmt_cur(s['actual_closing']) if s['actual_closing'] is not None else 'Open',
            fmt_cur(s['cash_difference']),
        ] for s in sess_rows]
        tot = [
            'TOTAL CASH', '', '', '',
            fmt_cur(cc.get('opening_balance', 0)), fmt_cur(cc.get('cash_sales', 0)),
            fmt_cur(cc.get('cash_in', 0)), fmt_cur(cc.get('cash_out', 0)),
            fmt_cur(cc.get('cash_refunds', 0)), fmt_cur(cc.get('expected_closing', 0)),
            fmt_cur(cc.get('actual_closing')) if cc.get('actual_closing') is not None else 'Open',
            fmt_cur(cc.get('cash_difference')),
        ]
        elements.append(make_table(
            ['Session', 'Outlet', 'Opened By', 'Status', 'Opening', 'Cash Sales', 'Cash In', 'Cash Out', 'Refunds', 'Expected', 'Actual', 'Diff'],
            body,
            [0.12, 0.10, 0.09, 0.07, 0.08, 0.08, 0.07, 0.07, 0.08, 0.08, 0.08, 0.08],
            ['l', 'l', 'l', 'c', 'r', 'r', 'r', 'r', 'r', 'r', 'r', 'r'],
            tot,
        ))

    elif report_type == 'cover_analysis':
        ca = payload.get('cover_analysis', {})
        rows = ca.get('rows', [])
        ca_tot = ca.get('totals', {})
        elements.append(Paragraph(f"Cover Analysis - YTD (For Date: {ca.get('for_date_display', '')})", st_sec))
        body = [[
            x['outlet_name'],
            fmt_num(x['day_covers']), fmt_cur(x['day_sales']), fmt_cur(x['day_apc']),
            fmt_num(x['month_covers']), fmt_cur(x['month_sales']), fmt_cur(x['month_apc']),
            fmt_num(x['year_covers']), fmt_cur(x['year_sales']), fmt_cur(x['year_apc']),
        ] for x in rows]
        tot = [
            'Total',
            fmt_num(ca_tot.get('day_covers', 0)), fmt_cur(ca_tot.get('day_sales', 0)), fmt_cur(ca_tot.get('day_apc', 0)),
            fmt_num(ca_tot.get('month_covers', 0)), fmt_cur(ca_tot.get('month_sales', 0)), fmt_cur(ca_tot.get('month_apc', 0)),
            fmt_num(ca_tot.get('year_covers', 0)), fmt_cur(ca_tot.get('year_sales', 0)), fmt_cur(ca_tot.get('year_apc', 0)),
        ]
        elements.append(make_table(
            ['Outlet', 'Day Covers', 'Day Sales', 'Day APC', 'Month Covers', 'Month Sales', 'Month APC', 'Year Covers', 'Year Sales', 'Year APC'],
            body,
            [0.16, 0.08, 0.10, 0.09, 0.09, 0.11, 0.09, 0.09, 0.11, 0.08],
            ['l', 'r', 'r', 'r', 'r', 'r', 'r', 'r', 'r', 'r'],
            tot,
        ))

    elif report_type == 'cashier_wise':
        rows = payload.get('cashier_wise', [])
        body = [[
            x['cashier_name'], x['outlet_name'], fmt_num(x['total_orders']), fmt_num(x['covers']),
            fmt_cur(x['gross_sales']), fmt_cur(x['discounts']), fmt_cur(x['net_sales']), fmt_cur(x['tax']),
            fmt_cur(x['total_sales']), fmt_cur(x['cash']), fmt_cur(x['card']), fmt_cur(x['upi']),
            fmt_cur(x['other']), fmt_cur(x['total_collected']),
        ] for x in rows]
        tot = [
            f"TOTAL ({len(rows)})", '', fmt_num(sum(x['total_orders'] for x in rows)), fmt_num(sum(x['covers'] for x in rows)),
            fmt_cur(sum(x['gross_sales'] for x in rows)), fmt_cur(sum(x['discounts'] for x in rows)),
            fmt_cur(sum(x['net_sales'] for x in rows)), fmt_cur(sum(x['tax'] for x in rows)),
            fmt_cur(sum(x['total_sales'] for x in rows)), fmt_cur(sum(x['cash'] for x in rows)),
            fmt_cur(sum(x['card'] for x in rows)), fmt_cur(sum(x['upi'] for x in rows)),
            fmt_cur(sum(x['other'] for x in rows)), fmt_cur(sum(x['total_collected'] for x in rows)),
        ]
        elements.append(make_table(
            ['Cashier', 'Outlet', 'Ord', 'Cov', 'Gross', 'Disc', 'Net', 'Tax', 'Total', 'Cash', 'Card', 'UPI', 'Other', 'Collected'],
            body,
            [0.10, 0.10, 0.04, 0.04, 0.07, 0.06, 0.07, 0.06, 0.08, 0.08, 0.07, 0.08, 0.07, 0.08],
            ['l', 'l', 'r', 'r', 'r', 'r', 'r', 'r', 'r', 'r', 'r', 'r', 'r', 'r'],
            tot,
        ))

    elif report_type == 'nc_summary':
        rows = payload.get('nc_summary', [])
        body = [[
            x['order_number'], x['bill_number'], x['date_order'], x['outlet_name'],
            x['table_label'], x['cashier_name'], x['customer_name'], fmt_cur(x['nc_amount']),
            x['nc_reason'], x['items_summary'],
        ] for x in rows]
        tot = [f"TOTAL ({len(rows)})", '', '', '', '', '', '', fmt_cur(sum(x['nc_amount'] for x in rows)), '', '']
        elements.append(make_table(
            ['Order #', 'Bill #', 'Date', 'Outlet', 'Table', 'Cashier', 'Customer', 'Waived', 'NC Reason', 'Items'],
            body,
            [0.07, 0.09, 0.11, 0.10, 0.07, 0.09, 0.09, 0.08, 0.13, 0.17],
            ['c', 'c', 'c', 'l', 'c', 'l', 'l', 'r', 'l', 'l'],
            tot,
        ))

    elif report_type == 'pending_kot_check':
        rows = payload.get('pending_kot_check', [])
        body = [[
            x['pending_type'], x['outlet_name'], x['order_number'], x['table_label'],
            x['kot_numbers'], x['kitchen_state'], x['employee_name'], x['date_order'],
            fmt_cur(x['total_amount']), fmt_cur(x['amount_paid']), fmt_cur(x['pending_amount']), x['items_summary'],
        ] for x in rows]
        tot = [
            f"TOTAL ({len(rows)})", '', '', '', '', '', '', '',
            fmt_cur(sum(x['total_amount'] for x in rows)),
            fmt_cur(sum(x['amount_paid'] for x in rows)),
            fmt_cur(sum(x['pending_amount'] for x in rows)),
            '',
        ]
        elements.append(make_table(
            ['Type', 'Outlet', 'Order #', 'Table', 'KOT', 'Kitchen', 'Cashier', 'Date', 'Total', 'Paid', 'Pending', 'Items'],
            body,
            [0.09, 0.09, 0.06, 0.06, 0.06, 0.07, 0.08, 0.10, 0.07, 0.07, 0.07, 0.18],
            ['c', 'l', 'c', 'c', 'c', 'c', 'l', 'c', 'r', 'r', 'r', 'l'],
            tot,
        ))

    def _draw_page_footer(canvas, doc_obj):
        canvas.saveState()
        canvas.setFont(font_reg, 7.5)
        canvas.setFillColor(colors.HexColor('#64748B'))
        canvas.drawRightString(doc_obj.pagesize[0] - 10 * mm, 7 * mm, f"Page {doc_obj.page}")
        canvas.drawString(10 * mm, 7 * mm, f"{meta.get('company_name', '')} — Sale Details")
        canvas.restoreState()

    doc.build(elements, onFirstPage=_draw_page_footer, onLaterPages=_draw_page_footer)
    data = buffer.getvalue()
    buffer.close()
    return data


def _append_date_wise_pdf(elements, rows, make_table, fmt_cur, fmt_num):
    body = [[
        x['date'], fmt_num(x['total_orders']), fmt_num(x['completed']), fmt_num(x['cancelled']), fmt_num(x['refunded']),
        fmt_cur(x['gross_sales']), fmt_cur(x['discounts']), fmt_cur(x['net_sales']), fmt_cur(x['tax']),
        fmt_cur(x['total_sales']), fmt_cur(x['collected']), fmt_cur(x['cash']), fmt_cur(x['card']), fmt_cur(x['upi']),
    ] for x in rows]
    tot = [
        f"TOTAL ({len(rows)})",
        fmt_num(sum(x['total_orders'] for x in rows)),
        fmt_num(sum(x['completed'] for x in rows)),
        fmt_num(sum(x['cancelled'] for x in rows)),
        fmt_num(sum(x['refunded'] for x in rows)),
        fmt_cur(sum(x['gross_sales'] for x in rows)),
        fmt_cur(sum(x['discounts'] for x in rows)),
        fmt_cur(sum(x['net_sales'] for x in rows)),
        fmt_cur(sum(x['tax'] for x in rows)),
        fmt_cur(sum(x['total_sales'] for x in rows)),
        fmt_cur(sum(x['collected'] for x in rows)),
        fmt_cur(sum(x['cash'] for x in rows)),
        fmt_cur(sum(x['card'] for x in rows)),
        fmt_cur(sum(x['upi'] for x in rows)),
    ]
    elements.append(make_table(
        ['Date', 'Ord', 'Done', 'Canc', 'Ref', 'Gross', 'Disc', 'Net', 'Tax', 'Total', 'Collected', 'Cash', 'Card', 'UPI'],
        body,
        [0.08, 0.04, 0.04, 0.04, 0.04, 0.08, 0.07, 0.08, 0.07, 0.09, 0.09, 0.09, 0.09, 0.10],
        ['c', 'r', 'r', 'r', 'r', 'r', 'r', 'r', 'r', 'r', 'r', 'r', 'r', 'r'],
        tot,
    ))


def _append_order_wise_pdf(elements, rows, make_table, fmt_cur, fmt_num):
    non_cancel = [x for x in rows if x.get('status_code') != 'cancel']
    body = [[
        x['order_number'], x['receipt_number'], x['date_order_display'], x['employee_name'],
        x['customer_name'], f"{x['table_label']} ({x['floor_name']})" if x['floor_name'] != '-' else x['table_label'],
        x['order_type_label'], fmt_num(x['total_qty']), fmt_cur(x['subtotal']),
        fmt_cur(x['discount']), fmt_cur(x['tax']), fmt_cur(x['total_amount']),
        fmt_cur(x['amount_paid']), x['payment_methods_label'], x['status_label'],
    ] for x in rows]
    tot = [
        f"TOTAL ({len(rows)})", '', '', '', '', '', '',
        fmt_num(sum(x['total_qty'] for x in non_cancel)),
        fmt_cur(sum(x['subtotal'] for x in non_cancel)),
        fmt_cur(sum(x['discount'] for x in non_cancel)),
        fmt_cur(sum(x['tax'] for x in non_cancel)),
        fmt_cur(sum(x['total_amount'] for x in non_cancel)),
        fmt_cur(sum(x['amount_paid'] for x in non_cancel)),
        '', '',
    ]
    elements.append(make_table(
        ['Order #', 'Receipt', 'Date/Time', 'Cashier', 'Customer', 'Table', 'Type', 'Qty', 'Sub', 'Disc', 'Tax', 'Total', 'Paid', 'Payment', 'Status'],
        body,
        [0.055, 0.085, 0.095, 0.07, 0.075, 0.075, 0.055, 0.035, 0.06, 0.055, 0.055, 0.065, 0.065, 0.10, 0.06],
        ['c', 'c', 'c', 'l', 'l', 'c', 'c', 'r', 'r', 'r', 'r', 'r', 'r', 'l', 'c'],
        tot,
    ))
