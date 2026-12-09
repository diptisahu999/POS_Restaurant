# -*- coding: utf-8 -*-
from collections import defaultdict
from datetime import datetime, time, timedelta
import re
import pytz

from odoo import api, fields, models, _
from odoo.exceptions import AccessError
from odoo.fields import Domain


def _safe_float(val):
    return float(val or 0.0)


def _round2(val):
    return round(float(val or 0.0), 2)


def _classify_payment_method(pm):
    """Classify a pos.payment.method record into cash, card, upi, online, or other."""
    if not pm:
        return 'other'
    if getattr(pm, 'is_cash_count', False):
        return 'cash'
    name = (pm.name or '').lower()
    if 'cash' in name:
        return 'cash'
    if 'upi' in name:
        return 'upi'
    if 'card' in name or 'credit' in name or 'debit' in name or 'visa' in name or 'master' in name:
        return 'card'
    if getattr(pm, 'is_online_payment', False) or 'online' in name or 'razorpay' in name or 'stripe' in name or 'paytm' in name or 'gpay' in name:
        return 'online'
    return 'other'


def _is_nc_payment(payment):
    if getattr(payment, 'is_nc_payment', False) or getattr(payment, 'nc_reason', False):
        return True
    pm_name = (payment.payment_method_id.name or '').lower() if payment.payment_method_id else ''
    return 'no charge' in pm_name or '(nc)' in pm_name or pm_name.strip() == 'nc' or 'complimentary' in pm_name


def _get_order_type_info(order):
    """Return (code, label) for an order's restaurant order type."""
    preset = order.preset_id
    if preset and preset.name:
        pname = preset.name.strip()
        low = pname.lower()
        if 'dine' in low:
            return ('dine_in', pname)
        if 'take' in low or 'pick' in low:
            return ('takeout', pname)
        if 'deliver' in low:
            return ('delivery', pname)
        if getattr(preset, 'is_return', False):
            return ('return', pname)
        return (f'preset_{preset.id}', pname)

    config_name = (order.config_id.name or '').lower() if order.config_id else ''
    if 'take' in config_name or 'away' in config_name:
        return ('takeout', 'Takeaway')
    if 'deliver' in config_name:
        return ('delivery', 'Delivery')
    if order.table_id or getattr(order, 'room_number', False):
        return ('dine_in', 'Dine In')
    return ('takeout', 'Counter / Takeaway')


