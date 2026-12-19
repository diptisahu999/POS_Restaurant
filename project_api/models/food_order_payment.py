# -*- coding: utf-8 -*-
from datetime import datetime, timedelta
import json
import logging
import random
import secrets
import string
import uuid
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)


class FoodOrderPayment(models.Model):
    _name = 'food.order.payment'
    _description = 'Food Order Payment'
    _order = 'create_date desc, id desc'

    name = fields.Char(
        string='Payment Reference',
        copy=False,
        readonly=True,
        index=True,
        default='New',
    )
    order_id = fields.Char(
        string='Order ID',
        copy=False,
        index=True,
        help='Unique external Order ID shared between Mobile App, Odoo, and PHP payment gateway',
    )
    restaurant_name = fields.Char(
        string='Restaurant Name',
        required=True,
        index=True,
    )
    food = fields.Text(
        string='Food',
        help='Ordered food items JSON list or text description',
    )
    food_summary = fields.Char(
        string='Food Items',
        compute='_compute_food_summary',
        store=True,
        help='Human-readable summary of ordered food items',
    )
    food_line_ids = fields.One2many(
        'food.order.payment.line',
        'payment_id',
        string='Food Lines',
    )
    amount_untaxed = fields.Monetary(
        string='Subtotal (Excl. GST)',
        currency_field='currency_id',
        compute='_compute_gst_totals',
        store=True,
    )
    total_gst = fields.Monetary(
        string='Total GST',
        currency_field='currency_id',
        compute='_compute_gst_totals',
        store=True,
    )
    total_amount = fields.Monetary(
        string='Total Amount',
        currency_field='currency_id',
        required=True,
        default=0.0,
    )
    payment_status = fields.Char(
        string='Payment Status',
        default='pending',
        index=True,
    )
    payment_mode = fields.Char(
        string='Payment Mode',
        index=True,
    )
    villa_name = fields.Char(
        string='Villa Name',
        index=True,
    )
    customer_address = fields.Text(
        string='Customer Address',
    )
    remark = fields.Text(
        string='Remark',
        help='Order preparation or guest remark passed from API',
    )
    pos_order_id = fields.Many2one(
        'pos.order',
        string='POS Order',
        ondelete='set null',
        index=True,
    )
    kitchen_printer_sent = fields.Boolean(
        string='Sent to Kitchen Printer',
        default=False,
        copy=False,
    )
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        default=lambda self: self.env.company,
        required=True,
    )
    currency_id = fields.Many2one(
        'res.currency',
        string='Currency',
        related='company_id.currency_id',
        readonly=True,
    )

    @api.constrains('order_id')
    def _check_unique_order_id(self):
        for rec in self:
            if rec.order_id:
                dup = self.search([
                    ('order_id', '=', rec.order_id),
                    ('id', '!=', rec.id),
                ], limit=1)
                if dup:
                    raise ValidationError(
                        _("Order ID '%s' already exists (Payment Reference: %s).") % (rec.order_id, dup.name)
                    )

    @api.model
    def _parse_food_items(self, raw_food):
        """Parse raw food text/JSON into a normalized list of item dicts when structured."""
        if not raw_food:
            return []
        data = raw_food
        if isinstance(raw_food, str):
            stripped = raw_food.strip()
            if not stripped.startswith(('[', '{')):
                return []
            try:
                data = json.loads(stripped)
            except (ValueError, TypeError):
                return []

        if isinstance(data, dict):
            data = [data]
        if not isinstance(data, list):
            return []

        return [entry for entry in data if isinstance(entry, dict)]

    @api.model
    def _extract_item_remark(self, item):
        if not isinstance(item, dict):
            return ''
        for key in ('remark', 'remarks', 'note', 'customer_note', 'guest_note'):
            val = item.get(key)
            if val not in (None, False):
                text = str(val).strip()
                if text:
                    return text
        return ''

    @api.model
    def _compute_item_tax_details(self, entry, currency=None, company=None, config=None):
        """Calculate product-wise GST rate, GST amount, subtotal, and total with GST.

        When taxes/GST are not supplied in `entry`, fetches the product from Odoo
        and calculates GST from its configured `taxes_id`.
        """
        company = company or (config.company_id if config and config.company_id else self.env.company)
        currency = currency or company.currency_id
        product = self._resolve_pos_product(entry, create_fallback=False, config=config)

        if 'price' in entry and entry.get('price') not in (None, ''):
            try:
                price_val = float(entry.get('price'))
            except (TypeError, ValueError):
                price_val = 0.0
        elif product:
            price_val = float(
                getattr(product, 'lst_price', None)
                or getattr(product.product_tmpl_id, 'list_price', 0.0)
                or 0.0
            )
        else:
            price_val = 0.0

        try:
            qty_val = float(entry.get('qty', entry.get('quantity', 1.0)) or 1.0)
        except (TypeError, ValueError):
            qty_val = 1.0

        taxes_list = entry.get('taxes') if isinstance(entry.get('taxes'), list) else []
        tax_names = [
            str(t.get('name')).strip()
            for t in taxes_list
            if isinstance(t, dict) and t.get('name')
        ]
        gst_name = ", ".join(tax_names) or str(entry.get('gst_name') or entry.get('tax_name') or '').strip()

        explicit_rate = None
        for key in ('gst_rate', 'gst', 'tax_rate', 'gst_percentage'):
            if key in entry and entry.get(key) not in (None, ''):
                try:
                    explicit_rate = float(entry.get(key))
                    break
                except (TypeError, ValueError):
                    pass

        rate_from_taxes = 0.0
        for t in taxes_list:
            if isinstance(t, dict) and t.get('amount') not in (None, ''):
                try:
                    rate_from_taxes += float(t.get('amount'))
                except (TypeError, ValueError):
                    pass

        gst_rate = explicit_rate if explicit_rate is not None else rate_from_taxes

        explicit_gst_amount = None
        for key in ('gst_amount', 'tax_amount'):
            if key in entry and entry.get(key) not in (None, ''):
                try:
                    explicit_gst_amount = float(entry.get(key))
                    break
                except (TypeError, ValueError):
                    pass

        has_explicit_tax = (
            'taxes' in entry
            or explicit_rate is not None
            or explicit_gst_amount is not None
        )

        price_include = bool(
            entry.get('price_include')
            or any(isinstance(t, dict) and t.get('price_include') for t in taxes_list)
        )

        tax_ids = []
        for t in taxes_list:
            if isinstance(t, dict) and t.get('id') not in (None, '', False):
                try:
                    tax_ids.append(int(t.get('id')))
                except (TypeError, ValueError):
                    pass

        odoo_taxes = self.env['account.tax'].sudo().browse(tax_ids).exists() if tax_ids else self.env['account.tax'].browse()
        if not has_explicit_tax and product:
            odoo_taxes = product.taxes_id.filtered(lambda t: not t.company_id or t.company_id == company)

        taxes_data = taxes_list
        if explicit_gst_amount is not None:
            gst_amount = round(explicit_gst_amount, 2)
            if price_include:
                total_with_gst = round(price_val * qty_val, 2)
                subtotal = round(total_with_gst - gst_amount, 2)
            else:
                subtotal = round(price_val * qty_val, 2)
                total_with_gst = round(subtotal + gst_amount, 2)
        elif odoo_taxes:
            tax_res = odoo_taxes.compute_all(price_val, currency, qty_val, product=product or False)
            subtotal = round(tax_res['total_excluded'], 2)
            total_with_gst = round(tax_res['total_included'], 2)
            gst_amount = round(total_with_gst - subtotal, 2)
            if not gst_name:
                gst_name = ", ".join(odoo_taxes.mapped('name'))
            if explicit_rate is None and not rate_from_taxes:
                gst_rate = sum(t.amount for t in odoo_taxes if t.amount_type == 'percent')
            if not taxes_data:
                taxes_data = [{'id': t.id, 'name': t.name, 'amount': t.amount} for t in odoo_taxes]
        elif price_include:
            total_with_gst = round(price_val * qty_val, 2)
            subtotal = round(total_with_gst / (1.0 + gst_rate / 100.0), 2) if gst_rate > 0 else total_with_gst
            gst_amount = round(total_with_gst - subtotal, 2)
        else:
            subtotal = round(price_val * qty_val, 2)
            gst_amount = round(subtotal * (gst_rate / 100.0), 2)
            total_with_gst = round(subtotal + gst_amount, 2)

        return {
            'price': round(price_val, 2),
            'qty': qty_val,
            'gst_name': gst_name,
            'gst_rate': round(gst_rate, 2),
            'gst_amount': gst_amount,
            'subtotal': subtotal,
            'total_with_gst': total_with_gst,
            'tax_ids': odoo_taxes.ids,
            'taxes_data': taxes_data,
            'template_id': int(entry.get('template_id') or (product.product_tmpl_id.id if product else 0) or 0),
            'pos_category_name': str(
                entry.get('pos_category_name')
                or (product.pos_categ_ids[:1].name if product and product.pos_categ_ids else '')
            ).strip(),
            'currency_code': str(entry.get('currency_code') or (currency.name if currency else '')).strip(),
        }

    @api.model
    def _build_food_line_commands(self, raw_food, currency=None, company=None, config=None):
        """Build One2many commands to sync food.order.payment.line from food JSON."""
        commands = [(5, 0, 0)]
        for entry in self._parse_food_items(raw_food):
            item_id = entry.get('id')
            try:
                item_id_int = int(item_id) if item_id not in (None, '', False) else 0
            except (TypeError, ValueError):
                item_id_int = 0

            tax_info = self._compute_item_tax_details(entry, currency=currency, company=company, config=config)
            name_val = str(entry.get('name') or entry.get('display_name') or f"Item #{item_id_int or '?'}").strip()

            commands.append((0, 0, {
                'item_id': item_id_int,
                'template_id': tax_info['template_id'],
                'name': name_val,
                'pos_category_name': tax_info['pos_category_name'],
                'remark': self._extract_item_remark(entry),
                'price': tax_info['price'],
                'qty': tax_info['qty'],
                'currency_code': tax_info['currency_code'],
                'gst_name': tax_info['gst_name'],
                'gst_rate': tax_info['gst_rate'],
                'gst_amount': tax_info['gst_amount'],
                'subtotal': tax_info['subtotal'],
                'total_with_gst': tax_info['total_with_gst'],
            }))
        return commands

    @api.depends('food_line_ids.subtotal', 'food_line_ids.gst_amount')
    def _compute_gst_totals(self):
        for rec in self:
            rec.amount_untaxed = round(sum(rec.food_line_ids.mapped('subtotal')), 2)
            rec.total_gst = round(sum(rec.food_line_ids.mapped('gst_amount')), 2)

    @api.depends('food')
    def _compute_food_summary(self):
        for rec in self:
            items = rec._parse_food_items(rec.food)
            if items:
                parts = []
                for item in items:
                    name = str(item.get('name') or f"ID {item.get('id', '')}").strip()
                    cat = str(item.get('pos_category_name') or '').strip()
                    curr = str(item.get('currency_code') or '').strip()
                    tax_info = rec._compute_item_tax_details(item, currency=rec.currency_id)

                    prefix = f"{tax_info['qty']}x " if tax_info['qty'] != 1.0 else ""
                    meta = []
                    if cat:
                        meta.append(cat)
                    meta.append(f"{curr} {tax_info['price']}".strip())
                    if tax_info['gst_rate'] or tax_info['gst_amount']:
                        meta.append(f"GST {tax_info['gst_rate']}%: {curr} {tax_info['gst_amount']}".strip())
                    suffix = f" ({' | '.join(meta)})" if meta else ""
                    parts.append(f"{prefix}{name}{suffix}")
                rec.food_summary = ", ".join(parts)
            else:
                rec.food_summary = (rec.food or '').strip()

    # --------------------------------------------------------------------------
    # POS ORDER SYNC (ADDS ENTRY ROW IN POS UI ORDERS SCREEN)
    # --------------------------------------------------------------------------
    @api.model
    def _resolve_config_by_name_or_id(self, restaurant_name=None, config_id=None, strict=False):
        PosConfig = self.env['pos.config'].sudo()
        if config_id not in (None, '', False):
            cfg = PosConfig.browse(int(config_id))
            if cfg.exists():
                return cfg
            raise ValidationError(_("POS outlet with ID %s not found.") % config_id)
        if restaurant_name:
            name_str = str(restaurant_name).strip()
            cfg = PosConfig.search([('name', '=ilike', name_str)], limit=1)
            if cfg:
                return cfg
            if not strict:
                cfg = PosConfig.search([('name', 'ilike', name_str)], limit=1)
                if cfg:
                    return cfg
                return self.env['pos.order'].sudo()._get_ird_pos_config()
            raise ValidationError(_("POS outlet '%s' not found.") % name_str)
        if strict:
            raise ValidationError(_("POS outlet ('restaurant_name' or 'pos_config_id') is required."))
        return self.env['pos.order'].sudo()._get_ird_pos_config()

    def _resolve_pos_config(self, config_id=None):
        return self._resolve_config_by_name_or_id(
            restaurant_name=self.restaurant_name,
            config_id=config_id,
        )

    @api.model
    def _validate_food_items_for_config(self, items, config):
        """Ensure every food item exists, matches its ID/name, and is available in the target POS outlet."""
        if not config or not items:
            return True
        for item in items:
            if not isinstance(item, dict):
                raise ValidationError(
                    _("Each food item must be an object with 'id' or 'name'.")
                )
            prod = self._resolve_pos_product(item, create_fallback=False, config=config)
            if prod:
                continue

            has_id = item.get('id') not in (None, '', False) or item.get('template_id') not in (None, '', False)
            item_name = str(item.get('name') or item.get('display_name') or '').strip()
            if has_id and item_name:
                item_without_name = {k: v for k, v in item.items() if k not in ('name', 'display_name')}
                id_prod = self._resolve_pos_product(item_without_name, create_fallback=False, config=config)
                if id_prod:
                    raise ValidationError(
                        _("Food item name '%s' does not match product ID %s ('%s').")
                        % (item_name, item.get('id') or item.get('template_id'), id_prod.display_name)
                    )

            catalog_prod = self._resolve_pos_product(item, create_fallback=False, config=None)
            if catalog_prod:
                raise ValidationError(
                    _("Product '%s' is not available in '%s' outlet.")
                    % (catalog_prod.display_name, config.name)
                )
            item_label = item_name or item.get('id') or 'Unknown'
            raise ValidationError(
                _("Product '%s' (ID: %s) not found or not available in '%s' outlet.")
                % (item_label, item.get('id') or '-', config.name)
            )
        return True

    @api.model
    def _validate_food_for_config(self, raw_food, config):
        """Validate raw food payload (JSON items or plain text) against the target POS outlet."""
        if not config or not raw_food:
            return True
        items = self._parse_food_items(raw_food)
        if items:
            return self._validate_food_items_for_config(items, config)
        if isinstance(raw_food, str):
            stripped = raw_food.strip()
            if not stripped:
                return True
            if stripped.startswith(('[', '{')):
                raise ValidationError(_("Field 'food' must contain at least one valid item."))
            return self._validate_food_items_for_config([{'name': stripped}], config)
        raise ValidationError(_("Field 'food' must be a valid list of food items."))

    def _resolve_pos_table(self, config, villa_name):
        if not config or not config.module_pos_restaurant or not villa_name or 'restaurant.table' not in self.env:
            return False
        Table = self.env['restaurant.table'].sudo()
        clean_digits = ''.join(filter(str.isdigit, str(villa_name)))
        table_num = int(clean_digits) if clean_digits else None
        if table_num is None:
            return False

        if config.floor_ids:
            return Table.search([
                ('floor_id', 'in', config.floor_ids.ids),
                ('table_number', '=', table_num),
                ('active', '=', True),
            ], limit=1)

        return False

    def _get_pos_product_domain(self, config):
        Product = self.env['product.product'].sudo()
        domain = [
            ('active', '=', True),
            ('sale_ok', '=', True),
            ('available_in_pos', '=', True),
            '|', ('default_code', '=', False), ('default_code', '!=', 'API_FOOD_ITEM'),
        ]
        if 'is_one_time' in Product._fields:
            domain.append(('is_one_time', '=', False))
        if config:
            if config.company_id:
                domain.extend(['|', ('company_id', '=', False), ('company_id', '=', config.company_id.id)])
            if 'pos_config_ids' in self.env['product.template']._fields:
                domain.extend([
                    '|',
                    ('product_tmpl_id.pos_config_ids', '=', False),
                    ('product_tmpl_id.pos_config_ids', 'in', [config.id]),
                ])
        return domain

    def _is_product_loaded_in_pos(self, product, config):
        if not product or not product.exists() or not product.active:
            return False
        if product.default_code == 'API_FOOD_ITEM':
            return False
        tmpl = product.product_tmpl_id
        if not tmpl or not tmpl.exists() or not tmpl.active or not tmpl.sale_ok or not tmpl.available_in_pos:
            return False
        if getattr(tmpl, 'is_one_time', False):
            return False
        if config:
            if config.company_id and tmpl.company_id and tmpl.company_id != config.company_id:
                return False
            if 'pos_config_ids' in tmpl._fields and tmpl.pos_config_ids and config.id not in tmpl.pos_config_ids.ids:
                return False
        return True

    def _resolve_pos_product(self, item, create_fallback=True, config=None):
        Product = self.env['product.product'].sudo()
        Template = self.env['product.template'].sudo()
        name = str(item.get('name') or item.get('display_name') or '').strip()

        def _valid(prod):
            return self._is_product_loaded_in_pos(prod, config) if config else (
                prod.exists() and prod.active and prod.available_in_pos
            )

        def _matches_name(prod):
            if 'name' in item and item.get('name') not in (None, False) and not name:
                return False
            if not name:
                return True
            lname = name.lower()
            candidates = {
                (prod.name or '').strip().lower(),
                (prod.display_name or '').strip().lower(),
                (prod.product_tmpl_id.name or '').strip().lower(),
            }
            candidates.discard('')
            return lname in candidates

        item_id = item.get('id')
        tmpl_id = item.get('template_id')
        has_explicit_id = (
            item_id not in (None, '', False)
            or tmpl_id not in (None, '', False)
        )

        item_id_product_exists = False
        if item_id not in (None, '', False):
            try:
                prod = Product.browse(int(item_id))
                item_id_product_exists = prod.exists()
                if _valid(prod) and _matches_name(prod):
                    if tmpl_id in (None, '', False) or prod.product_tmpl_id.id == int(tmpl_id):
                        return prod
            except (TypeError, ValueError):
                pass

        if tmpl_id not in (None, '', False) and not item_id_product_exists:
            try:
                tmpl = Template.browse(int(tmpl_id))
                if tmpl.exists() and tmpl.product_variant_ids:
                    cand = tmpl.product_variant_ids[:1]
                    if _valid(cand) and _matches_name(cand):
                        return cand
            except (TypeError, ValueError):
                pass

        if item_id not in (None, '', False) and not tmpl_id and not item_id_product_exists:
            try:
                tmpl = Template.browse(int(item_id))
                if tmpl.exists() and tmpl.product_variant_ids:
                    cand = tmpl.product_variant_ids[:1]
                    if _valid(cand) and _matches_name(cand):
                        return cand
            except (TypeError, ValueError):
                pass

        if not has_explicit_id and name:
            pos_domain = self._get_pos_product_domain(config)
            prod = Product.search([('name', '=ilike', name)] + pos_domain, limit=1)
            if prod:
                return prod

        if not create_fallback:
            return Product.browse()

        fallback = Product.search([('default_code', '=', 'API_FOOD_ITEM'), ('active', '=', True)], limit=1)
        if not fallback:
            fallback_vals = {
                'name': 'API Food Item',
                'default_code': 'API_FOOD_ITEM',
                'type': 'service',
                'sale_ok': True,
                'available_in_pos': True,
                'list_price': 0.0,
            }
            if config and config.limit_categories and config.iface_available_categ_ids:
                fallback_vals['pos_categ_ids'] = [(6, 0, [config.iface_available_categ_ids[0].id])]
            fallback = Product.create(fallback_vals)
        elif config and config.limit_categories and config.iface_available_categ_ids:
            allowed_cat_ids = set(self.env['pos.category'].sudo().search([
                ('id', 'child_of', config.iface_available_categ_ids.ids)
            ]).ids)
            if not (set(fallback.product_tmpl_id.pos_categ_ids.ids) & allowed_cat_ids):
                fallback.product_tmpl_id.write({
                    'pos_categ_ids': [(4, config.iface_available_categ_ids[0].id)]
                })

        if config and not self._is_product_loaded_in_pos(fallback, config):
            any_pos_prod = Product.search(self._get_pos_product_domain(config), limit=1)
            if any_pos_prod:
                return any_pos_prod
        return fallback

    def _build_pos_order_note(self):
        parts = []
        if self.order_id:
            parts.append(f"Order ID: {self.order_id}")
        if self.restaurant_name:
            parts.append(f"Restaurant: {self.restaurant_name}")
        if self.villa_name:
            parts.append(f"Villa: {self.villa_name}")
        if self.payment_status:
            pay_info = f"Payment: {self.payment_status}"
            if self.payment_mode:
                pay_info += f" ({self.payment_mode})"
            parts.append(pay_info)
        if self.customer_address:
            parts.append(f"Address: {self.customer_address}")
        if self.remark:
            parts.append(f"Remark: {self.remark}")
        return " | ".join(parts)

    def _populate_pos_order_lines(self, order):
        PosOrderLine = self.env['pos.order.line'].sudo()
        company = order.company_id or self.env.company
        currency = order.currency_id or company.currency_id

        items = self._parse_food_items(self.food)
        total_tax = 0.0
        total_incl = 0.0
        kitchen_round_lines = []

        if items:
            order_remark = (self.remark or '').strip()
            for item in items:
                tax_info = self._compute_item_tax_details(item, currency=currency, company=company, config=order.config_id)
                product = self._resolve_pos_product(item, create_fallback=True, config=order.config_id)
                item_name = str(item.get('name') or item.get('display_name') or product.display_name).strip()
                item_note = self._extract_item_remark(item) or order_remark
                tax_ids = tax_info['tax_ids']

                line_vals = {
                    'order_id': order.id,
                    'product_id': product.id,
                    'name': item_name,
                    'qty': tax_info['qty'],
                    'price_unit': tax_info['price'],
                    'price_subtotal': tax_info['subtotal'],
                    'price_subtotal_incl': tax_info['total_with_gst'],
                    'tax_ids': [(6, 0, tax_ids)],
                    'customer_note': item_note,
                    'guest_note': item_note,
                }
                if 'full_product_name' in PosOrderLine._fields:
                    line_vals['full_product_name'] = item_name
                if 'uuid' in PosOrderLine._fields:
                    line_vals['uuid'] = str(uuid.uuid4())
                if 'price_type' in PosOrderLine._fields:
                    line_vals['price_type'] = 'original'
                if 'discount' in PosOrderLine._fields:
                    line_vals['discount'] = 0.0
                if 'price_extra' in PosOrderLine._fields:
                    line_vals['price_extra'] = 0.0

                PosOrderLine.create(line_vals)

                total_tax += tax_info['gst_amount']
                total_incl += tax_info['total_with_gst']

                kitchen_round_lines.append({
                    'product_id': product.id,
                    'product_name': item_name,
                    'pos_category_id': product.pos_categ_ids[:1].id if product.pos_categ_ids else False,
                    'category_name': str(item.get('pos_category_name') or (product.pos_categ_ids[:1].name if product.pos_categ_ids else 'General')),
                    'qty': tax_info['qty'],
                    'note': item_note,
                })
        else:
            product = self._resolve_pos_product({'name': self.food or 'Food Order'}, create_fallback=True, config=order.config_id)
            item_name = (self.food or 'Food Order').strip()
            amount = round(float(self.total_amount or 0.0), 2)
            order_remark = (self.remark or '').strip()
            line_vals = {
                'order_id': order.id,
                'product_id': product.id,
                'name': item_name,
                'qty': 1.0,
                'price_unit': amount,
                'price_subtotal': amount,
                'price_subtotal_incl': amount,
                'tax_ids': [(6, 0, [])],
                'customer_note': order_remark,
                'guest_note': order_remark,
            }
            if 'full_product_name' in PosOrderLine._fields:
                line_vals['full_product_name'] = item_name
            if 'uuid' in PosOrderLine._fields:
                line_vals['uuid'] = str(uuid.uuid4())
            PosOrderLine.create(line_vals)
            total_incl = amount

            kitchen_round_lines.append({
                'product_id': product.id,
                'product_name': item_name,
                'pos_category_id': product.pos_categ_ids[:1].id if product.pos_categ_ids else False,
                'category_name': product.pos_categ_ids[:1].name if product.pos_categ_ids else 'General',
                'qty': 1.0,
                'note': order_remark,
            })

        final_total = round(float(self.total_amount), 2) if self.total_amount else round(total_incl, 2)
        order.write({
            'amount_tax': round(total_tax, 2),
            'amount_total': final_total,
        })

        if 'pos.kitchen.round' in self.env and kitchen_round_lines:
            order.kitchen_round_ids.unlink()
            round_rec = self.env['pos.kitchen.round'].sudo().create({
                'order_id': order.id,
                'sequence': 0,
                'round_type': 'order',
                'is_ready': False,
            })
            for kline in kitchen_round_lines:
                kline['round_id'] = round_rec.id
                self.env['pos.kitchen.round.line'].sudo().create(kline)
            order.write({
                'is_sent_to_kitchen': True,
                'kitchen_state': 'pending',
            })
            if hasattr(order, '_compute_kitchen_order_lines_summary'):
                order._compute_kitchen_order_lines_summary()

    def _format_internal_note(self, note_text):
        return '[]'

    def _default_preparation_change(self):
        return json.dumps({
            'lines': {},
            'metadata': {},
            'general_customer_note': '',
            'internal_note': '',
        })

    @api.model
    def _is_paid_status(self, status_val):
        return (status_val or '').strip().lower() in ('paid', 'completed', 'success', 'settled')

    def _resolve_pos_payment_method(self, order):
        config = order.config_id
        methods = config.payment_method_ids if config else self.env['pos.payment.method'].browse()
        mode = (self.payment_mode or '').strip()
        if mode and methods:
            matched = methods.filtered(lambda m: mode.lower() in (m.name or '').lower())
            if matched:
                return matched[:1]
        if methods:
            return methods[:1]
        return self.env['pos.payment.method'].sudo().search([('company_id', '=', order.company_id.id)], limit=1)

    def _settle_linked_pos_order(self, order):
        """Record POS payment and transition draft POS order to 'paid' so it leaves the Active/Ongoing list."""
        self.ensure_one()
        if not order or not order.exists() or order.state != 'draft':
            return False

        PosPayment = self.env['pos.payment'].sudo()
        total_due = round(float(order.amount_total or self.total_amount or 0.0), 2)
        already_paid = round(sum(order.payment_ids.mapped('amount')), 2)
        remaining = round(total_due - already_paid, 2)

        if remaining > 0.0:
            pm = self._resolve_pos_payment_method(order)
            if pm:
                pay_vals = {
                    'pos_order_id': order.id,
                    'amount': remaining,
                    'payment_method_id': pm.id,
                    'session_id': order.session_id.id,
                    'payment_date': fields.Datetime.now(),
                    'name': self.name or order.pos_reference or 'App Payment',
                }
                if 'company_id' in PosPayment._fields:
                    pay_vals['company_id'] = order.company_id.id
                PosPayment.create(pay_vals)

        order.write({
            'amount_paid': total_due,
            'amount_return': 0.0,
        })
        try:
            with self.env.cr.savepoint():
                order.action_pos_order_paid()
        except Exception:
            if order.state == 'draft':
                order.write({'state': 'paid'})
        self._dispatch_to_kitchen_printer(order)
        return True

    def _dispatch_to_kitchen_printer(self, order):
        """Send paid POS order to configured Kitchen Network Printers & Kitchen Printer Dashboard."""
        self.ensure_one()
        if not order or not order.exists():
            return False
        if self.kitchen_printer_sent:
            return False
        if 'pos.kitchen.printer.log' in self.env:
            existing_log = self.env['pos.kitchen.printer.log'].sudo().search([
                ('order_id', '=', order.id),
            ], limit=1)
            if existing_log:
                self.with_context(skip_pos_sync=True).write({'kitchen_printer_sent': True})
                return False
        if not hasattr(order, '_print_to_kitchen_network_printers'):
            return False
        try:
            with self.env.cr.savepoint():
                if self.villa_name and not order.table_id and 'table_stand_number' in order._fields and not order.table_stand_number:
                    order.write({'table_stand_number': self.villa_name})
                res = order._print_to_kitchen_network_printers()
                log_count = 0
                if 'pos.kitchen.printer.log' in self.env:
                    log_count = self.env['pos.kitchen.printer.log'].sudo().search_count([
                        ('order_id', '=', order.id),
                    ])
                if log_count > 0:
                    self.with_context(skip_pos_sync=True).write({'kitchen_printer_sent': True})
                    return True
                _logger.info(
                    "Order %s (%s) dispatched to kitchen printer with 0 matching printer logs (items=%s, result=%s). "
                    "Assign the product(s) or their category to a network printer in Kitchen Printer -> Printers Configuration.",
                    self.order_id or self.name,
                    order.name,
                    [(l.product_id.id, l.product_id.display_name) for l in order.lines],
                    res,
                )
                return False
        except Exception as e:
            _logger.warning("Failed to dispatch order %s to kitchen printer: %s", order.name, e)
            return False

    def _sync_to_pos_order(self, create_mode=True, rebuild_lines=True):
        """Create or update the linked draft POS order so it shows in POS UI Orders list."""
        self.ensure_one()
        PosOrder = self.env['pos.order'].sudo()
        config_id_ctx = self.env.context.get('ird_pos_config_id')
        note_text = self._build_pos_order_note()
        internal_note_json = self._format_internal_note(note_text)

        if create_mode and not self.pos_order_id:
            config = self._resolve_pos_config(config_id=config_id_ctx)
            if not config:
                return False
            session = PosOrder._get_or_create_open_session(config)
            company = config.company_id or self.company_id or self.env.company
            pricelist = config.pricelist_id
            matched_table = self._resolve_pos_table(config, self.villa_name)

            last_order = PosOrder.search([('session_id', '=', session.id)], order='sequence_number desc, id desc', limit=1)
            next_seq = (getattr(last_order, 'sequence_number', 0) or 0) + 1
            pos_ref = f"{session.id:03d}-{config.id}-{next_seq:06d}"
            tracking_num = f"{config.id}{next_seq:03d}"

            order_vals = {
                'name': self.name or pos_ref,
                'pos_reference': pos_ref,
                'session_id': session.id,
                'config_id': config.id,
                'company_id': company.id,
                'user_id': session.user_id.id or self.env.uid,
                'pricelist_id': pricelist.id if pricelist else False,
                'state': 'draft',
                'date_order': fields.Datetime.now(),
                'room_number': self.villa_name or '',
                'is_app_order': True,
                'order_source': 'app',
                'app_order_ref': self.order_id or self.name,
                'guest_notes': note_text,
                'table_id': matched_table.id if matched_table else False,
                'amount_paid': 0.0,
                'amount_return': 0.0,
                'amount_tax': 0.0,
                'amount_total': 0.0,
            }
            if 'preset_id' in PosOrder._fields and getattr(config, 'default_preset_id', False):
                order_vals['preset_id'] = config.default_preset_id.id
            if 'fiscal_position_id' in PosOrder._fields and getattr(config, 'default_fiscal_position_id', False):
                order_vals['fiscal_position_id'] = config.default_fiscal_position_id.id
            if 'last_order_preparation_change' in PosOrder._fields:
                order_vals['last_order_preparation_change'] = self._default_preparation_change()
            if 'general_customer_note' in PosOrder._fields:
                order_vals['general_customer_note'] = note_text
            if 'internal_note' in PosOrder._fields:
                order_vals['internal_note'] = internal_note_json
            if 'uuid' in PosOrder._fields:
                order_vals['uuid'] = str(uuid.uuid4())
            if 'sequence_number' in PosOrder._fields:
                order_vals['sequence_number'] = next_seq
            if 'tracking_number' in PosOrder._fields:
                order_vals['tracking_number'] = tracking_num
            if 'floating_order_name' in PosOrder._fields and not matched_table:
                order_vals['floating_order_name'] = self.villa_name or self.restaurant_name or self.name
            if 'table_stand_number' in PosOrder._fields and not matched_table and self.villa_name:
                order_vals['table_stand_number'] = self.villa_name

            order = PosOrder.create(order_vals)
            self.pos_order_id = order.id
            self._populate_pos_order_lines(order)
            if self._is_paid_status(self.payment_status):
                self._settle_linked_pos_order(order)
            return order

        order = self.pos_order_id
        if order and order.exists() and order.state == 'draft':
            update_vals = {
                'room_number': self.villa_name or '',
                'guest_notes': note_text,
            }
            if 'general_customer_note' in PosOrder._fields:
                update_vals['general_customer_note'] = note_text
            if 'internal_note' in PosOrder._fields:
                update_vals['internal_note'] = internal_note_json
            if 'floating_order_name' in PosOrder._fields and not order.table_id:
                update_vals['floating_order_name'] = self.villa_name or self.restaurant_name or self.name
            if 'table_stand_number' in PosOrder._fields and not order.table_id and self.villa_name:
                update_vals['table_stand_number'] = self.villa_name
            order.write(update_vals)
            if rebuild_lines:
                order.lines.unlink()
                self._populate_pos_order_lines(order)
            if self._is_paid_status(self.payment_status):
                self._settle_linked_pos_order(order)
            return order

        return False

    @api.model
    def _generate_unique_order_id(self, reserved=None):
        """Generate a unique non-repeating 10-character random external order_id."""
        reserved = reserved if reserved is not None else set()
        alphabet = string.ascii_lowercase + string.digits
        PosOrder = self.env['pos.order'].sudo()
        while True:
            candidate = ''.join(secrets.choice(alphabet) for _ in range(10))
            if (
                candidate not in reserved
                and not self.sudo().search([('order_id', '=', candidate)], limit=1)
                and not PosOrder.search([('app_order_ref', '=', candidate)], limit=1)
            ):
                reserved.add(candidate)
                return candidate

    @api.model_create_multi
    def create(self, vals_list):
        date_str = datetime.now().strftime('%Y%m%d')
        reserved_order_ids = set()
        for vals in vals_list:
            if not vals.get('name') or vals.get('name') == 'New':
                vals['name'] = f"FOP-{date_str}-{random.randint(1000, 9999)}"
            if not vals.get('order_id') or not str(vals.get('order_id')).strip():
                vals['order_id'] = self._generate_unique_order_id(reserved=reserved_order_ids)
            else:
                vals['order_id'] = str(vals['order_id']).strip()
                reserved_order_ids.add(vals['order_id'])
            cfg = self._resolve_config_by_name_or_id(
                restaurant_name=vals.get('restaurant_name'),
                config_id=self.env.context.get('ird_pos_config_id'),
                strict=not self.env.context.get('skip_outlet_validation'),
            )
            if not self.env.context.get('skip_outlet_validation') and vals.get('food'):
                self._validate_food_for_config(vals.get('food'), cfg)
            if 'food' in vals and 'food_line_ids' not in vals:
                company = self.env['res.company'].browse(vals['company_id']) if vals.get('company_id') else (cfg.company_id if cfg else self.env.company)
                vals['food_line_ids'] = self._build_food_line_commands(
                    vals.get('food'),
                    currency=company.currency_id,
                    company=company,
                    config=cfg,
                )
        records = super().create(vals_list)
        if not self.env.context.get('skip_pos_sync'):
            for rec in records:
                if not rec.pos_order_id:
                    rec.with_context(skip_pos_sync=True)._sync_to_pos_order(create_mode=True)
        return records

    def _resolve_target_config_for_write(self, vals, strict=False):
        self.ensure_one()
        config_id_ctx = self.env.context.get('ird_pos_config_id')
        if 'restaurant_name' in vals or config_id_ctx:
            return self._resolve_config_by_name_or_id(
                restaurant_name=vals.get('restaurant_name') or self.restaurant_name,
                config_id=config_id_ctx,
                strict=strict,
            )
        return self.pos_order_id.config_id or self._resolve_config_by_name_or_id(
            restaurant_name=self.restaurant_name,
            strict=strict,
        )

    def write(self, vals):
        validate_outlet = (
            ('food' in vals or 'restaurant_name' in vals)
            and not self.env.context.get('skip_outlet_validation')
        )
        rebuild_food_lines = 'food' in vals and 'food_line_ids' not in vals

        if validate_outlet or rebuild_food_lines:
            for rec in self:
                cfg = rec._resolve_target_config_for_write(vals, strict=validate_outlet)
                if validate_outlet:
                    food_to_validate = vals.get('food') if 'food' in vals else rec.food
                    if food_to_validate:
                        rec._validate_food_for_config(food_to_validate, cfg)
                if rebuild_food_lines:
                    rec_vals = dict(vals)
                    rec_vals['food_line_ids'] = self._build_food_line_commands(
                        vals.get('food'),
                        currency=rec.currency_id,
                        company=rec.company_id,
                        config=cfg,
                    )
                    super(FoodOrderPayment, rec).write(rec_vals)
                else:
                    super(FoodOrderPayment, rec).write(vals)
        else:
            super().write(vals)

        if not self.env.context.get('skip_pos_sync'):
            rebuild_lines = any(k in vals for k in ('food', 'total_amount', 'remark'))
            for rec in self:
                if rec.pos_order_id and rec.pos_order_id.state == 'draft':
                    rec.with_context(skip_pos_sync=True)._sync_to_pos_order(
                        create_mode=False,
                        rebuild_lines=rebuild_lines,
                    )
                elif rec.pos_order_id and rec._is_paid_status(rec.payment_status) and not rec.kitchen_printer_sent:
                    rec.with_context(skip_pos_sync=True)._dispatch_to_kitchen_printer(rec.pos_order_id)
                elif not rec.pos_order_id:
                    rec.with_context(skip_pos_sync=True)._sync_to_pos_order(create_mode=True)
        return True

    @api.model
    def _get_unpaid_expiry_minutes(self):
        """Return configured expiry timeout in minutes (default 120; <= 0 disables auto-deletion)."""
        param = self.env['ir.config_parameter'].sudo().get_param(
            'project_api.ird_unpaid_expiry_minutes'
        )
        if param in (None, False, ''):
            return 120
        try:
            return int(param)
        except (TypeError, ValueError):
            return 120

    @api.model
    def _cleanup_expired_unpaid_orders(self, minutes=None):
        """Delete unpaid food order payment records (and their draft POS orders) older than `minutes` minutes."""
        if self.env.context.get('skip_expired_cleanup') or getattr(self.env.cr, 'readonly', False):
            return 0
        if minutes is None:
            minutes = self._get_unpaid_expiry_minutes()
        if minutes <= 0:
            return 0
        cutoff = fields.Datetime.now() - timedelta(minutes=minutes)
        Payment = self.sudo().with_context(skip_expired_cleanup=True)
        candidates = Payment.search([('create_date', '<=', cutoff)])
        expired = candidates.filtered(
            lambda rec: not rec._is_paid_status(rec.payment_status)
            and (not rec.pos_order_id or rec.pos_order_id.state in ('draft', 'cancel'))
        )
        if not expired:
            return 0

        deleted_count = 0
        for rec in expired:
            order = rec.pos_order_id
            rec_ref = rec.order_id or rec.name or str(rec.id)
            try:
                with self.env.cr.savepoint():
                    rec.unlink()
                    if order and order.exists() and order.state in ('draft', 'cancel'):
                        if order.state == 'draft':
                            order.action_pos_order_cancel()
                        order.unlink()
                    deleted_count += 1
                    _logger.info(
                        "Deleted expired unpaid food order payment '%s' (older than %s minutes).",
                        rec_ref, minutes,
                    )
            except Exception as e:
                _logger.warning(
                    "Failed to delete expired unpaid food order payment '%s': %s",
                    rec_ref, e,
                )
        return deleted_count

    @api.model
    def _cron_cleanup_expired_unpaid_orders(self):
        return self._cleanup_expired_unpaid_orders()

    @api.model
    def web_search_read(self, domain, specification, offset=0, limit=None, order=None, count_limit=None):
        self._cleanup_expired_unpaid_orders()
        return super().web_search_read(
            domain, specification, offset=offset, limit=limit, order=order, count_limit=count_limit
        )

    web_search_read._readonly = False

    def _deserialize_food(self):
        self.ensure_one()
        raw = self.food or ''
        stripped = raw.strip()
        if stripped.startswith(('[', '{')):
            try:
                parsed = json.loads(stripped)
                if isinstance(parsed, dict):
                    parsed = [parsed]
                if isinstance(parsed, list):
                    cfg = self.pos_order_id.config_id or self._resolve_config_by_name_or_id(restaurant_name=self.restaurant_name)
                    enriched = []
                    for item in parsed:
                        if isinstance(item, dict):
                            item_copy = dict(item)
                            tax_info = self._compute_item_tax_details(
                                item_copy,
                                currency=self.currency_id,
                                company=self.company_id,
                                config=cfg,
                            )
                            item_copy.setdefault('qty', tax_info['qty'])
                            if tax_info['template_id'] and not item_copy.get('template_id'):
                                item_copy['template_id'] = tax_info['template_id']
                            if tax_info['pos_category_name'] and not item_copy.get('pos_category_name'):
                                item_copy['pos_category_name'] = tax_info['pos_category_name']
                            if tax_info['currency_code'] and not item_copy.get('currency_code'):
                                item_copy['currency_code'] = tax_info['currency_code']
                            if tax_info['taxes_data'] and 'taxes' not in item_copy:
                                item_copy['taxes'] = tax_info['taxes_data']
                            item_copy['price'] = tax_info['price']
                            item_copy['remark'] = self._extract_item_remark(item_copy)
                            item_copy['gst_name'] = tax_info['gst_name']
                            item_copy['gst_rate'] = tax_info['gst_rate']
                            item_copy['gst_amount'] = tax_info['gst_amount']
                            item_copy['subtotal'] = tax_info['subtotal']
                            item_copy['total_with_gst'] = tax_info['total_with_gst']
                            enriched.append(item_copy)
                        else:
                            enriched.append(item)
                    return enriched
                return parsed
            except (ValueError, TypeError):
                pass
        return raw

    def _format_local_datetime(self, dt):
        """Convert a naive UTC Odoo datetime to the company/user local timezone string."""
        self.ensure_one()
        if not dt:
            return None
        tz_name = (
            self.env.context.get('tz')
            or self.company_id.partner_id.tz
            or (self.env.user.tz if not self.env.user._is_public() else False)
            or 'Asia/Kolkata'
        )
        local_dt = fields.Datetime.context_timestamp(self.with_context(tz=tz_name), dt)
        return local_dt.strftime('%Y-%m-%d %H:%M:%S')

    def to_api_dict(self):
        self.ensure_one()
        order = self.pos_order_id
        return {
            'id': self.id,
            'order_id': self.order_id or '',
            'reference': self.name,
            'restaurant_name': self.restaurant_name or '',
            'food': self._deserialize_food(),
            'amount_untaxed': round(float(self.amount_untaxed or 0.0), 2),
            'total_gst': round(float(self.total_gst or 0.0), 2),
            'total_amount': round(float(self.total_amount or 0.0), 2),
            'payment_status': self.payment_status or '',
            'payment_mode': self.payment_mode or '',
            'villa_name': self.villa_name or '',
            'customer_address': self.customer_address or '',
            'remark': self.remark or '',
            'pos_order_id': order.id if order else None,
            'pos_order_reference': order.pos_reference if order else None,
            'tracking_number': getattr(order, 'tracking_number', None) if order else None,
            'kitchen_printer_sent': bool(self.kitchen_printer_sent),
            'currency_code': self.currency_id.name if self.currency_id else None,
            'currency_symbol': self.currency_id.symbol if self.currency_id else None,
            'created_at': self._format_local_datetime(self.create_date),
            'updated_at': self._format_local_datetime(self.write_date),
        }


class FoodOrderPaymentLine(models.Model):
    _name = 'food.order.payment.line'
    _description = 'Food Order Payment Line'
    _order = 'id asc'

    payment_id = fields.Many2one(
        'food.order.payment',
        string='Food Order Payment',
        required=True,
        ondelete='cascade',
        index=True,
    )
    item_id = fields.Integer(string='Food ID')
    template_id = fields.Integer(string='Template ID')
    name = fields.Char(string='Food Name', required=True)
    pos_category_name = fields.Char(string='Category')
    remark = fields.Char(string='Remark')
    price = fields.Float(string='Price', digits=(16, 2), default=0.0)
    qty = fields.Float(string='Qty', digits=(16, 2), default=1.0)
    currency_code = fields.Char(string='Currency Code')
    gst_name = fields.Char(string='GST')
    gst_rate = fields.Float(string='GST %', digits=(16, 2), default=0.0)
    gst_amount = fields.Float(string='GST Amount', digits=(16, 2), default=0.0)
    subtotal = fields.Float(string='Subtotal (Excl. GST)', digits=(16, 2), default=0.0)
    total_with_gst = fields.Float(string='Total (Incl. GST)', digits=(16, 2), default=0.0)
