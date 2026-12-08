# -*- coding: utf-8 -*-
import json
from datetime import datetime
from werkzeug.exceptions import Forbidden

from odoo import http
from odoo.http import content_disposition, request

from ..report.xlsx_exporter import generate_sale_details_xlsx
from ..report.pdf_exporter import generate_sale_details_pdf


class PosSaleDetailsController(http.Controller):

    @http.route('/sale_details/filter_options', type='jsonrpc', auth='user')
    def get_filter_options(self):
        return request.env['pos.sale.details.service'].get_filter_options()

    @http.route('/sale_details/dashboard_data', type='jsonrpc', auth='user')
    def get_dashboard_data(self, filters=None, page=1, page_size=25, sort_by='date_order_iso', sort_dir='desc'):
        return request.env['pos.sale.details.service'].get_dashboard_data(
            filters=filters or {},
            page=page,
            page_size=page_size,
            sort_by=sort_by,
            sort_dir=sort_dir,
        )

    @http.route('/sale_details/order_details', type='jsonrpc', auth='user')
    def get_order_details(self, order_id):
        return request.env['pos.sale.details.service'].get_order_details(order_id)

    @http.route('/sale_details/export/xlsx', type='http', auth='user')
    def export_xlsx(self, report_type='complete_sales', filters='{}', **kwargs):
        try:
            parsed_filters = json.loads(filters or '{}')
        except Exception:
            parsed_filters = {}

        payload = request.env['pos.sale.details.service'].get_report_payload(report_type, parsed_filters)
        if payload.get('error'):
            raise Forbidden(payload['error'])

        xlsx_bytes = generate_sale_details_xlsx(payload)
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        filename = f"Sale_Details_{report_type}_{ts}.xlsx"
        return request.make_response(
            xlsx_bytes,
            headers=[
                ('Content-Type', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
                ('Content-Disposition', content_disposition(filename)),
            ],
        )

    @http.route('/sale_details/export/pdf', type='http', auth='user')
    def export_pdf(self, report_type='complete_sales', filters='{}', **kwargs):
        try:
            parsed_filters = json.loads(filters or '{}')
        except Exception:
            parsed_filters = {}

        payload = request.env['pos.sale.details.service'].get_report_payload(report_type, parsed_filters)
        if payload.get('error'):
            raise Forbidden(payload['error'])

        pdf_bytes = generate_sale_details_pdf(payload)
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        filename = f"Sale_Details_{report_type}_{ts}.pdf"
        return request.make_response(
            pdf_bytes,
            headers=[
                ('Content-Type', 'application/pdf'),
                ('Content-Disposition', content_disposition(filename)),
            ],
        )