class PosSaleDetailsService(models.AbstractModel):
    _name = 'pos.sale.details.service'
    _description = 'POS Outlet & Employee Sale Details Service'

    # ------------------------------------------------------------------
    # Permission Helpers (Single Toggle Access Control)
    # ------------------------------------------------------------------
    @api.model
    def _has_sale_details_access(self):
        return bool(
            self.env.is_superuser()
            or self.env.user.has_group('pos_employee_sale_details.group_pos_sale_details_access')
        )

    @api.model
    def _check_sale_details_access(self):
        if not self._has_sale_details_access():
            raise AccessError(_("You do not have permission to access Sale Details."))

    @api.model
    def _with_sale_details_sudo(self):
        """Enforce Sale Details access on the real user, then elevate for cross-model read-only reporting.

        Allows non-POS users (e.g. accountants with only Sale Details access) to query POS
        sales/payment/session summaries while preserving allowed companies, timezone, and user name.
        """
        self._check_sale_details_access()
        real_user = self.env.user
        tz_name = (
            self.env.context.get('tz')
            or real_user.tz
            or self.env.company.partner_id.tz
            or 'Asia/Kolkata'
        )
        return self.with_context(
            allowed_company_ids=self.env.companies.ids,
            tz=tz_name,
            sd_real_user_name=real_user.name,
        ).sudo()

    @api.model
    def _get_effective_user_name(self):
        return self.env.context.get('sd_real_user_name') or self.env.user.name

    @api.model
    def _is_restricted_to_own_orders(self):
        return False

    @api.model
    def _can_view_all_employees(self):
        return self._has_sale_details_access()

    @api.model
    def _can_view_financial_details(self):
        return self._has_sale_details_access()

    @api.model
    def _get_user_tz(self):
        tz_name = (
            self.env.context.get('tz')
            or self.env.user.tz
            or self.env.company.partner_id.tz
            or 'Asia/Kolkata'
        )
        try:
            return pytz.timezone(tz_name)
        except Exception:
            return pytz.timezone('Asia/Kolkata')

    @api.model
    def _to_local_dt_str(self, dt_val, fmt='%d-%m-%Y %I:%M %p'):
        if not dt_val:
            return '-'
        user_tz = self._get_user_tz()
        utc_dt = pytz.utc.localize(dt_val) if dt_val.tzinfo is None else dt_val
        return utc_dt.astimezone(user_tz).strftime(fmt)

    @api.model
    def _to_local_date_str(self, dt_val):
        return self._to_local_dt_str(dt_val, fmt='%Y-%m-%d')

    # ------------------------------------------------------------------
    # Date Range & Filter Parsing
    # ------------------------------------------------------------------
    @api.model
    def _resolve_date_range(self, filters):
        user_tz = self._get_user_tz()
        now_local = datetime.now(user_tz)
        today = now_local.date()
        preset = (filters or {}).get('date_preset') or 'this_month'

        s_local = None
        e_local = None

        if preset == 'today':
            s_local = user_tz.localize(datetime.combine(today, time.min))
            e_local = user_tz.localize(datetime.combine(today, time.max))
        elif preset == 'yesterday':
            yest = today - timedelta(days=1)
            s_local = user_tz.localize(datetime.combine(yest, time.min))
            e_local = user_tz.localize(datetime.combine(yest, time.max))
        elif preset == 'this_week':
            start_week = today - timedelta(days=today.weekday())
            s_local = user_tz.localize(datetime.combine(start_week, time.min))
            e_local = user_tz.localize(datetime.combine(today, time.max))
        elif preset == 'this_month':
            start_month = today.replace(day=1)
            s_local = user_tz.localize(datetime.combine(start_month, time.min))
            e_local = user_tz.localize(datetime.combine(today, time.max))
        elif preset == 'last_month':
            first_this = today.replace(day=1)
            last_prev = first_this - timedelta(days=1)
            first_prev = last_prev.replace(day=1)
            s_local = user_tz.localize(datetime.combine(first_prev, time.min))
            e_local = user_tz.localize(datetime.combine(last_prev, time.max))
        elif preset == 'custom':
            raw_from = (filters or {}).get('date_from')
            raw_to = (filters or {}).get('date_to')
            if raw_from:
                try:
                    d_from = datetime.strptime(str(raw_from)[:10], '%Y-%m-%d').date()
                    s_local = user_tz.localize(datetime.combine(d_from, time.min))
                except Exception:
                    s_local = None
            if raw_to:
                try:
                    d_to = datetime.strptime(str(raw_to)[:10], '%Y-%m-%d').date()
                    e_local = user_tz.localize(datetime.combine(d_to, time.max))
                except Exception:
                    e_local = None
        elif preset == 'all':
            return None, None, None, None

        s_utc = s_local.astimezone(pytz.utc).replace(tzinfo=None) if s_local else None
        e_utc = e_local.astimezone(pytz.utc).replace(tzinfo=None) if e_local else None
        return s_utc, e_utc, s_local, e_local

    @api.model
    def _build_base_employee_domain(self, filters):
        """Enforce own-order restriction only if user is restricted; otherwise outlet-based access."""
        if self._is_restricted_to_own_orders():
            uid = self.env.user.id
            return Domain([
                '|',
                ('employee_id.user_id', '=', uid),
                '&', ('employee_id', '=', False), ('user_id', '=', uid),
            ])

        emp_filter = (filters or {}).get('employee_filter')
        if emp_filter and emp_filter != 'all':
            emp_filter = str(emp_filter)
            if emp_filter.startswith('emp_'):
                emp_id = int(emp_filter.split('_', 1)[1])
                emp = self.env['hr.employee'].sudo().browse(emp_id)
                if emp.exists() and emp.user_id:
                    return Domain([
                        '|',
                        ('employee_id', '=', emp_id),
                        '&', ('employee_id', '=', False), ('user_id', '=', emp.user_id.id),
                    ])
                return Domain([('employee_id', '=', emp_id)])
            if emp_filter.startswith('user_'):
                uid = int(emp_filter.split('_', 1)[1])
                return Domain([
                    '|',
                    ('employee_id.user_id', '=', uid),
                    '&', ('employee_id', '=', False), ('user_id', '=', uid),
                ])
        return Domain.TRUE

    @api.model
    def _get_filtered_orders(self, filters):
        filters = filters or {}
        domain = self._build_base_employee_domain(filters)
        domain &= Domain([('company_id', 'in', self.env.companies.ids)])

        # POS Outlet (Primary dimension)
        if filters.get('config_id'):
            try:
                domain &= Domain([('config_id', '=', int(filters['config_id']))])
            except (ValueError, TypeError):
                pass

        # Date range
        s_utc, e_utc, _s_loc, _e_loc = self._resolve_date_range(filters)
        if s_utc:
            domain &= Domain([('date_order', '>=', fields.Datetime.to_string(s_utc))])
        if e_utc:
            domain &= Domain([('date_order', '<=', fields.Datetime.to_string(e_utc))])

        # POS Session
        if filters.get('session_id'):
            try:
                domain &= Domain([('session_id', '=', int(filters['session_id']))])
            except (ValueError, TypeError):
                pass

        # Table & Floor
        if filters.get('table_id'):
            try:
                domain &= Domain([('table_id', '=', int(filters['table_id']))])
            except (ValueError, TypeError):
                pass
        if filters.get('floor_id'):
            try:
                domain &= Domain([('table_id.floor_id', '=', int(filters['floor_id']))])
            except (ValueError, TypeError):
                pass

        # Payment Method
        if filters.get('payment_method_id'):
            try:
                domain &= Domain([('payment_ids.payment_method_id', '=', int(filters['payment_method_id']))])
            except (ValueError, TypeError):
                pass

        # Category
        if filters.get('category_id'):
            try:
                cat_id = int(filters['category_id'])
                cat_ids = self.env['pos.category'].search([('id', 'child_of', [cat_id])]).ids
                if cat_ids:
                    domain &= Domain([
                        '|',
                        ('lines.product_id.pos_categ_ids', 'in', cat_ids),
                        ('lines.product_id.product_tmpl_id.pos_categ_ids', 'in', cat_ids),
                    ])
            except (ValueError, TypeError):
                pass

        # Product
        if filters.get('product_id'):
            try:
                domain &= Domain([('lines.product_id', '=', int(filters['product_id']))])
            except (ValueError, TypeError):
                pass
        if filters.get('product_name'):
            pname = str(filters['product_name']).strip()
            if pname:
                domain &= Domain([
                    '|',
                    ('lines.full_product_name', 'ilike', pname),
                    ('lines.product_id.name', 'ilike', pname),
                ])

        # Order Number
        if filters.get('order_number'):
            onum = str(filters['order_number']).strip().lstrip('#')
            if onum:
                domain &= Domain([
                    '|', '|',
                    ('tracking_number', 'ilike', onum),
                    ('pos_reference', 'ilike', onum),
                    ('name', 'ilike', onum),
                ])

        # Receipt Number
        if filters.get('receipt_number'):
            rnum = str(filters['receipt_number']).strip()
            if rnum:
                domain &= Domain([
                    '|',
                    ('pos_reference', 'ilike', rnum),
                    ('name', 'ilike', rnum),
                ])

        # Customer Name
        if filters.get('customer_name'):
            cname = str(filters['customer_name']).strip()
            if cname:
                cust_dom = Domain([
                    '|', '|',
                    ('partner_id.name', 'ilike', cname),
                    ('partner_id.phone', 'ilike', cname),
                    ('mobile', 'ilike', cname),
                ])
                if 'guest_name' in self.env['pos.order']._fields:
                    cust_dom = cust_dom | Domain([('guest_name', 'ilike', cname)])
                domain &= cust_dom

        orders = self.env['pos.order'].search(domain, order='date_order desc, id desc')

        order_type_filter = (filters.get('order_type') or '').strip()
        order_status_filter = (filters.get('order_status') or '').strip()
        if order_status_filter == 'cancelled':
            order_status_filter = 'cancel'
        payment_status_filter = (filters.get('payment_status') or '').strip()
        refund_status_filter = (filters.get('refund_status') or '').strip()
        search_q = (filters.get('search') or '').strip().lower()

        if not any([order_type_filter, order_status_filter, payment_status_filter, refund_status_filter, search_q]):
            return orders

        filtered_ids = []
        for o in orders:
            info = self._extract_order_summary_row(o)
            if order_type_filter and order_type_filter != 'all':
                if info['order_type_code'] != order_type_filter:
                    continue
            if order_status_filter and order_status_filter != 'all':
                if info['status_code'] != order_status_filter:
                    continue
            if payment_status_filter and payment_status_filter != 'all':
                if info['payment_status_code'] != payment_status_filter:
                    continue
            if refund_status_filter and refund_status_filter != 'all':
                if refund_status_filter == 'regular_only' and (info['is_refund'] or info['has_refund']):
                    continue
                if refund_status_filter == 'refund_only' and not info['is_refund']:
                    continue
                if refund_status_filter == 'has_refunds' and not (info['is_refund'] or info['has_refund']):
                    continue
            if search_q:
                haystack = ' '.join([
                    info['order_number'],
                    info['receipt_number'],
                    info['bill_number'],
                    info['config_name'],
                    info['employee_name'],
                    info['customer_name'],
                    info['table_label'],
                    info['floor_name'],
                    info['order_type_label'],
                    info['payment_methods_label'],
                    info['status_label'],
                    info['session_name'],
                    info['product_names_search'],
                ]).lower()
                if search_q not in haystack:
                    continue
            filtered_ids.append(o.id)

        return self.env['pos.order'].browse(filtered_ids)

    # ------------------------------------------------------------------
    # Accurate Order & Line Calculation Helpers
    # ------------------------------------------------------------------
    @api.model
    def _is_order_refund(self, order):
        if order.is_refund:
            return True
        if getattr(order, 'refunded_order_id', False):
            return True
        if order.preset_id and getattr(order.preset_id, 'is_return', False):
            return True
        if order.amount_total < -0.001:
            return True
        return any(bool(l.refunded_orderline_id) for l in order.lines)

    @api.model
    def _get_order_number_str(self, order):
        num = order.tracking_number or (str(order.sequence_number) if order.sequence_number else '')
        if not num and order.pos_reference:
            parts = order.pos_reference.split('-')
            num = parts[-1] if len(parts) > 1 else order.pos_reference
        if not num:
            num = str(order.name or order.id)
        num = re.sub(r'^#+', '', str(num).strip())
        return f"#{num}" if num else f"#{order.id}"

    @api.model
    def _get_receipt_and_bill_number(self, order):
        receipt_no = order.pos_reference or (order.name if order.name and order.name != '/' else f"Order #{order.id}")
        if hasattr(order, '_get_bill_number_formatted'):
            try:
                bill_no = order._get_bill_number_formatted()
            except Exception:
                bill_no = order.name if (order.name and order.name != '/') else receipt_no
        else:
            bill_no = order.name if (order.name and order.name != '/') else receipt_no
        return receipt_no, bill_no

    @api.model
    def _get_employee_display_name(self, order):
        if getattr(order, 'employee_id', False) and order.employee_id:
            return order.employee_id.name
        if getattr(order, 'cashier', False) and order.cashier:
            return order.cashier
        return order.user_id.name if order.user_id else '-'

    @api.model
    def _get_table_and_floor(self, order):
        if getattr(order, 'room_number', False):
            return f"Room {order.room_number}", 'In-Room Dining'
        if order.table_id:
            tbl = order.table_id
            tnum = tbl.table_number if getattr(tbl, 'table_number', False) not in (False, None, 0) else False
            t_label = f"Table {tnum}" if tnum else (tbl.display_name or f"Table #{tbl.id}")
            f_label = tbl.floor_id.name if tbl.floor_id else '-'
            return t_label, f_label
        if getattr(order, 'table_stand_number', False):
            return f"Table {order.table_stand_number}", '-'
        return '-', '-'

    @api.model
    def _get_customer_info(self, order):
        if order.partner_id:
            phone = order.partner_id.phone or order.mobile or ''
            return {
                'name': order.partner_id.name,
                'phone': phone,
                'email': order.partner_id.email or order.email or '',
            }
        guest_name = getattr(order, 'guest_name', False) or ''
        guest_phone = getattr(order, 'guest_phone', False) or order.mobile or ''
        if guest_name:
            return {
                'name': guest_name,
                'phone': guest_phone,
                'email': order.email or '',
            }
        return {
            'name': 'Walk-in Customer',
            'phone': order.mobile or '',
            'email': order.email or '',
        }

    @api.model
    def _compute_line_breakdown(self, order):
        is_refund = self._is_order_refund(order)
        disc_prod_id = (
            order.config_id.discount_product_id.id
            if (order.config_id and order.config_id.module_pos_discount and order.config_id.discount_product_id)
            else None
        )

        item_lines = []
        gross_excl = 0.0
        gross_incl = 0.0
        discount_excl = 0.0
        discount_incl = 0.0
        item_count = 0
        total_qty = 0.0

        for line in order.lines:
            is_global_disc = bool(
                (disc_prod_id and line.product_id.id == disc_prod_id)
                or (not is_refund and line.price_unit < 0)
            )
            qty_abs = abs(_safe_float(line.qty))
            sub_excl_abs = abs(_safe_float(line.price_subtotal))
            sub_incl_abs = abs(_safe_float(line.price_subtotal_incl))

            if is_global_disc:
                discount_excl += sub_excl_abs
                discount_incl += sub_incl_abs
                item_lines.append({
                    'id': line.id,
                    'is_discount_line': True,
                    'product_id': line.product_id.id if line.product_id else False,
                    'product_name': line.full_product_name or (line.product_id.display_name if line.product_id else 'Global Discount'),
                    'category_name': 'Discount',
                    'qty': _round2(line.qty),
                    'unit_price': _round2(line.price_unit),
                    'discount_pct': _round2(line.discount),
                    'discount_amount': _round2(sub_incl_abs),
                    'tax_amount': _round2(-(sub_incl_abs - sub_excl_abs)),
                    'subtotal': _round2(-sub_excl_abs),
                    'total': _round2(-sub_incl_abs),
                    'customer_note': line.customer_note or '',
                })
                continue

            disc_pct = _safe_float(line.discount)
            if 0.0 < disc_pct < 100.0:
                line_gross_excl = sub_excl_abs / (1.0 - disc_pct / 100.0)
                line_gross_incl = sub_incl_abs / (1.0 - disc_pct / 100.0)
            elif disc_pct >= 100.0:
                tax_res = line.tax_ids_after_fiscal_position.sudo().compute_all(
                    line.price_unit,
                    order.currency_id,
                    qty_abs,
                    product=line.product_id,
                    partner=order.partner_id or False,
                )
                line_gross_excl = _safe_float(tax_res.get('total_excluded'))
                line_gross_incl = _safe_float(tax_res.get('total_included'))
            else:
                line_gross_excl = sub_excl_abs
                line_gross_incl = sub_incl_abs

            line_disc_excl = max(0.0, line_gross_excl - sub_excl_abs)
            line_disc_incl = max(0.0, line_gross_incl - sub_incl_abs)
            line_tax_abs = max(0.0, sub_incl_abs - sub_excl_abs)

            sign = -1.0 if (is_refund or line.qty < 0) else 1.0
            if sign > 0:
                gross_excl += line_gross_excl
                gross_incl += line_gross_incl
                discount_excl += line_disc_excl
                discount_incl += line_disc_incl

            item_count += 1
            total_qty += (qty_abs * sign)

            prod = line.product_id
            cat_rec = (
                (prod.pos_categ_ids[:1] if prod and prod.pos_categ_ids else False)
                or (prod.product_tmpl_id.pos_categ_ids[:1] if prod and prod.product_tmpl_id and prod.product_tmpl_id.pos_categ_ids else False)
            )
            cat_id = cat_rec.id if cat_rec else 0
            cat_name = cat_rec.name if cat_rec else (prod.categ_id.name if prod and prod.categ_id else 'Uncategorized')

            item_lines.append({
                'id': line.id,
                'is_discount_line': False,
                'product_id': prod.id if prod else False,
                'product_name': line.full_product_name or (prod.display_name if prod else 'Item'),
                'category_id': cat_id,
                'category_name': cat_name,
                'qty': _round2(qty_abs * sign),
                'qty_abs': _round2(qty_abs),
                'unit_price': _round2(line.price_unit),
                'discount_pct': _round2(disc_pct),
                'discount_amount': _round2(line_disc_excl),
                'discount_amount_incl': _round2(line_disc_incl),
                'tax_amount': _round2(line_tax_abs * sign),
                'subtotal': _round2(sub_excl_abs * sign),
                'total': _round2(sub_incl_abs * sign),
                'gross_excl': _round2(line_gross_excl * sign),
                'gross_incl': _round2(line_gross_incl * sign),
                'customer_note': line.customer_note or '',
            })

        return {
            'lines': item_lines,
            'item_count': item_count,
            'total_qty': _round2(total_qty),
            'gross_excl': _round2(gross_excl),
            'gross_incl': _round2(gross_incl),
            'discount_excl': _round2(discount_excl),
            'discount_incl': _round2(discount_incl),
        }

    @api.model
    def _extract_order_summary_row(self, order):
        is_refund = self._is_order_refund(order)
        has_refund = bool(getattr(order, 'refund_orders_count', 0) > 0)
        line_info = self._compute_line_breakdown(order)
        receipt_no, bill_no = self._get_receipt_and_bill_number(order)
        table_label, floor_name = self._get_table_and_floor(order)
        cust = self._get_customer_info(order)
        ot_code, ot_label = _get_order_type_info(order)

        if order.state == 'cancel':
            status_code = 'cancel'
            status_label = 'Cancelled'
            status_badge = 'danger'
        elif is_refund:
            status_code = 'refunded'
            status_label = 'Refunded'
            status_badge = 'warning'
        elif order.state == 'done':
            status_code = 'completed'
            status_label = 'Posted'
            status_badge = 'success'
        elif order.state == 'paid':
            status_code = 'completed'
            status_label = 'Completed'
            status_badge = 'success'
        else:
            status_code = 'draft'
            status_label = 'Open / Draft'
            status_badge = 'info'

        pm_totals = defaultdict(float)
        pm_buckets = {'cash': 0.0, 'card': 0.0, 'upi': 0.0, 'online': 0.0, 'other': 0.0}
        gross_collected = 0.0
        has_nc_pay = bool(getattr(order, 'nc_reason', False))
        nc_amount = 0.0
        for p in order.payment_ids:
            pm_name = p.payment_method_id.name if p.payment_method_id else 'Other'
            amt = _safe_float(p.amount)
            pm_totals[pm_name] += amt
            bucket = _classify_payment_method(p.payment_method_id)
            pm_buckets[bucket] += amt
            gross_collected += amt
            if _is_nc_payment(p):
                has_nc_pay = True
                nc_amount += amt

        if order.state == 'cancel':
            amount_paid = 0.0
            outstanding = 0.0
            payment_status_code = 'cancelled'
            payment_status_label = 'Cancelled'
            payment_methods_label = '-'
        else:
            amount_paid = _round2(gross_collected) if order.payment_ids else _round2(order.amount_paid)
            if is_refund:
                outstanding = _round2(max(0.0, abs(order.amount_total) - abs(amount_paid)))
                payment_status_code = 'refunded'
                payment_status_label = 'Refunded'
            else:
                outstanding = _round2(max(0.0, order.amount_total - amount_paid))
                if outstanding <= 0.01 and (amount_paid > 0 or abs(order.amount_total) <= 0.01):
                    payment_status_code = 'paid'
                    payment_status_label = 'Paid'
                elif amount_paid > 0.01:
                    payment_status_code = 'partial'
                    payment_status_label = 'Partial'
                else:
                    payment_status_code = 'unpaid'
                    payment_status_label = 'Unpaid'

            non_zero_parts = [f"{k} ({_round2(v):,.2f})" for k, v in pm_totals.items() if abs(v) > 0.001]
            if len(pm_totals) > 1 and len(non_zero_parts) > 1:
                payment_methods_label = ' + '.join(non_zero_parts)
            elif pm_totals:
                payment_methods_label = ', '.join(pm_totals.keys())
            else:
                payment_methods_label = 'Unpaid' if order.state == 'draft' else '-'

        subtotal_excl = _round2(order.amount_total - order.amount_tax)
        tax_amt = _round2(order.amount_tax)
        total_amt = _round2(order.amount_total)
        covers = int(getattr(order, 'customer_count', 0) or 0)
        if not covers and order.state in ('paid', 'done') and not is_refund:
            covers = 1  # fallback 1 cover when table guests wasn't explicitly set? Wait: keep raw customer_count for exact Cover Analysis!
        raw_covers = int(getattr(order, 'customer_count', 0) or 0)

        items_preview = ', '.join(
            f"{int(l['qty']) if float(l['qty']).is_integer() else l['qty']}x {l['product_name']}"
            for l in line_info['lines'] if not l.get('is_discount_line')
        )

        return {
            'id': order.id,
            'order_number': self._get_order_number_str(order),
            'receipt_number': receipt_no,
            'bill_number': bill_no,
            'date_order_iso': fields.Datetime.to_string(order.date_order) if order.date_order else '',
            'date_order_display': self._to_local_dt_str(order.date_order),
            'date_only': self._to_local_date_str(order.date_order),
            'employee_name': self._get_employee_display_name(order),
            'customer_name': cust['name'],
            'customer_phone': cust['phone'],
            'table_label': table_label,
            'floor_name': floor_name,
            'order_type_code': ot_code,
            'order_type_label': ot_label,
            'covers': raw_covers,
            'item_count': line_info['item_count'],
            'total_qty': line_info['total_qty'],
            'gross_excl': line_info['gross_excl'],
            'subtotal': subtotal_excl,
            'discount': line_info['discount_excl'],
            'tax': tax_amt,
            'total_amount': total_amt,
            'amount_paid': amount_paid,
            'outstanding_amount': outstanding,
            'payment_methods_label': payment_methods_label,
            'is_split_payment': len(order.payment_ids.filtered(lambda p: not p.is_change)) > 1,
            'payment_status_code': payment_status_code,
            'payment_status_label': payment_status_label,
            'status_code': status_code,
            'status_label': status_label,
            'status_badge': status_badge,
            'state': order.state,
            'is_refund': is_refund,
            'has_refund': has_refund,
            'is_nc': has_nc_pay,
            'nc_amount': _round2(nc_amount),
            'nc_reason': getattr(order, 'nc_reason', False) or '',
            'session_id': order.session_id.id if order.session_id else False,
            'session_name': order.session_id.name if order.session_id else '-',
            'config_id': order.config_id.id if order.config_id else False,
            'config_name': order.config_id.name if order.config_id else '-',
            'kot_numbers': getattr(order, 'kot_numbers', False) or '',
            'kitchen_state': getattr(order, 'kitchen_state', False) or '',
            'is_sent_to_kitchen': bool(getattr(order, 'is_sent_to_kitchen', False)),
            'pm_buckets': {k: _round2(v) for k, v in pm_buckets.items()},
            'items_preview': items_preview or '-',
            'product_names_search': ' '.join(l['product_name'] for l in line_info['lines']),
        }

    # ------------------------------------------------------------------
    # Filter Dropdown Options
    # ------------------------------------------------------------------
    @api.model
    def get_filter_options(self):
        if not self.env.is_superuser():
            return self._with_sale_details_sudo().get_filter_options()
        self._check_sale_details_access()
        can_all = self._can_view_all_employees()
        can_fin = self._can_view_financial_details()
        base_dom = self._build_base_employee_domain({}) & Domain([('company_id', 'in', self.env.companies.ids)])

        outlets = self.env['pos.config'].search([('company_id', 'in', self.env.companies.ids)], order='id')

        accessible_orders = self.env['pos.order'].search(base_dom, limit=1000, order='id desc')
        session_ids = set(accessible_orders.mapped('session_id').ids)
        if not can_all:
            uid = self.env.user.id
            own_sessions = self.env['pos.session'].search([
                '|', ('user_id', '=', uid), ('employee_id.user_id', '=', uid)
            ], limit=100)
            session_ids.update(own_sessions.ids)
        sessions = self.env['pos.session'].browse(list(session_ids)).sorted(key=lambda s: s.id, reverse=True)

        floors = self.env['restaurant.floor'].search([('active', '=', True)], order='sequence, name')
        tables = self.env['restaurant.table'].search([('active', '=', True)], order='floor_id, table_number')
        categories = self.env['pos.category'].search([], order='sequence, name')
        payment_methods = self.env['pos.payment.method'].search([('company_id', 'in', self.env.companies.ids)], order='id')
        presets = self.env['pos.preset'].search([], order='id')

        employees = []
        if can_all:
            hr_emps = self.env['hr.employee'].sudo().search([('company_id', 'in', self.env.companies.ids)], order='name')
            seen_user_ids = set()
            for emp in hr_emps:
                employees.append({'value': f'emp_{emp.id}', 'label': emp.name})
                if emp.user_id:
                    seen_user_ids.add(emp.user_id.id)
            pos_users = self.env['res.users'].sudo().search([('active', '=', True)], order='name')
            for u in pos_users:
                if u.id not in seen_user_ids:
                    employees.append({'value': f'user_{u.id}', 'label': u.name})

        order_types = [{'value': 'all', 'label': 'All Order Types'}]
        seen_ot = set()
        for p in presets:
            code = 'dine_in' if 'dine' in (p.name or '').lower() else (
                'takeout' if ('take' in (p.name or '').lower() or 'pick' in (p.name or '').lower()) else (
                    'delivery' if 'deliver' in (p.name or '').lower() else f'preset_{p.id}'
                )
            )
            if code not in seen_ot:
                seen_ot.add(code)
                order_types.append({'value': code, 'label': p.name})
        for code, lbl in [('dine_in', 'Dine In'), ('takeout', 'Takeaway'), ('delivery', 'Delivery')]:
            if code not in seen_ot:
                order_types.append({'value': code, 'label': lbl})

        user_tz = self._get_user_tz()
        today_str = datetime.now(user_tz).date().strftime('%Y-%m-%d')
        currency = self.env.company.currency_id
        return {
            'can_view_all_employees': can_all,
            'can_view_financial_details': can_fin,
            'is_restricted_own_only': self._is_restricted_to_own_orders(),
            'current_user_name': self._get_effective_user_name(),
            'today_date': today_str,
            'currency': {
                'symbol': currency.symbol or '₹',
                'position': currency.position or 'before',
                'digits': currency.decimal_places or 2,
            },
            'outlets': [{'id': c.id, 'name': c.name} for c in outlets],
            'sessions': [{'id': s.id, 'config_id': s.config_id.id if s.config_id else False, 'name': f"{s.name} ({s.config_id.name})"} for s in sessions[:100]],
            'floors': [{'id': f.id, 'name': f.name} for f in floors],
            'tables': [{
                'id': t.id,
                'floor_id': t.floor_id.id if t.floor_id else False,
                'name': f"{t.floor_id.name + ' - ' if t.floor_id else ''}Table {t.table_number or t.name}",
            } for t in tables],
            'categories': [{'id': c.id, 'name': c.display_name} for c in categories],
            'payment_methods': [{'id': pm.id, 'name': pm.name} for pm in payment_methods],
            'order_types': order_types,
            'employees': employees,
        }

    # ------------------------------------------------------------------
    # Dashboard Payload (KPIs, Outlets, Hospitality Tabs, Charts, Table)
    # ------------------------------------------------------------------
    @api.model
    def get_dashboard_data(self, filters=None, page=1, page_size=25, sort_by='date_order_iso', sort_dir='desc'):
        if not self.env.is_superuser():
            return self._with_sale_details_sudo().get_dashboard_data(
                filters=filters, page=page, page_size=page_size, sort_by=sort_by, sort_dir=sort_dir
            )
        self._check_sale_details_access()
        filters = filters or {}
        can_fin = self._can_view_financial_details()
        can_all = self._can_view_all_employees()
        orders = self._get_filtered_orders(filters)

        summary, money_flow, charts, rows, outlet_summary = self._aggregate_orders_payload(
            orders, filters, can_fin, can_all
        )

        # Sorting
        valid_sort_keys = {
            'order_number', 'receipt_number', 'date_order_iso', 'config_name', 'employee_name',
            'customer_name', 'table_label', 'floor_name', 'order_type_label',
            'item_count', 'total_qty', 'subtotal', 'discount', 'tax',
            'total_amount', 'amount_paid', 'payment_methods_label', 'status_label',
        }
        skey = sort_by if sort_by in valid_sort_keys else 'date_order_iso'
        reverse = (sort_dir or 'desc').lower() == 'desc'
        rows_sorted = sorted(rows, key=lambda r: (r.get(skey) is None, r.get(skey)), reverse=reverse)

        # Pagination
        total_count = len(rows_sorted)
        page = max(1, int(page or 1))
        page_size = max(5, min(200, int(page_size or 25)))
        total_pages = max(1, (total_count + page_size - 1) // page_size)
        if page > total_pages:
            page = total_pages
        start_idx = (page - 1) * page_size
        paged_rows = rows_sorted[start_idx:start_idx + page_size]

        # Hospitality operational tabs (built from filtered orders + cover analysis)
        cover_date = filters.get('cover_date')
        cover_analysis = self.get_cover_analysis(
            for_date=cover_date,
            config_id=filters.get('config_id'),
        )
        pending_kots_checks = self._build_pending_kots_checks(orders)
        cashier_summary = self._build_cashier_summary(orders)
        resettlements = self._build_resettlements_list(orders, filters)
        nc_orders = self._build_nc_orders(orders)
        cancelled_items = self._build_cancelled_items(orders)
        cancelled_orders = self._build_refund_cancellation_report(orders)
        item_sales = self._build_product_wise_report(orders)
        category_sales = self._build_category_wise_report(orders)
        session_sales = self._build_session_report(orders, can_fin)
        payment_methods_report = self._build_payment_method_report(orders)
        date_wise_rows = self._build_date_wise_report(orders)

        return {
            'summary': summary,
            'outlet_summary': outlet_summary,
            'money_flow': money_flow if can_fin else None,
            'has_financial_access': can_fin,
            'has_manager_access': can_all,
            'charts': charts,
            'orders': paged_rows,
            'pagination': {
                'page': page,
                'page_size': page_size,
                'total_count': total_count,
                'total_pages': total_pages,
            },
            'date_wise_rows': date_wise_rows,
            'cover_analysis': cover_analysis,
            'pending_kots_checks': pending_kots_checks,
            'cashier_summary': cashier_summary,
            'resettlements': resettlements,
            'nc_orders': nc_orders,
            'cancelled_items': cancelled_items,
            'cancelled_orders': cancelled_orders,
            'item_sales': item_sales,
            'category_sales': category_sales,
            'session_sales': session_sales,
            'payment_methods_report': payment_methods_report,
        }

    @api.model
    def _aggregate_orders_payload(self, orders, filters, can_fin, can_all):
        rows = []
        total_orders = len(orders)
        completed_orders = 0
        cancelled_orders = 0
        refunded_orders = 0
        draft_orders = 0
        total_covers = 0

        gross_sales = 0.0
        total_discounts = 0.0
        sales_after_discount_excl = 0.0
        sales_tax = 0.0
        sales_total_incl = 0.0

        refund_excl = 0.0
        refund_tax = 0.0
        refund_total_incl = 0.0
        cancelled_amount = 0.0

        pending_payments = 0.0
        payment_totals = {'cash': 0.0, 'card': 0.0, 'upi': 0.0, 'online': 0.0, 'other': 0.0}
        payment_by_method_detail = defaultdict(float)

        date_buckets = defaultdict(lambda: {
            'date': '', 'orders': 0, 'net_sales': 0.0, 'tax': 0.0,
            'payments_collected': 0.0, 'refunds': 0.0,
        })
        order_type_totals = defaultdict(float)
        category_totals = defaultdict(float)

        # Outlet summary aggregation
        outlets_map = {}
        config_dom = [('company_id', 'in', self.env.companies.ids)]
        if filters.get('config_id'):
            try:
                config_dom.append(('id', '=', int(filters['config_id'])))
            except (ValueError, TypeError):
                pass
        for cfg in self.env['pos.config'].search(config_dom, order='id'):
            outlets_map[cfg.id] = {
                'config_id': cfg.id,
                'outlet_name': cfg.name,
                'total_orders': 0,
                'completed_orders': 0,
                'pending_orders': 0,
                'cancelled_orders': 0,
                'refunded_orders': 0,
                'covers': 0,
                'gross_sales': 0.0,
                'discounts': 0.0,
                'net_sales': 0.0,
                'tax': 0.0,
                'total_sales': 0.0,
                'collected': 0.0,
                'pending_amount': 0.0,
                'nc_amount': 0.0,
            }

        cash_sales_by_session = defaultdict(float)
        cash_refunds_by_session = defaultdict(float)

        for order in orders:
            row = self._extract_order_summary_row(order)
            rows.append(row)
            sid = order.session_id.id if order.session_id else 0
            cid = order.config_id.id if order.config_id else 0
            ob = outlets_map.setdefault(cid, {
                'config_id': cid,
                'outlet_name': row['config_name'],
                'total_orders': 0, 'completed_orders': 0, 'pending_orders': 0,
                'cancelled_orders': 0, 'refunded_orders': 0, 'covers': 0,
                'gross_sales': 0.0, 'discounts': 0.0, 'net_sales': 0.0,
                'tax': 0.0, 'total_sales': 0.0, 'collected': 0.0,
                'pending_amount': 0.0, 'nc_amount': 0.0,
            })
            ob['total_orders'] += 1

            if row['status_code'] == 'cancel':
                cancelled_orders += 1
                ob['cancelled_orders'] += 1
                cancelled_amount += abs(_safe_float(order.amount_total))
                continue

            if row['status_code'] == 'draft':
                draft_orders += 1
                ob['pending_orders'] += 1
                pending_payments += row['outstanding_amount']
                ob['pending_amount'] += row['outstanding_amount']
                continue

            d_str = row['date_only'] or 'Unknown'
            db = date_buckets[d_str]
            db['date'] = d_str
            db['orders'] += 1

            if row['is_refund']:
                refunded_orders += 1
                ob['refunded_orders'] += 1
                r_excl = abs(_safe_float(order.amount_total - order.amount_tax))
                r_tax = abs(_safe_float(order.amount_tax))
                r_incl = abs(_safe_float(order.amount_total))
                refund_excl += r_excl
                refund_tax += r_tax
                refund_total_incl += r_incl
                db['refunds'] += r_incl
                db['net_sales'] -= r_excl
                db['tax'] -= r_tax
                ob['net_sales'] -= r_excl
                ob['tax'] -= r_tax
                ob['total_sales'] -= r_incl
            else:
                completed_orders += 1
                ob['completed_orders'] += 1
                total_covers += row['covers']
                ob['covers'] += row['covers']

                gross_sales += row['gross_excl']
                total_discounts += row['discount']
                s_excl = _safe_float(order.amount_total - order.amount_tax)
                s_tax = _safe_float(order.amount_tax)
                s_incl = _safe_float(order.amount_total)
                sales_after_discount_excl += s_excl
                sales_tax += s_tax
                sales_total_incl += s_incl
                pending_payments += row['outstanding_amount']
                ob['gross_sales'] += row['gross_excl']
                ob['discounts'] += row['discount']
                ob['net_sales'] += s_excl
                ob['tax'] += s_tax
                ob['total_sales'] += s_incl
                ob['pending_amount'] += row['outstanding_amount']
                ob['nc_amount'] += row['nc_amount']

                db['net_sales'] += s_excl
                db['tax'] += s_tax
                order_type_totals[row['order_type_label']] += s_incl

            line_info = self._compute_line_breakdown(order)
            for l in line_info['lines']:
                if not l.get('is_discount_line'):
                    category_totals[l.get('category_name') or 'Uncategorized'] += _safe_float(l.get('total'))

            for p in order.payment_ids:
                amt = _safe_float(p.amount)
                bucket = _classify_payment_method(p.payment_method_id)
                payment_totals[bucket] += amt
                pm_name = p.payment_method_id.name if p.payment_method_id else 'Other'
                payment_by_method_detail[pm_name] += amt
                db['payments_collected'] += amt
                ob['collected'] += amt

                if bucket == 'cash' and sid:
                    if row['is_refund']:
                        cash_refunds_by_session[sid] += abs(amt)
                    else:
                        cash_sales_by_session[sid] += amt

        net_sales = sales_after_discount_excl - refund_excl
        net_tax = sales_tax - refund_tax
        total_sales = sales_total_incl - refund_total_incl
        total_payments_collected = sum(payment_totals.values())
        other_plus_online = payment_totals['online'] + payment_totals['other']

        outlet_summary = []
        for ob in outlets_map.values():
            for k in ('gross_sales', 'discounts', 'net_sales', 'tax', 'total_sales', 'collected', 'pending_amount', 'nc_amount'):
                ob[k] = _round2(ob[k])
            ob['apc'] = _round2(ob['total_sales'] / ob['covers']) if ob['covers'] > 0 else 0.0
            outlet_summary.append(ob)

        summary = {
            'total_sales': _round2(total_sales),
            'total_orders': total_orders,
            'completed_orders': completed_orders,
            'cancelled_orders': cancelled_orders,
            'refunded_orders': refunded_orders,
            'draft_orders': draft_orders,
            'total_covers': total_covers,
            'apc': _round2(total_sales / total_covers) if total_covers > 0 else 0.0,
            'gross_sales': _round2(gross_sales),
            'total_discounts': _round2(total_discounts),
            'net_sales': _round2(net_sales),
            'total_tax': _round2(net_tax),
            'total_payments_collected': _round2(total_payments_collected),
            'pending_payments': _round2(pending_payments),
            'cash_collected': _round2(payment_totals['cash']),
            'card_payments': _round2(payment_totals['card']),
            'upi_payments': _round2(payment_totals['upi']),
            'online_payments': _round2(payment_totals['online']),
            'other_payments': _round2(other_plus_online),
        }

        money_flow = {}
        if can_fin:
            cash_mgmt = self._compute_cash_management(
                orders, filters, can_all, cash_sales_by_session, cash_refunds_by_session
            )
            money_flow = {
                'sales_breakdown': {
                    'gross_sales': _round2(gross_sales),
                    'total_discounts': _round2(total_discounts),
                    'net_sales_before_refunds': _round2(sales_after_discount_excl),
                    'net_sales': _round2(net_sales),
                    'gross_taxes': _round2(sales_tax),
                    'refund_taxes': _round2(refund_tax),
                    'taxes': _round2(net_tax),
                    'refunds': _round2(refund_total_incl),
                    'refunds_excl': _round2(refund_excl),
                    'cancelled_value': _round2(cancelled_amount),
                    'final_net_revenue': _round2(total_sales),
                },
                'payment_breakdown': {
                    'cash': _round2(payment_totals['cash']),
                    'card': _round2(payment_totals['card']),
                    'upi': _round2(payment_totals['upi']),
                    'online': _round2(payment_totals['online']),
                    'other': _round2(payment_totals['other']),
                    'total_collected': _round2(total_payments_collected),
                    'pending_payments': _round2(pending_payments),
                    'by_method': [
                        {'name': k, 'amount': _round2(v)}
                        for k, v in sorted(payment_by_method_detail.items(), key=lambda kv: -kv[1])
                    ],
                },
                'cash_management': cash_mgmt,
            }

        sorted_dates = sorted(date_buckets.keys())
        charts = {
            'date_series': [
                {
                    'date': d,
                    'orders': date_buckets[d]['orders'],
                    'net_sales': _round2(date_buckets[d]['net_sales']),
                    'tax': _round2(date_buckets[d]['tax']),
                    'payments_collected': _round2(date_buckets[d]['payments_collected']),
                    'refunds': _round2(date_buckets[d]['refunds']),
                }
                for d in sorted_dates
            ],
            'outlet_series': [
                {'label': o['outlet_name'], 'value': o['total_sales']}
                for o in outlet_summary if abs(o['total_sales']) > 0.001
            ],
            'payment_series': [
                {'label': 'Cash', 'value': _round2(payment_totals['cash'])},
                {'label': 'Card', 'value': _round2(payment_totals['card'])},
                {'label': 'UPI', 'value': _round2(payment_totals['upi'])},
                {'label': 'Online', 'value': _round2(payment_totals['online'])},
                {'label': 'Other', 'value': _round2(payment_totals['other'])},
            ],
            'order_type_series': [
                {'label': k, 'value': _round2(v)}
                for k, v in sorted(order_type_totals.items(), key=lambda kv: -kv[1])
            ],
            'category_series': [
                {'label': k, 'value': _round2(v)}
                for k, v in sorted(category_totals.items(), key=lambda kv: -kv[1])[:8]
            ],
        }
        return summary, money_flow, charts, rows, outlet_summary

    # ------------------------------------------------------------------
    # Cover Analysis - YTD (Reference Image 3)
    # ------------------------------------------------------------------
    @api.model
    def get_cover_analysis(self, for_date=None, config_id=None):
        if not self.env.is_superuser():
            return self._with_sale_details_sudo().get_cover_analysis(for_date=for_date, config_id=config_id)
        self._check_sale_details_access()
        user_tz = self._get_user_tz()
        if for_date:
            try:
                ref_date = datetime.strptime(str(for_date)[:10], '%Y-%m-%d').date()
            except Exception:
                ref_date = datetime.now(user_tz).date()
        else:
            ref_date = datetime.now(user_tz).date()

        day_start = user_tz.localize(datetime.combine(ref_date, time.min)).astimezone(pytz.utc).replace(tzinfo=None)
        day_end = user_tz.localize(datetime.combine(ref_date, time.max)).astimezone(pytz.utc).replace(tzinfo=None)
        month_start = user_tz.localize(datetime.combine(ref_date.replace(day=1), time.min)).astimezone(pytz.utc).replace(tzinfo=None)
        year_start = user_tz.localize(datetime.combine(ref_date.replace(month=1, day=1), time.min)).astimezone(pytz.utc).replace(tzinfo=None)

        base_dom = self._build_base_employee_domain({}) & Domain([
            ('company_id', 'in', self.env.companies.ids),
            ('state', 'in', ['paid', 'done']),
            ('date_order', '>=', fields.Datetime.to_string(year_start)),
            ('date_order', '<=', fields.Datetime.to_string(day_end)),
        ])
        cfg_dom = [('company_id', 'in', self.env.companies.ids)]
        if config_id:
            try:
                cid = int(config_id)
                base_dom &= Domain([('config_id', '=', cid)])
                cfg_dom.append(('id', '=', cid))
            except (ValueError, TypeError):
                pass

        configs = self.env['pos.config'].search(cfg_dom, order='id')
        data = {
            c.id: {
                'config_id': c.id,
                'outlet_name': c.name,
                'day_covers': 0, 'day_sales': 0.0, 'day_apc': 0.0,
                'month_covers': 0, 'month_sales': 0.0, 'month_apc': 0.0,
                'year_covers': 0, 'year_sales': 0.0, 'year_apc': 0.0,
            }
            for c in configs
        }

        orders = self.env['pos.order'].search(base_dom)
        for o in orders:
            cid = o.config_id.id if o.config_id else 0
            entry = data.setdefault(cid, {
                'config_id': cid,
                'outlet_name': o.config_id.name if o.config_id else 'Other',
                'day_covers': 0, 'day_sales': 0.0, 'day_apc': 0.0,
                'month_covers': 0, 'month_sales': 0.0, 'month_apc': 0.0,
                'year_covers': 0, 'year_sales': 0.0, 'year_apc': 0.0,
            })
            is_ref = self._is_order_refund(o)
            cov = 0 if is_ref else int(getattr(o, 'customer_count', 0) or 0)
            amt = _safe_float(o.amount_total)
            dt = o.date_order

            entry['year_covers'] += cov
            entry['year_sales'] += amt
            if dt and dt >= month_start:
                entry['month_covers'] += cov
                entry['month_sales'] += amt
            if dt and dt >= day_start:
                entry['day_covers'] += cov
                entry['day_sales'] += amt

        rows = []
        tot = {
            'day_covers': 0, 'day_sales': 0.0, 'day_apc': 0.0,
            'month_covers': 0, 'month_sales': 0.0, 'month_apc': 0.0,
            'year_covers': 0, 'year_sales': 0.0, 'year_apc': 0.0,
        }
        for entry in data.values():
            for pfx in ('day', 'month', 'year'):
                entry[f'{pfx}_sales'] = _round2(entry[f'{pfx}_sales'])
                c = entry[f'{pfx}_covers']
                entry[f'{pfx}_apc'] = _round2(entry[f'{pfx}_sales'] / c) if c > 0 else 0.0
                tot[f'{pfx}_covers'] += c
                tot[f'{pfx}_sales'] += entry[f'{pfx}_sales']
            rows.append(entry)

        for pfx in ('day', 'month', 'year'):
            tot[f'{pfx}_sales'] = _round2(tot[f'{pfx}_sales'])
            c = tot[f'{pfx}_covers']
            tot[f'{pfx}_apc'] = _round2(tot[f'{pfx}_sales'] / c) if c > 0 else 0.0

        return {
            'for_date': ref_date.strftime('%Y-%m-%d'),
            'for_date_display': ref_date.strftime('%d/%m/%Y'),
            'rows': rows,
            'totals': tot,
        }

    # ------------------------------------------------------------------
    # Hospitality Reports Helpers (Images 2, 4)
    # ------------------------------------------------------------------
    @api.model
    def _build_pending_kots_checks(self, orders):
        res = []
        kitchen_state_map = {
            'pending': 'Waiting',
            'preparing': 'Preparing',
            'ready_to_serve': 'Ready to Serve',
            'done': 'Served',
        }
        for order in orders:
            if order.state == 'cancel':
                continue
            row = self._extract_order_summary_row(order)
            is_open_draft = order.state == 'draft'
            has_unsettled = row['outstanding_amount'] > 0.01 and not row['is_refund']
            k_code = row['kitchen_state'] or ''
            has_active_kot = is_open_draft and (row['is_sent_to_kitchen'] or bool(row['kot_numbers']))
            if not (is_open_draft or has_unsettled or (k_code and k_code != 'done' and order.state == 'draft')):
                continue

            if row['is_nc']:
                pending_type = 'Pending NoCharge KOT'
            elif has_active_kot:
                pending_type = 'Pending KOT / Check'
            else:
                pending_type = 'Pending Check'

            res.append({
                'id': order.id,
                'pending_type': pending_type,
                'outlet_name': row['config_name'],
                'order_number': row['order_number'],
                'receipt_number': row['receipt_number'],
                'date_order': row['date_order_display'],
                'table_label': row['table_label'],
                'floor_name': row['floor_name'],
                'kot_numbers': row['kot_numbers'] or '-',
                'kitchen_state': kitchen_state_map.get(k_code, k_code.title() if k_code else 'N/A'),
                'covers': row['covers'],
                'employee_name': row['employee_name'],
                'customer_name': row['customer_name'],
                'items_summary': row['items_preview'],
                'total_amount': row['total_amount'],
                'amount_paid': row['amount_paid'],
                'pending_amount': row['outstanding_amount'],
                'nc_reason': row['nc_reason'] or '-',
                'status_label': row['status_label'],
            })
        return res

    @api.model
    def _build_cashier_summary(self, orders):
        cashiers = {}
        for order in orders:
            row = self._extract_order_summary_row(order)
            key = (row['employee_name'], row['config_name'])
            entry = cashiers.setdefault(key, {
                'cashier_name': row['employee_name'],
                'outlet_name': row['config_name'],
                'total_orders': 0,
                'completed_orders': 0,
                'cancelled_orders': 0,
                'refunded_orders': 0,
                'covers': 0,
                'gross_sales': 0.0,
                'discounts': 0.0,
                'net_sales': 0.0,
                'tax': 0.0,
                'total_sales': 0.0,
                'cash': 0.0,
                'card': 0.0,
                'upi': 0.0,
                'online': 0.0,
                'other': 0.0,
                'nc_amount': 0.0,
                'total_collected': 0.0,
            })
            entry['total_orders'] += 1
            if row['status_code'] == 'cancel':
                entry['cancelled_orders'] += 1
                continue
            if row['status_code'] == 'draft':
                continue
            if row['is_refund']:
                entry['refunded_orders'] += 1
                entry['net_sales'] -= abs(_safe_float(order.amount_total - order.amount_tax))
                entry['tax'] -= abs(_safe_float(order.amount_tax))
                entry['total_sales'] -= abs(_safe_float(order.amount_total))
            else:
                entry['completed_orders'] += 1
                entry['covers'] += row['covers']
                entry['gross_sales'] += row['gross_excl']
                entry['discounts'] += row['discount']
                entry['net_sales'] += _safe_float(order.amount_total - order.amount_tax)
                entry['tax'] += _safe_float(order.amount_tax)
                entry['total_sales'] += _safe_float(order.amount_total)
                entry['nc_amount'] += row['nc_amount']

            entry['cash'] += row['pm_buckets']['cash']
            entry['card'] += row['pm_buckets']['card']
            entry['upi'] += row['pm_buckets']['upi']
            entry['online'] += row['pm_buckets']['online']
            entry['other'] += row['pm_buckets']['other']
            entry['total_collected'] += row['amount_paid']

        res = []
        for entry in cashiers.values():
            for k in ('gross_sales', 'discounts', 'net_sales', 'tax', 'total_sales', 'cash', 'card', 'upi', 'online', 'other', 'nc_amount', 'total_collected'):
                entry[k] = _round2(entry[k])
            res.append(entry)
        return sorted(res, key=lambda x: -x['total_sales'])

    @api.model
    def _build_resettlements_list(self, orders, filters):
        if 'pos.payment.resettlement' not in self.env:
            return []
        dom = [('order_id', 'in', orders.ids)] if orders else [('id', '=', 0)]
        recs = self.env['pos.payment.resettlement'].sudo().search(dom, order='resettled_at desc, id desc', limit=200)
        res = []
        for r in recs:
            res.append({
                'order_id': r.order_id.id,
                'order_number': self._get_order_number_str(r.order_id),
                'receipt_number': r.order_ref or r.order_id.name,
                'outlet_name': r.config_id.name if r.config_id else '-',
                'resettled_at': self._to_local_dt_str(r.resettled_at),
                'resettled_by': r.resettled_by.name if r.resettled_by else '-',
                'old_payments': r.old_payments_summary,
                'new_payments': r.new_payments_summary,
                'reason': r.reason or r.new_nc_reason or '-',
                'amount_total': _round2(r.amount_total),
            })
        return res

    @api.model
    def _build_nc_orders(self, orders):
        res = []
        for order in orders:
            if order.state == 'cancel':
                continue
            row = self._extract_order_summary_row(order)
            if not row['is_nc']:
                continue
            res.append({
                'id': order.id,
                'order_number': row['order_number'],
                'bill_number': row['bill_number'],
                'date_order': row['date_order_display'],
                'outlet_name': row['config_name'],
                'table_label': row['table_label'],
                'cashier_name': row['employee_name'],
                'customer_name': row['customer_name'],
                'items_summary': row['items_preview'],
                'nc_amount': row['nc_amount'] or row['total_amount'],
                'nc_reason': row['nc_reason'] or 'Complimentary / NC',
                'status_label': row['status_label'],
            })
        return res

    @api.model
    def _build_cancelled_items(self, orders):
        res = []
        if not orders:
            return res
        if 'pos.kitchen.round.line' in self.env:
            k_lines = self.env['pos.kitchen.round.line'].sudo().search([
                ('round_id.order_id', 'in', orders.ids),
                ('qty', '<', 0),
            ], order='id desc', limit=200)
            for kl in k_lines:
                o = kl.round_id.order_id
                res.append({
                    'order_id': o.id,
                    'order_number': self._get_order_number_str(o),
                    'outlet_name': o.config_id.name if o.config_id else '-',
                    'table_label': self._get_table_and_floor(o)[0],
                    'date_time': self._to_local_dt_str(kl.create_date),
                    'product_name': kl.product_name or (kl.product_id.display_name if kl.product_id else 'Item'),
                    'qty': _round2(abs(kl.qty)),
                    'note': kl.note or 'Cancelled in POS',
                    'cashier_name': self._get_employee_display_name(o),
                })

        # Also check chatter "Cancelled item(s) via POS" messages
        msgs = self.env['mail.message'].sudo().search([
            ('model', '=', 'pos.order'),
            ('res_id', 'in', orders.ids),
            ('body', 'ilike', 'Cancelled item'),
        ], order='id desc', limit=200)
        orders_by_id = {o.id: o for o in orders}
        for m in msgs:
            o = orders_by_id.get(m.res_id)
            if not o:
                continue
            plain = re.sub(r'<[^>]+>', ' ', m.body or '').strip()
            plain = re.sub(r'\s+', ' ', plain)
            res.append({
                'order_id': o.id,
                'order_number': self._get_order_number_str(o),
                'outlet_name': o.config_id.name if o.config_id else '-',
                'table_label': self._get_table_and_floor(o)[0],
                'date_time': self._to_local_dt_str(m.date),
                'product_name': plain.replace('Cancelled item(s) via POS:', '').strip(),
                'qty': '-',
                'note': 'Cancelled item log',
                'cashier_name': self._get_employee_display_name(o),
            })
        return res

    @api.model
    def _compute_cash_management(self, orders, filters, can_all, cash_sales_by_session, cash_refunds_by_session):
        session_ids = set(orders.mapped('session_id').ids)
        if filters.get('session_id'):
            try:
                session_ids.add(int(filters['session_id']))
            except (ValueError, TypeError):
                pass
        if not session_ids:
            s_utc, e_utc, _s_loc, _e_loc = self._resolve_date_range(filters)
            s_dom = [('company_id', 'in', self.env.companies.ids)]
            if filters.get('config_id'):
                try:
                    s_dom.append(('config_id', '=', int(filters['config_id'])))
                except (ValueError, TypeError):
                    pass
            if not can_all:
                uid = self.env.user.id
                s_dom += ['|', ('user_id', '=', uid), ('employee_id.user_id', '=', uid)]
            if s_utc:
                s_dom.append(('start_at', '>=', fields.Datetime.to_string(s_utc)))
            if e_utc:
                s_dom.append(('start_at', '<=', fields.Datetime.to_string(e_utc)))
            session_ids.update(self.env['pos.session'].search(s_dom).ids)

        sessions = self.env['pos.session'].browse(list(session_ids)).sorted(key=lambda s: s.id, reverse=True)
        uid = self.env.user.id

        total_opening = 0.0
        total_cash_sales = 0.0
        total_cash_in = 0.0
        total_cash_out = 0.0
        total_cash_refunds = 0.0
        total_expected = 0.0
        total_actual = 0.0
        total_difference = 0.0
        has_closed_session = False
        session_rows = []

        for sess in sessions:
            is_owner = bool(
                sess.user_id.id == uid
                or (getattr(sess, 'employee_id', False) and sess.employee_id.user_id.id == uid)
            )
            other_orders_count = 0
            if not can_all:
                other_orders_count = self.env['pos.order'].sudo().search_count([
                    ('session_id', '=', sess.id),
                    ('state', '!=', 'cancel'),
                    '!', '|',
                    ('employee_id.user_id', '=', uid),
                    '&', ('employee_id', '=', False), ('user_id', '=', uid),
                ])
            is_shared_session = other_orders_count > 0
            can_see_drawer = can_all or is_owner or not is_shared_session

            emp_cash_sales = _round2(cash_sales_by_session.get(sess.id, 0.0))
            emp_cash_refunds = _round2(cash_refunds_by_session.get(sess.id, 0.0))

            if can_see_drawer:
                opening = _round2(sess.cash_register_balance_start)
                cash_in = 0.0
                cash_out = 0.0
                cash_moves = []
                for sl in sess.sudo().statement_line_ids.sorted('id'):
                    ref = sl.payment_ref or ''
                    if 'Cash difference observed during the counting' in ref:
                        continue
                    amt = _safe_float(sl.amount)
                    if amt > 0:
                        cash_in += amt
                    elif amt < 0:
                        cash_out += abs(amt)
                    cash_moves.append({
                        'date': self._to_local_dt_str(sl.create_date),
                        'ref': ref or ('Cash In' if amt > 0 else 'Cash Out'),
                        'amount': _round2(amt),
                    })

                expected = _round2(opening + emp_cash_sales - emp_cash_refunds + cash_in - cash_out)
                is_closed = sess.state == 'closed'
                actual = _round2(sess.cash_register_balance_end_real) if is_closed else None
                diff = _round2(actual - expected) if is_closed else None

                total_opening += opening
                total_cash_sales += emp_cash_sales
                total_cash_in += cash_in
                total_cash_out += cash_out
                total_cash_refunds += emp_cash_refunds
                total_expected += expected
                if is_closed:
                    has_closed_session = True
                    total_actual += actual
                    total_difference += diff

                session_rows.append({
                    'session_id': sess.id,
                    'session_name': sess.name,
                    'config_name': sess.config_id.name if sess.config_id else '-',
                    'opened_by': sess.user_id.name if sess.user_id else '-',
                    'start_at': self._to_local_dt_str(sess.start_at),
                    'stop_at': self._to_local_dt_str(sess.stop_at) if sess.stop_at else 'Active',
                    'state': sess.state,
                    'is_shared_session': is_shared_session,
                    'drawer_restricted': False,
                    'opening_balance': opening,
                    'cash_sales': emp_cash_sales,
                    'cash_in': _round2(cash_in),
                    'cash_out': _round2(cash_out),
                    'cash_refunds': emp_cash_refunds,
                    'expected_closing': expected,
                    'actual_closing': actual,
                    'cash_difference': diff,
                    'cash_moves': cash_moves,
                })
            else:
                total_cash_sales += emp_cash_sales
                total_cash_refunds += emp_cash_refunds
                session_rows.append({
                    'session_id': sess.id,
                    'session_name': sess.name,
                    'config_name': sess.config_id.name if sess.config_id else '-',
                    'opened_by': sess.user_id.name if sess.user_id else '-',
                    'start_at': self._to_local_dt_str(sess.start_at),
                    'stop_at': self._to_local_dt_str(sess.stop_at) if sess.stop_at else 'Active',
                    'state': sess.state,
                    'is_shared_session': True,
                    'drawer_restricted': True,
                    'opening_balance': None,
                    'cash_sales': emp_cash_sales,
                    'cash_in': None,
                    'cash_out': None,
                    'cash_refunds': emp_cash_refunds,
                    'expected_closing': None,
                    'actual_closing': None,
                    'cash_difference': None,
                    'cash_moves': [],
                })

        return {
            'opening_balance': _round2(total_opening),
            'cash_sales': _round2(total_cash_sales),
            'cash_in': _round2(total_cash_in),
            'cash_out': _round2(total_cash_out),
            'cash_refunds': _round2(total_cash_refunds),
            'expected_closing': _round2(total_expected),
            'actual_closing': _round2(total_actual) if has_closed_session else None,
            'cash_difference': _round2(total_difference) if has_closed_session else None,
            'has_closed_session': has_closed_session,
            'sessions': session_rows,
        }

    # ------------------------------------------------------------------
    # Section 3: Individual Order Full Details
    # ------------------------------------------------------------------
    @api.model
    def get_order_details(self, order_id):
        if not self.env.is_superuser():
            return self._with_sale_details_sudo().get_order_details(order_id)
        self._check_sale_details_access()
        order_id = int(order_id)
        domain = self._build_base_employee_domain({}) & Domain([
            ('id', '=', order_id),
            ('company_id', 'in', self.env.companies.ids),
        ])
        order = self.env['pos.order'].search(domain, limit=1)
        if not order:
            return {'error': _('Order not found or access denied.')}

        row = self._extract_order_summary_row(order)
        line_info = self._compute_line_breakdown(order)
        cust = self._get_customer_info(order)

        payments_list = []
        for p in order.payment_ids.sorted('id'):
            amt = _round2(p.amount)
            ref_parts = [x for x in [
                getattr(p, 'payment_ref_no', False),
                getattr(p, 'transaction_id', False),
                getattr(p, 'card_brand', False),
                f"****{p.card_no}" if getattr(p, 'card_no', False) else False,
                f"NC: {p.nc_reason}" if getattr(p, 'nc_reason', False) else False,
            ] if x]
            payments_list.append({
                'id': p.id,
                'method_name': p.payment_method_id.name if p.payment_method_id else 'Other',
                'bucket': _classify_payment_method(p.payment_method_id),
                'amount': amt,
                'is_change': bool(p.is_change),
                'payment_date': self._to_local_dt_str(p.payment_date),
                'reference': ' | '.join(ref_parts) if ref_parts else (p.name or '-'),
            })

        linked_refunds = []
        if hasattr(order, 'lines') and order.lines:
            ref_lines = self.env['pos.order.line'].search([
                ('refunded_orderline_id', 'in', order.lines.ids),
                ('order_id.state', '!=', 'cancel'),
            ])
            for ro in ref_lines.mapped('order_id'):
                linked_refunds.append({
                    'id': ro.id,
                    'order_number': self._get_order_number_str(ro),
                    'receipt_number': ro.pos_reference or ro.name,
                    'amount': _round2(abs(ro.amount_total)),
                    'date': self._to_local_dt_str(ro.date_order),
                })

        refunded_from = False
        if getattr(order, 'refunded_order_id', False) and order.refunded_order_id:
            ro = order.refunded_order_id
            refunded_from = {
                'id': ro.id,
                'order_number': self._get_order_number_str(ro),
                'receipt_number': ro.pos_reference or ro.name,
            }

        kot_details = []
        if hasattr(order, 'kitchen_round_ids') and order.kitchen_round_ids:
            rounds = order.kitchen_round_ids.sorted(key=lambda r: (r.sequence, r.id))
            for idx, r in enumerate(rounds):
                kot_details.append({
                    'kot_number': f"#{idx + 1:02d}",
                    'type': 'Initial Order' if (idx == 0 and r.round_type == 'order') else f"Reorder {idx}",
                    'is_ready': bool(r.is_ready),
                    'time': self._to_local_dt_str(r.create_date, '%I:%M %p') if r.create_date else '',
                    'items_count': len(r.line_ids),
                })

        kitchen_state_map = {
            'pending': 'Waiting / Pending',
            'preparing': 'Preparing',
            'ready_to_serve': 'Ready to Serve',
            'done': 'Served',
        }
        k_state_code = getattr(order, 'kitchen_state', '') or ''
        k_state_label = kitchen_state_map.get(k_state_code, k_state_code.title() if k_state_code else 'N/A')

        transfer_notes = []
        if getattr(order, 'table_transfer_history', False):
            for ln in str(order.table_transfer_history).splitlines():
                if ln.strip():
                    transfer_notes.append(ln.strip())
        if order.table_id and order.table_id.parent_id:
            pt = order.table_id.parent_id
            transfer_notes.append(
                f"Merged table group: linked to Parent Table {pt.table_number or pt.name}"
            )

        msgs = self.env['mail.message'].sudo().search([
            ('model', '=', 'pos.order'),
            ('res_id', '=', order.id),
            ('body', '!=', False),
        ], order='id asc', limit=30)
        for m in msgs:
            plain = re.sub(r'<[^>]+>', ' ', m.body or '').strip()
            plain = re.sub(r'\s+', ' ', plain)
            if any(kw in plain.lower() for kw in ('transfer', 'merge', 'resettlement', 'table')):
                if plain not in transfer_notes:
                    transfer_notes.append(plain)

        return {
            'order_info': {
                **row,
                'customer_email': cust['email'],
                'general_customer_note': order.general_customer_note or '',
                'internal_note': order.internal_note or '',
                'guests': getattr(order, 'customer_count', 0) or 0,
                'app_order_ref': getattr(order, 'app_order_ref', '') or '',
            },
            'product_lines': line_info['lines'],
            'payment_details': {
                'total_order_amount': row['total_amount'],
                'amount_paid': row['amount_paid'],
                'outstanding_amount': row['outstanding_amount'],
                'refund_amount': _round2(abs(order.amount_total)) if row['is_refund'] else _round2(sum(r['amount'] for r in linked_refunds)),
                'payments': payments_list,
                'linked_refunds': linked_refunds,
                'refunded_from': refunded_from,
            },
            'restaurant_info': {
                'kot_numbers': row['kot_numbers'] or (', '.join(k['kot_number'] for k in kot_details) if kot_details else 'None'),
                'kitchen_state': k_state_label,
                'kitchen_state_code': k_state_code,
                'kot_rounds': kot_details,
                'transfer_merge_details': transfer_notes,
                'has_transfer_or_merge': bool(transfer_notes),
            },
        }

    # ------------------------------------------------------------------
    # Report Dataset Builders (Excel & PDF Exports)
    # ------------------------------------------------------------------
    @api.model
    def get_report_payload(self, report_type, filters=None):
        if not self.env.is_superuser():
            return self._with_sale_details_sudo().get_report_payload(report_type, filters=filters)
        self._check_sale_details_access()
        filters = filters or {}
        can_fin = self._can_view_financial_details()
        can_all = self._can_view_all_employees()

        if report_type == 'cash_collection' and not can_fin:
            return {'error': _('You do not have permission to export Cash Collection reports.')}

        orders = self._get_filtered_orders(filters)
        summary, money_flow, _charts, rows, outlet_summary = self._aggregate_orders_payload(orders, filters, can_fin, can_all)

        _s_utc, _e_utc, s_local, e_local = self._resolve_date_range(filters)
        period_str = (
            f"{s_local.strftime('%d-%m-%Y %I:%M %p')} to {e_local.strftime('%d-%m-%Y %I:%M %p')}"
            if (s_local and e_local) else 'All Dates'
        )

        outlet_scope = 'All POS Outlets'
        if filters.get('config_id'):
            cfg = self.env['pos.config'].browse(int(filters['config_id']))
            if cfg.exists():
                outlet_scope = cfg.name

        meta = {
            'company_name': self.env.company.name,
            'currency_symbol': self.env.company.currency_id.symbol or '₹',
            'generated_by': self._get_effective_user_name(),
            'generated_on': self._to_local_dt_str(fields.Datetime.now()),
            'period': period_str,
            'employee_scope': f"{outlet_scope} | {self._describe_employee_scope(filters, can_all)}",
            'active_filters': self._describe_active_filters(filters),
            'report_type': report_type,
        }

        payload = {
            'meta': meta,
            'summary': summary,
            'outlet_summary': outlet_summary,
            'money_flow': money_flow if can_fin else None,
            'has_financial_access': can_fin,
        }

        if report_type in ('complete_sales', 'order_wise'):
            payload['orders'] = rows
        if report_type in ('complete_sales', 'date_wise'):
            payload['date_wise'] = self._build_date_wise_report(orders)
        if report_type == 'product_wise':
            payload['product_wise'] = self._build_product_wise_report(orders)
        if report_type == 'category_wise':
            payload['category_wise'] = self._build_category_wise_report(orders)
        if report_type == 'payment_method_wise':
            payload['payment_method_wise'] = self._build_payment_method_report(orders)
        if report_type == 'refund_cancellation':
            payload['refund_cancellation'] = self._build_refund_cancellation_report(orders)
        if report_type == 'pos_session':
            payload['pos_session'] = self._build_session_report(orders, can_fin)
        if report_type == 'cash_collection':
            payload['cash_collection'] = money_flow.get('cash_management', {}) if money_flow else {}
        if report_type == 'cover_analysis':
            payload['cover_analysis'] = self.get_cover_analysis(
                for_date=filters.get('cover_date'),
                config_id=filters.get('config_id'),
            )
        if report_type == 'cashier_wise':
            payload['cashier_wise'] = self._build_cashier_summary(orders)
        if report_type == 'nc_summary':
            payload['nc_summary'] = self._build_nc_orders(orders)
        if report_type == 'pending_kot_check':
            payload['pending_kot_check'] = self._build_pending_kots_checks(orders)

        return payload

    @api.model
    def _describe_employee_scope(self, filters, can_all):
        if not can_all:
            return f"{self._get_effective_user_name()} (Own Sales Only)"
        ef = (filters or {}).get('employee_filter')
        if not ef or ef == 'all':
            return 'All Cashiers'
        if str(ef).startswith('emp_'):
            emp = self.env['hr.employee'].sudo().browse(int(ef.split('_', 1)[1]))
            return emp.name if emp.exists() else 'Selected Employee'
        if str(ef).startswith('user_'):
            u = self.env['res.users'].sudo().browse(int(ef.split('_', 1)[1]))
            return u.name if u.exists() else 'Selected User'
        return 'All Cashiers'

    @api.model
    def _describe_active_filters(self, filters):
        parts = []
        f = filters or {}
        if f.get('config_id'):
            c = self.env['pos.config'].browse(int(f['config_id']))
            if c.exists():
                parts.append(f"Outlet: {c.name}")
        if f.get('date_preset'):
            parts.append(f"Period: {f['date_preset'].replace('_', ' ').title()}")
        if f.get('session_id'):
            s = self.env['pos.session'].browse(int(f['session_id']))
            if s.exists():
                parts.append(f"Session: {s.name}")
        if f.get('order_number'):
            parts.append(f"Order #: {f['order_number']}")
        if f.get('receipt_number'):
            parts.append(f"Receipt #: {f['receipt_number']}")
        if f.get('customer_name'):
            parts.append(f"Customer: {f['customer_name']}")
        if f.get('order_type') and f['order_type'] != 'all':
            parts.append(f"Type: {f['order_type']}")
        if f.get('order_status') and f['order_status'] != 'all':
            parts.append(f"Status: {f['order_status']}")
        if f.get('payment_status') and f['payment_status'] != 'all':
            parts.append(f"Pay Status: {f['payment_status']}")
        if f.get('payment_method_id'):
            pm = self.env['pos.payment.method'].browse(int(f['payment_method_id']))
            if pm.exists():
                parts.append(f"Method: {pm.name}")
        if f.get('refund_status') and f['refund_status'] != 'all':
            parts.append(f"Refund: {f['refund_status']}")
        if f.get('search'):
            parts.append(f"Search: {f['search']}")
        return ' | '.join(parts) if parts else 'Default Filters'

    @api.model
    def _build_date_wise_report(self, orders):
        buckets = defaultdict(lambda: {
            'date': '', 'total_orders': 0, 'completed': 0, 'cancelled': 0, 'refunded': 0,
            'gross_sales': 0.0, 'discounts': 0.0, 'net_sales': 0.0, 'tax': 0.0,
            'total_sales': 0.0, 'collected': 0.0, 'cash': 0.0, 'card': 0.0, 'upi': 0.0, 'other': 0.0,
        })
        for order in orders:
            row = self._extract_order_summary_row(order)
            d = row['date_only'] or 'Unknown'
            b = buckets[d]
            b['date'] = d
            b['total_orders'] += 1
            if row['status_code'] == 'cancel':
                b['cancelled'] += 1
                continue
            if row['status_code'] == 'draft':
                continue
            if row['is_refund']:
                b['refunded'] += 1
                b['net_sales'] -= abs(_safe_float(order.amount_total - order.amount_tax))
                b['tax'] -= abs(_safe_float(order.amount_tax))
                b['total_sales'] -= abs(_safe_float(order.amount_total))
            else:
                b['completed'] += 1
                b['gross_sales'] += row['gross_excl']
                b['discounts'] += row['discount']
                b['net_sales'] += _safe_float(order.amount_total - order.amount_tax)
                b['tax'] += _safe_float(order.amount_tax)
                b['total_sales'] += _safe_float(order.amount_total)
            b['collected'] += row['amount_paid']
            b['cash'] += row['pm_buckets']['cash']
            b['card'] += row['pm_buckets']['card']
            b['upi'] += row['pm_buckets']['upi']
            b['other'] += row['pm_buckets']['online'] + row['pm_buckets']['other']

        result = []
        for d in sorted(buckets.keys(), reverse=True):
            item = buckets[d]
            for k in ('gross_sales', 'discounts', 'net_sales', 'tax', 'total_sales', 'collected', 'cash', 'card', 'upi', 'other'):
                item[k] = _round2(item[k])
            result.append(item)
        return result

    @api.model
    def _build_product_wise_report(self, orders):
        products = {}
        for order in orders:
            if order.state not in ('paid', 'done'):
                continue
            is_refund = self._is_order_refund(order)
            line_info = self._compute_line_breakdown(order)
            for l in line_info['lines']:
                if l.get('is_discount_line'):
                    continue
                pid = l.get('product_id') or l.get('product_name')
                entry = products.setdefault(pid, {
                    'product_name': l['product_name'],
                    'category_name': l['category_name'],
                    'order_ids': set(),
                    'sold_qty': 0.0,
                    'refunded_qty': 0.0,
                    'net_qty': 0.0,
                    'gross_amount': 0.0,
                    'discount_amount': 0.0,
                    'net_subtotal': 0.0,
                    'tax_amount': 0.0,
                    'total_amount': 0.0,
                })
                entry['order_ids'].add(order.id)
                if is_refund or l['qty'] < 0:
                    entry['refunded_qty'] += l['qty_abs']
                    entry['net_qty'] -= l['qty_abs']
                else:
                    entry['sold_qty'] += l['qty_abs']
                    entry['net_qty'] += l['qty_abs']
                    entry['gross_amount'] += l['gross_excl']
                    entry['discount_amount'] += l['discount_amount']
                entry['net_subtotal'] += l['subtotal']
                entry['tax_amount'] += l['tax_amount']
                entry['total_amount'] += l['total']

        res = []
        for entry in products.values():
            res.append({
                'product_name': entry['product_name'],
                'category_name': entry['category_name'],
                'orders_count': len(entry['order_ids']),
                'sold_qty': _round2(entry['sold_qty']),
                'refunded_qty': _round2(entry['refunded_qty']),
                'net_qty': _round2(entry['net_qty']),
                'avg_price': _round2(entry['net_subtotal'] / entry['net_qty']) if abs(entry['net_qty']) > 0.001 else 0.0,
                'gross_amount': _round2(entry['gross_amount']),
                'discount_amount': _round2(entry['discount_amount']),
                'net_subtotal': _round2(entry['net_subtotal']),
                'tax_amount': _round2(entry['tax_amount']),
                'total_amount': _round2(entry['total_amount']),
            })
        return sorted(res, key=lambda x: -x['total_amount'])

    @api.model
    def _build_category_wise_report(self, orders):
        cats = {}
        total_rev = 0.0
        for order in orders:
            if order.state not in ('paid', 'done'):
                continue
            is_refund = self._is_order_refund(order)
            line_info = self._compute_line_breakdown(order)
            for l in line_info['lines']:
                if l.get('is_discount_line'):
                    continue
                cname = l.get('category_name') or 'Uncategorized'
                entry = cats.setdefault(cname, {
                    'category_name': cname,
                    'product_ids': set(),
                    'net_qty': 0.0,
                    'gross_amount': 0.0,
                    'discount_amount': 0.0,
                    'net_subtotal': 0.0,
                    'tax_amount': 0.0,
                    'total_amount': 0.0,
                })
                entry['product_ids'].add(l.get('product_id') or l.get('product_name'))
                if is_refund or l['qty'] < 0:
                    entry['net_qty'] -= l['qty_abs']
                else:
                    entry['net_qty'] += l['qty_abs']
                    entry['gross_amount'] += l['gross_excl']
                    entry['discount_amount'] += l['discount_amount']
                entry['net_subtotal'] += l['subtotal']
                entry['tax_amount'] += l['tax_amount']
                entry['total_amount'] += l['total']
                total_rev += l['total']

        res = []
        for entry in cats.values():
            tot = _round2(entry['total_amount'])
            res.append({
                'category_name': entry['category_name'],
                'products_count': len(entry['product_ids']),
                'net_qty': _round2(entry['net_qty']),
                'gross_amount': _round2(entry['gross_amount']),
                'discount_amount': _round2(entry['discount_amount']),
                'net_subtotal': _round2(entry['net_subtotal']),
                'tax_amount': _round2(entry['tax_amount']),
                'total_amount': tot,
                'share_pct': _round2((tot / total_rev) * 100.0) if abs(total_rev) > 0.01 else 0.0,
            })
        return sorted(res, key=lambda x: -x['total_amount'])

    @api.model
    def _build_payment_method_report(self, orders):
        methods = {}
        total_net = 0.0
        for order in orders:
            if order.state == 'cancel':
                continue
            is_refund = self._is_order_refund(order)
            is_split = len(order.payment_ids.filtered(lambda p: not p.is_change)) > 1
            for p in order.payment_ids:
                pm = p.payment_method_id
                key = pm.id if pm else 0
                entry = methods.setdefault(key, {
                    'method_name': pm.name if pm else 'Other',
                    'bucket': _classify_payment_method(pm).upper(),
                    'tx_count': 0,
                    'split_count': 0,
                    'gross_collected': 0.0,
                    'refund_amount': 0.0,
                    'net_collected': 0.0,
                })
                amt = _safe_float(p.amount)
                if not p.is_change:
                    entry['tx_count'] += 1
                    if is_split:
                        entry['split_count'] += 1
                if is_refund or (amt < 0 and not p.is_change):
                    entry['refund_amount'] += abs(amt)
                else:
                    entry['gross_collected'] += amt
                entry['net_collected'] += amt
                total_net += amt

        res = []
        for entry in methods.values():
            net_val = _round2(entry['net_collected'])
            res.append({
                'method_name': entry['method_name'],
                'bucket': entry['bucket'],
                'tx_count': entry['tx_count'],
                'split_count': entry['split_count'],
                'gross_collected': _round2(entry['gross_collected']),
                'refund_amount': _round2(entry['refund_amount']),
                'net_collected': net_val,
                'share_pct': _round2((net_val / total_net) * 100.0) if abs(total_net) > 0.01 else 0.0,
            })
        return sorted(res, key=lambda x: -x['net_collected'])

    @api.model
    def _build_refund_cancellation_report(self, orders):
        res = []
        for order in orders:
            is_refund = self._is_order_refund(order)
            if order.state != 'cancel' and not is_refund:
                continue
            row = self._extract_order_summary_row(order)
            orig_ref = '-'
            if getattr(order, 'refunded_order_id', False) and order.refunded_order_id:
                orig_ref = order.refunded_order_id.pos_reference or order.refunded_order_id.name
            res.append({
                'id': order.id,
                'record_type': 'Refund' if is_refund else 'Cancellation',
                'order_number': row['order_number'],
                'receipt_number': row['receipt_number'],
                'outlet_name': row['config_name'],
                'date_order': row['date_order_display'],
                'employee_name': row['employee_name'],
                'customer_name': row['customer_name'],
                'table_label': row['table_label'],
                'original_order_ref': orig_ref,
                'items_summary': row['items_preview'],
                'subtotal': _round2(abs(row['subtotal'])),
                'tax': _round2(abs(row['tax'])),
                'total_amount': _round2(abs(row['total_amount'])),
                'payment_method': row['payment_methods_label'],
                'reason': order.general_customer_note or order.internal_note or '-',
                'status': row['status_label'],
            })
        return res

    @api.model
    def _build_session_report(self, orders, can_fin):
        sessions_map = {}
        for order in orders:
            sess = order.session_id
            sid = sess.id if sess else 0
            entry = sessions_map.setdefault(sid, {
                'session_name': sess.name if sess else 'No Session',
                'config_name': sess.config_id.name if sess and sess.config_id else '-',
                'opened_by': sess.user_id.name if sess and sess.user_id else '-',
                'start_at': self._to_local_dt_str(sess.start_at) if sess and sess.start_at else '-',
                'stop_at': self._to_local_dt_str(sess.stop_at) if sess and sess.stop_at else 'Active',
                'state': sess.state if sess else '-',
                'total_orders': 0,
                'completed_orders': 0,
                'cancelled_orders': 0,
                'refunded_orders': 0,
                'covers': 0,
                'gross_sales': 0.0,
                'discounts': 0.0,
                'net_sales': 0.0,
                'tax': 0.0,
                'total_sales': 0.0,
                'payments_collected': 0.0,
            })
            row = self._extract_order_summary_row(order)
            entry['total_orders'] += 1
            if row['status_code'] == 'cancel':
                entry['cancelled_orders'] += 1
                continue
            if row['status_code'] == 'draft':
                continue
            if row['is_refund']:
                entry['refunded_orders'] += 1
                entry['net_sales'] -= abs(_safe_float(order.amount_total - order.amount_tax))
                entry['tax'] -= abs(_safe_float(order.amount_tax))
                entry['total_sales'] -= abs(_safe_float(order.amount_total))
            else:
                entry['completed_orders'] += 1
                entry['covers'] += row['covers']
                entry['gross_sales'] += row['gross_excl']
                entry['discounts'] += row['discount']
                entry['net_sales'] += _safe_float(order.amount_total - order.amount_tax)
                entry['tax'] += _safe_float(order.amount_tax)
                entry['total_sales'] += _safe_float(order.amount_total)
            entry['payments_collected'] += row['amount_paid']

        res = []
        for entry in sessions_map.values():
            for k in ('gross_sales', 'discounts', 'net_sales', 'tax', 'total_sales', 'payments_collected'):
                entry[k] = _round2(entry[k])
            res.append(entry)
        return res
