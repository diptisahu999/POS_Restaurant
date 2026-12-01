# -*- coding: utf-8 -*-
from datetime import datetime
import json
import random
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError, UserError


class PosOrder(models.Model):
    _inherit = 'pos.order'

    @api.model
    def _load_pos_data_domain(self, data, config):
        if 'is_app_order' in self._fields:
            try:
                with self.env.cr.savepoint():
                    app_orders = self.sudo().search([('is_app_order', '=', True)])
                    default_prep = json.dumps({
                        'lines': {},
                        'metadata': {},
                        'general_customer_note': '',
                        'internal_note': '',
                    })
                    for order in app_orders:
                        fix_vals = {}
                        if 'internal_note' in self._fields and order.internal_note:
                            raw = (order.internal_note or '').strip()
                            if raw and not raw.startswith('['):
                                fix_vals['internal_note'] = '[]'
                        if 'last_order_preparation_change' in self._fields:
                            raw_prep = (order.last_order_preparation_change or '').strip()
                            needs_prep_fix = not raw_prep
                            if not needs_prep_fix:
                                try:
                                    parsed = json.loads(raw_prep)
                                    if not isinstance(parsed, dict) or not isinstance(parsed.get('lines'), dict):
                                        needs_prep_fix = True
                                except (ValueError, TypeError):
                                    needs_prep_fix = True
                            if needs_prep_fix:
                                fix_vals['last_order_preparation_change'] = default_prep
                        if fix_vals:
                            order.write(fix_vals)
                    if 'food.order.payment' in self.env:
                        FoodPayment = self.env['food.order.payment'].sudo()
                        paid_records = FoodPayment.search([
                            ('pos_order_id', '!=', False),
                            ('pos_order_id.state', '=', 'draft'),
                        ])
                        for rec in paid_records:
                            if rec._is_paid_status(rec.payment_status):
                                rec.with_context(skip_pos_sync=True)._settle_linked_pos_order(rec.pos_order_id)

                        # Repair any draft app order lines pointing to a product not loaded in this POS config
                        cfg = self.env['pos.config'].sudo().browse(config) if isinstance(config, int) else config
                        if cfg and cfg.exists():
                            Product = self.env['product.product'].sudo()
                            pos_domain = FoodPayment._get_pos_product_domain(cfg)
                            loaded_prod_ids = set(Product.search(pos_domain).ids)
                            draft_app_orders = self.sudo().search([
                                ('is_app_order', '=', True),
                                ('state', '=', 'draft'),
                                ('config_id', '=', cfg.id),
                            ])
                            for order in draft_app_orders:
                                for line in order.lines:
                                    if not line.product_id or line.product_id.id not in loaded_prod_ids:
                                        replacement = FoodPayment._resolve_pos_product(
                                            {'name': line.full_product_name or line.name or ''},
                                            create_fallback=True,
                                            config=cfg,
                                        )
                                        if replacement:
                                            line.write({'product_id': replacement.id})
            except Exception:
                pass
        return super()._load_pos_data_domain(data, config)

    room_number = fields.Char(
        string='Room / Villa Number',
        index=True,
        tracking=True,
        help='Room or Villa number for In-Room Dining guest orders'
    )
    guest_name = fields.Char(
        string='Guest Name',
        tracking=True,
        help='Name of the guest who placed the order'
    )
    guest_phone = fields.Char(
        string='Guest Phone',
        help='Contact phone number of the guest'
    )
    is_app_order = fields.Boolean(
        string='App Order',
        default=False,
        index=True,
        help='Indicates whether this order was received via Guest Mobile App'
    )
    app_order_ref = fields.Char(
        string='App Order Ref',
        index=True,
        help='External Reference ID from the guest mobile application'
    )
    order_source = fields.Selection([
        ('pos', 'POS Terminal'),
        ('app', 'Guest Mobile App'),
        ('web', 'Web Portal')
    ], string='Order Source', default='pos', tracking=True)

    guest_notes = fields.Text(
        string='Guest Notes / Special Instructions',
        help='Special cooking instructions or delivery requests from guest'
    )

    @api.model
    def _get_ird_pos_config(self):
        """Find the designated In-Room Dining POS config."""
        config_id_param = self.env['ir.config_parameter'].sudo().get_param('project_api.ird_pos_config_id')
        if config_id_param:
            config = self.env['pos.config'].browse(int(config_id_param))
            if config.exists():
                return config

        # Fallback 1: POS named with common In-Room Dining terms
        for search_term in ['In Room Dining', 'In-Room Dining', 'IRD', 'Room Dining', 'Room Service']:
            config = self.env['pos.config'].search([('name', 'ilike', search_term)], limit=1)
            if config:
                return config

        # Fallback 2: Any active POS with 'Dining' or 'Room'
        config = self.env['pos.config'].search(['|', ('name', 'ilike', 'Dining'), ('name', 'ilike', 'Room')], limit=1)
        if config:
            return config

        # Fallback 3: POS with ID 4
        config = self.env['pos.config'].browse(4)
        if config.exists():
            return config

        # Fallback 4: Any active POS
        return self.env['pos.config'].search([], limit=1)

    @api.model
    def _get_or_create_open_session(self, config):
        """Ensure an active POS session exists so orders can be placed 24/7."""
        session = self.env['pos.session'].search([
            ('config_id', '=', config.id),
            ('state', '=', 'opened')
        ], limit=1)
        if session:
            return session

        session = self.env['pos.session'].search([
            ('config_id', '=', config.id),
            ('state', 'in', ['opening_control', 'in_progress'])
        ], limit=1)
        if session:
            return session

        # Auto-create open session
        user_id = self.env.uid or self.env.ref('base.user_admin').id
        session = self.env['pos.session'].create({
            'user_id': user_id,
            'config_id': config.id,
        })
        return session

    @api.model
    def create_guest_order(self, payload):
        """
        Creates an In-Room Dining POS Order from the Guest Mobile App.
        Payload format:
        {
            "room_number": "Room 304" or "Villa 5",  # required
            "guest_name": "Kartikey",               # optional
            "guest_phone": "+91 9876543210",        # optional
            "notes": "Extra ketchup please",        # optional
            "app_order_ref": "APP-12345",           # optional
            "items": [
                {
                    "product_id": 240,
                    "qty": 2,
                    "note": "Less spice"
                }
            ]
        }
        """
        room_number = (payload.get('room_number') or '').strip()
        if not room_number:
            raise ValidationError(_("Room or Villa number is required to place an order."))

        items = payload.get('items') or []
        if not items:
            raise ValidationError(_("Order must contain at least one item."))

        config = self._get_ird_pos_config()
        if not config:
            raise UserError(_("No In-Room Dining Point of Sale configuration found."))

        session = self._get_or_create_open_session(config)

        # Generate unique order reference
        date_str = datetime.now().strftime('%Y%m%d')
        rand_suffix = random.randint(1000, 9999)
        order_name = f"IRD-{date_str}-{rand_suffix}"

        # Match or auto-create table on In-Room Dining floor so it displays on POS screen
        matched_table = False
        if 'restaurant.table' in self.env and config.module_pos_restaurant:
            clean_digits = ''.join(filter(str.isdigit, room_number))
            table_num = int(clean_digits) if clean_digits else None

            # 1. Search existing table on In-Room Dining floors
            if config.floor_ids:
                if table_num is not None:
                    matched_table = self.env['restaurant.table'].search([
                        ('floor_id', 'in', config.floor_ids.ids),
                        ('table_number', '=', table_num),
                        ('active', '=', True)
                    ], limit=1)

                # 2. If no table exists yet on this floor, auto-create it so it shows on screen
                if not matched_table and table_num is not None:
                    target_floor = config.floor_ids[0]
                    existing_count = self.env['restaurant.table'].search_count([('floor_id', '=', target_floor.id)])
                    row = existing_count // 5
                    col = existing_count % 5
                    try:
                        matched_table = self.env['restaurant.table'].create({
                            'floor_id': target_floor.id,
                            'table_number': table_num,
                            'shape': 'square',
                            'seats': 2,
                            'position_h': 50 + (col * 110),
                            'position_v': 50 + (row * 110),
                            'width': 80,
                            'height': 80,
                        })
                    except Exception:
                        pass
            elif table_num is not None:
                # Fallback search across any table
                matched_table = self.env['restaurant.table'].search([
                    ('table_number', '=', table_num),
                    ('active', '=', True)
                ], limit=1)

        company = config.company_id or self.env.company
        pricelist = config.pricelist_id or self.env['product.pricelist'].search([], limit=1)

        order_vals = {
            'name': order_name,
            'pos_reference': f"App Order {order_name}",
            'session_id': session.id,
            'config_id': config.id,
            'company_id': company.id,
            'pricelist_id': pricelist.id if pricelist else False,
            'state': 'draft',
            'room_number': room_number,
            'guest_name': payload.get('guest_name') or '',
            'guest_phone': payload.get('guest_phone') or '',
            'is_app_order': True,
            'order_source': 'app',
            'app_order_ref': payload.get('app_order_ref') or order_name,
            'guest_notes': payload.get('notes') or '',
            'table_id': matched_table.id if matched_table else False,
            'amount_paid': 0.0,
            'amount_return': 0.0,
            'amount_tax': 0.0,
            'amount_total': 0.0,
        }
        note_str = f"Room/Villa: {room_number}" + (f" | Guest: {payload.get('guest_name')}" if payload.get('guest_name') else '') + (f" | {payload.get('notes')}" if payload.get('notes') else '')
        if 'general_customer_note' in self._fields:
            order_vals['general_customer_note'] = note_str
        if 'internal_note' in self._fields:
            order_vals['internal_note'] = '[]'
        if 'last_order_preparation_change' in self._fields:
            order_vals['last_order_preparation_change'] = json.dumps({
                'lines': {},
                'metadata': {},
                'general_customer_note': '',
                'internal_note': '',
            })

        order = self.create(order_vals)

        total_untaxed = 0.0
        total_tax = 0.0
        kitchen_round_lines = []

        # Create Order Lines
        for item in items:
            prod_id = item.get('product_id')
            if prod_id is None:
                raise ValidationError(_("Each item must include 'product_id'."))
            try:
                prod_id_int = int(prod_id)
            except (TypeError, ValueError):
                raise ValidationError(_("Invalid product ID '%s'.") % prod_id)

            try:
                qty = float(item.get('qty', 1))
            except (TypeError, ValueError):
                raise ValidationError(_("Invalid quantity for product ID %s.") % prod_id_int)
            if qty <= 0:
                raise ValidationError(_("Item quantity must be greater than zero for product ID %s.") % prod_id_int)

            product = self.env['product.product'].browse(prod_id_int)
            if not product.exists() or not product.active or not product.sale_ok or not product.available_in_pos:
                raise ValidationError(_("Product with ID %s is not available for POS ordering.") % prod_id_int)
            tmpl = product.product_tmpl_id
            if getattr(tmpl, 'is_one_time', False):
                raise ValidationError(_("Product '%s' cannot be ordered via API.") % product.display_name)
            if config and 'pos_config_ids' in tmpl._fields and tmpl.pos_config_ids and config.id not in tmpl.pos_config_ids.ids:
                raise ValidationError(_("Product '%s' is not available in '%s'.") % (product.display_name, config.name))

            item_note = (item.get('note') or '').strip()
            price_unit = product.lst_price

            # Tax computation
            taxes = product.taxes_id.filtered(lambda t: t.company_id == company)
            tax_res = taxes.compute_all(price_unit, company.currency_id, qty, product=product)

            line_subtotal = tax_res['total_excluded']
            line_total = tax_res['total_included']
            line_tax = line_total - line_subtotal

            total_untaxed += line_subtotal
            total_tax += line_tax

            line_vals = {
                'order_id': order.id,
                'product_id': product.id,
                'name': product.display_name,
                'qty': qty,
                'price_unit': price_unit,
                'price_subtotal': line_subtotal,
                'price_subtotal_incl': line_total,
                'tax_ids': [(6, 0, taxes.ids)],
                'customer_note': item_note,
                'guest_note': item_note,
            }
            self.env['pos.order.line'].create(line_vals)

            # Prepare kitchen round line if kitchen display is active
            kitchen_round_lines.append({
                'product_id': product.id,
                'product_name': product.name,
                'pos_category_id': product.pos_categ_ids[:1].id if product.pos_categ_ids else False,
                'category_name': product.pos_categ_ids[:1].name if product.pos_categ_ids else 'General',
                'qty': qty,
                'note': item_note,
            })

        order.write({
            'amount_tax': total_tax,
            'amount_total': total_untaxed + total_tax,
        })

        # Automatic Kitchen Round Creation (integrates with pos_custom_kitchen)
        if 'pos.kitchen.round' in self.env:
            round_rec = self.env['pos.kitchen.round'].create({
                'order_id': order.id,
                'sequence': 0,
                'round_type': 'order',
                'is_ready': False,
            })
            for kline in kitchen_round_lines:
                kline['round_id'] = round_rec.id
                self.env['pos.kitchen.round.line'].create(kline)

            order.write({
                'is_sent_to_kitchen': True,
                'kitchen_state': 'pending',
            })
            if hasattr(order, '_compute_kitchen_order_lines_summary'):
                order._compute_kitchen_order_lines_summary()

        return order


class PosOrderLine(models.Model):
    _inherit = 'pos.order.line'

    guest_note = fields.Char(
        string='Guest Item Note',
        help='Special cooking or serving request for this item from the guest'
    )
