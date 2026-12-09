# pyrefly: ignore [missing-import]
from odoo import models, fields, api

class PosKitchenRound(models.Model):
    _name = 'pos.kitchen.round'
    _description = 'POS Kitchen Order Round'
    _order = 'sequence asc, id asc'

    order_id = fields.Many2one('pos.order', string='POS Order', ondelete='cascade', required=True, index=True)
    sequence = fields.Integer(string='Round Number', default=0)
    round_type = fields.Selection([
        ('order', 'Order'),
        ('reorder', 'Reorder'),
        ('cancel', 'Cancelled'),
    ], string='Round Type', default='order')
    is_ready = fields.Boolean(string='Is Ready', default=False)
    line_ids = fields.One2many('pos.kitchen.round.line', 'round_id', string='Lines')

    def action_toggle_ready(self):
        for rec in self:
            rec.is_ready = not rec.is_ready
            rec.order_id._compute_kitchen_order_lines_summary()
        return True


class PosKitchenRoundLine(models.Model):
    _name = 'pos.kitchen.round.line'
    _description = 'POS Kitchen Order Round Line'

    round_id = fields.Many2one('pos.kitchen.round', string='Kitchen Round', ondelete='cascade', required=True, index=True)
    product_id = fields.Many2one('product.product', string='Product', required=True)
    product_name = fields.Char(string='Product Name')
    pos_category_id = fields.Many2one('pos.category', string='POS Category')
    category_name = fields.Char(string='Category Name')
    qty = fields.Float(string='Quantity', default=1.0)
    note = fields.Char(string='Customer Note')


class PosOrder(models.Model):
    _inherit = 'pos.order'

    kitchen_state = fields.Selection([
        ('pending', 'Waiting'),
        ('preparing', 'Preparing'),
        ('ready_to_serve', 'Ready to Serve'),
        ('done', 'Served')
    ], string='Kitchen Status', default='pending', tracking=True)

    bill_printed = fields.Boolean(
        string='Bill Printed',
        default=False,
        help='Whether the bill/receipt has been printed for this order'
    )

    is_sent_to_kitchen = fields.Boolean(
        string='Sent to Kitchen',
        default=False,
        help='Whether this order has been sent to the kitchen and its sent lines are locked'
    )


    @api.model
    def _process_order(self, order, existing_order):
        order_dict = dict(order)
        bill_printed = order_dict.pop('bill_printed', None)
        is_sent_to_kitchen = order_dict.pop('is_sent_to_kitchen', None)
        is_split_update = bool(
            existing_order
            and 'split_count' in existing_order._fields
            and isinstance(order_dict.get('split_count'), int)
            and order_dict.get('split_count', 0) > (existing_order.split_count or 0)
        )
        if is_split_update:
            self = self.with_context(allow_sent_line_unlink=True)
            existing_order = existing_order.with_context(allow_sent_line_unlink=True)
        order_id = super()._process_order(order_dict, existing_order)
        pos_order = self.browse(order_id)
        if pos_order.exists():
            vals_to_write = {}
            if bill_printed is not None and hasattr(pos_order, 'bill_printed') and pos_order.bill_printed != bill_printed:
                vals_to_write['bill_printed'] = bill_printed
            if is_sent_to_kitchen is not None and hasattr(pos_order, 'is_sent_to_kitchen') and pos_order.is_sent_to_kitchen != is_sent_to_kitchen:
                vals_to_write['is_sent_to_kitchen'] = is_sent_to_kitchen
            if vals_to_write:
                pos_order.write(vals_to_write)
        return order_id

    order_status = fields.Selection([
        ('pending', 'Waiting'),
        ('preparing', 'Preparing'),
        ('ready_to_serve', 'Ready to Serve'),
        ('done', 'Served')
    ], string='Order Status', compute='_compute_order_status', inverse='_inverse_order_status', store=False)

    def _compute_order_status(self):
        for rec in self:
            rec.order_status = rec.kitchen_state or 'pending'

    def _inverse_order_status(self):
        for rec in self:
            if rec.order_status:
                rec.kitchen_state = rec.order_status


    reorder_count = fields.Integer(
        string='Reorder Count',
        compute='_compute_reorder_count',
        store=True,
        help='How many times the order was modified after being sent to kitchen',
    )

    kitchen_round_ids = fields.One2many(
        'pos.kitchen.round',
        'order_id',
        string='Kitchen Rounds'
    )

    kitchen_order_lines_summary = fields.Html(
        string='Order Summary',
        compute='_compute_kitchen_order_lines_summary',
        sanitize=False
    )

    @api.depends('kitchen_round_ids', 'kitchen_round_ids.sequence', 'kitchen_round_ids.round_type', 'kitchen_round_ids.line_ids.qty')
    def _compute_reorder_count(self):
        for order in self:
            rounds = order.kitchen_round_ids.filtered(
                lambda r: r.round_type != 'cancel' and not (r.line_ids and all(l.qty < 0 for l in r.line_ids))
            )
            if not rounds or len(rounds) <= 1:
                order.reorder_count = 0
            else:
                # Number of reorders is the number of rounds beyond the initial order round
                reorders = rounds.filtered(lambda r: r.sequence > 0 or r.round_type == 'reorder')
                if len(reorders) == len(rounds) and len(rounds) > 1:
                    # In legacy test orders where all rounds were recorded as reorder, first is order
                    order.reorder_count = len(rounds) - 1
                else:
                    order.reorder_count = len(reorders)

    @api.depends(
        'lines', 'lines.qty', 'lines.full_product_name', 'lines.product_id',
        'lines.customer_note', 'lines.is_reorder', 'lines.reorder_qty', 'lines.reorder_note',
        'kitchen_round_ids', 'kitchen_round_ids.sequence', 'kitchen_round_ids.round_type',
        'kitchen_round_ids.is_ready',
        'kitchen_round_ids.line_ids', 'kitchen_round_ids.line_ids.qty',
        'kitchen_round_ids.line_ids.product_name', 'kitchen_round_ids.line_ids.note',
        'kitchen_round_ids.line_ids.category_name'
    )
    def _compute_kitchen_order_lines_summary(self):
        for order in self:
            rounds = order.kitchen_round_ids.sorted(key=lambda r: (r.sequence, r.id))

            # Fallback for orders that don't have rounds recorded yet
            if not rounds:
                round_html = []
                order_items_html = []
                for line in order.lines:
                    if line.product_id and order.config_id.module_pos_discount and line.product_id == order.config_id.discount_product_id:
                        continue
                    name = line.full_product_name or (line.product_id and line.product_id.display_name) or ''
                    qty = int(line.qty) if line.qty.is_integer() else line.qty
                    note_html = f"""<div style="color: #dc3545; font-size: 13px; font-weight: 600; margin-left: 16px; font-style: italic;">
                        ↳ Remark: {line.customer_note}
                    </div>""" if line.customer_note else ""
                    order_items_html.append(f"""
                        <div style="margin-bottom: 6px;">
                            <span style="font-size: 15px; font-weight: 600; color: #111;">
                                {qty}x {name}
                            </span>
                            {note_html}
                        </div>
                    """)

                if order_items_html:
                    round_html.append(f"""
                        <div class="mb-2">
                            <div class="d-flex align-items-center justify-content-between mb-2 pb-1 border-bottom">
                                <span class="fw-bold text-muted" style="font-size: 13px; letter-spacing: 0.5px;">
                                    --------- ORDER ---------
                                </span>
                            </div>
                            <div class="ps-1">
                                {''.join(order_items_html)}
                            </div>
                        </div>
                    """)
                order.kitchen_order_lines_summary = "".join(round_html)
                continue

            # Render structured rounds (Initial Order, Reorder 1, Reorder 2...)
            first_round_id = rounds[0].id if rounds else None
            reorder_counter = 0
            cancel_counter = 0
            rounds_html = []

            for round_rec in rounds:
                if not round_rec.line_ids:
                    continue

                is_cancel_round = (round_rec.round_type == 'cancel') or all(l.qty < 0 for l in round_rec.line_ids)
                is_first = (not is_cancel_round) and ((round_rec.id == first_round_id) or (round_rec.sequence == 0 and round_rec.round_type == 'order'))
                if is_cancel_round:
                    cancel_counter += 1
                    header_title = f"-------- CANCEL {cancel_counter} --------"
                    header_color = "#dc3545"
                    bg_color = "rgba(220, 53, 69, 0.06)"
                elif is_first:
                    header_title = "--------- ORDER ---------"
                    header_color = "#495057"
                    bg_color = "transparent"
                else:
                    reorder_counter += 1
                    header_title = f"-------- REORDER {reorder_counter} --------"
                    header_color = "#dc3545"
                    bg_color = "rgba(220, 53, 69, 0.04)"

                is_ready = bool(round_rec.is_ready)
                btn_class = "btn-success" if is_ready else "btn-danger"
                btn_label = "✅ Ready" if is_ready else "🔴 Pending"

                # Group lines by Category
                lines_by_cat = {}
                for line in round_rec.line_ids:
                    cat = line.category_name or (line.product_id and line.product_id.pos_categ_ids and line.product_id.pos_categ_ids[0].name) or "General"
                    if cat not in lines_by_cat:
                        lines_by_cat[cat] = []
                    lines_by_cat[cat].append(line)

                category_blocks = []
                for cat_name, cat_lines in lines_by_cat.items():
                    cat_items_html = []
                    for line in cat_lines:
                        name = line.product_name or (line.product_id and line.product_id.display_name) or ''
                        qty = int(line.qty) if line.qty.is_integer() else line.qty

                        if qty < 0:
                            item_display = f"""
                                <span style="font-size: 14px; font-weight: 600; color: #dc3545; text-decoration: line-through;">
                                    {abs(qty)}x {name} (Cancelled)
                                </span>
                            """
                        else:
                            item_display = f"""
                                <span style="font-size: 15px; font-weight: 600; color: #111;">
                                    {qty}x {name}
                                </span>
                            """

                        note_html = ""
                        if line.note:
                            note_html = f"""<div style="color: #dc3545; font-size: 13px; font-weight: 600; margin-left: 16px; font-style: italic;">
                                ↳ Remark: {line.note}
                            </div>"""

                        cat_items_html.append(f"""
                            <div style="margin-bottom: 6px;">
                                {item_display}
                                {note_html}
                            </div>
                        """)

                    category_blocks.append(f"""
                        <div class="mb-2">
                            <div class="badge text-bg-secondary mb-1" style="font-size: 11px; padding: 3px 8px; text-transform: uppercase;">
                                📂 {cat_name}
                            </div>
                            <div class="ps-2">
                                {''.join(cat_items_html)}
                            </div>
                        </div>
                    """)

                rounds_html.append(f"""
                    <div class="mb-3 p-2 rounded" style="background-color: {bg_color}; border: 1px solid rgba(0,0,0,0.06);">
                        <div class="d-flex align-items-center justify-content-between mb-2 pb-1 border-bottom">
                            <span class="fw-bold" style="color: {header_color}; font-size: 13px; letter-spacing: 0.5px;">
                                {header_title}
                            </span>
                            <button type="button" 
                                    class="btn btn-sm round-status-btn {btn_class}" 
                                    data-round-id="{round_rec.id}"
                                    style="font-size: 11px; font-weight: 700; padding: 2px 10px; border-radius: 12px; cursor: pointer; box-shadow: 0 1px 2px rgba(0,0,0,0.15);">
                                {btn_label}
                            </button>
                        </div>
                        <div class="ps-1">
                            {''.join(category_blocks)}
                        </div>
                    </div>
                """)

            order.kitchen_order_lines_summary = "".join(rounds_html)

    def action_start_preparing(self):
        for order in self:
            order.kitchen_state = 'preparing'



    def action_ready_to_serve(self):
        for order in self:
            order.kitchen_state = 'ready_to_serve'

    def action_mark_done(self):
        for order in self:
            order.kitchen_state = 'done'

    @api.model_create_multi
    def create(self, vals_list):
        orders = super().create(vals_list)
        for order in orders:
            order.kitchen_state = 'pending'

            # Initialize Round 0 ("Order") if not already created
            if not order.kitchen_round_ids and order.lines:
                round_lines = []
                for line in order.lines:
                    if line.product_id and order.config_id.module_pos_discount and line.product_id == order.config_id.discount_product_id:
                        continue
                    prod = line.product_id
                    cat_id = prod.pos_categ_ids[0].id if prod and prod.pos_categ_ids else False
                    cat_name = prod.pos_categ_ids[0].name if prod and prod.pos_categ_ids else "General"
                    round_lines.append((0, 0, {
                        'product_id': line.product_id.id,
                        'product_name': line.full_product_name or (line.product_id and line.product_id.display_name) or '',
                        'pos_category_id': cat_id,
                        'category_name': cat_name,
                        'qty': line.qty,
                        'note': line.customer_note or '',
                    }))
                if round_lines:
                    self.env['pos.kitchen.round'].create({
                        'order_id': order.id,
                        'sequence': 0,
                        'round_type': 'order',
                        'line_ids': round_lines,
                    })
        return orders

    @api.model
    def get_order_kitchen_rounds(self, order_identifier):
        """
        Return the kitchen rounds history for a given POS order.
        Used by the frontend to categorize order lines into 'Order', 'Reorder 1', 'Reorder 2', etc.
        """
        if not order_identifier:
            return []

        domain = ['|', '|',
            ('uuid', '=', str(order_identifier)),
            ('pos_reference', '=', str(order_identifier)),
            ('name', '=', str(order_identifier))
        ]
        if str(order_identifier).isdigit():
            domain = ['|'] + domain + [('id', '=', int(order_identifier))]

        order = self.search(domain, limit=1)
        if not order or not order.kitchen_round_ids:
            return []

        rounds = order.kitchen_round_ids.sorted(key=lambda r: (r.sequence, r.id))
        result = []
        non_cancel_rounds = [
            r for r in rounds
            if r.round_type != 'cancel' and not (r.line_ids and all(l.qty < 0 for l in r.line_ids))
        ]
        first_round_id = non_cancel_rounds[0].id if non_cancel_rounds else None
        reorder_counter = 0
        cancel_counter = 0

        for r in rounds:
            is_cancel_round = (r.round_type == 'cancel') or (r.line_ids and all(l.qty < 0 for l in r.line_ids))
            is_first = (not is_cancel_round) and ((r.id == first_round_id) or (r.sequence == 0 and r.round_type == 'order'))
            if is_cancel_round:
                cancel_counter += 1
                title = f"Cancel {cancel_counter}"
                round_type = "cancel"
            elif is_first:
                title = "Order"
                round_type = "order"
            else:
                reorder_counter += 1
                title = f"Reorder {reorder_counter}"
                round_type = "reorder"

            time_str = ""
            if r.create_date:
                import pytz
                tz_name = (
                    self.env.context.get('tz')
                    or order.user_id.tz
                    or self.env.user.tz
                    or order.company_id.partner_id.tz
                    or 'Asia/Kolkata'
                )
                try:
                    user_tz = pytz.timezone(tz_name)
                except Exception:
                    user_tz = pytz.timezone('Asia/Kolkata')
                time_str = pytz.utc.localize(r.create_date).astimezone(user_tz).strftime('%I:%M %p')

            lines_data = []
            for l in r.line_ids:
                if is_cancel_round:
                    if l.qty >= 0:
                        continue
                    abs_q = abs(float(l.qty))
                    lines_data.append({
                        'id': l.id,
                        'product_id': l.product_id.id,
                        'product_name': l.product_name or (l.product_id and l.product_id.display_name) or '',
                        'category_name': l.category_name or '',
                        'qty': int(abs_q) if abs_q.is_integer() else abs_q,
                        'note': l.note or 'Cancelled',
                        'is_cancelled': True,
                    })
                else:
                    if l.qty <= 0:
                        continue
                    lines_data.append({
                        'id': l.id,
                        'product_id': l.product_id.id,
                        'product_name': l.product_name or (l.product_id and l.product_id.display_name) or '',
                        'category_name': l.category_name or '',
                        'qty': int(l.qty) if l.qty.is_integer() else l.qty,
                        'note': l.note or '',
                        'is_cancelled': False,
                    })

            if lines_data:
                result.append({
                    'id': r.id,
                    'sequence': r.sequence,
                    'round_type': round_type,
                    'title': title,
                    'time': time_str,
                    'lines': lines_data,
                })

        return result

    @api.model
    def sync_from_ui(self, orders):
        """
        Odoo 19 POS calls sync_from_ui() when orders are synced.
        Tracks initial batch under 'Order' (Round 0) and subsequent delta batches under
        'Reorder 1', 'Reorder 2', etc., with category information.
        """
        import logging
        _logger = logging.getLogger(__name__)

        # Step 1: Snapshot line counts and state BEFORE saving
        line_data_before = {}
        for order_data in orders:
            uuid = order_data.get('uuid')
            if not uuid:
                continue
            existing = self._get_open_order(order_data)
            if not existing:
                continue
            if existing.state not in ('cancel', 'paid'):
                line_data_before[existing.id] = {
                    'kitchen_state': existing.kitchen_state,
                    'has_rounds': bool(existing.kitchen_round_ids),
                    'lines': {
                        line.id: {
                            'product_id': line.product_id.id,
                            'product_name': line.full_product_name or (line.product_id and line.product_id.display_name) or '',
                            'qty': line.qty,
                            'note': line.customer_note or '',
                        }
                        for line in existing.lines
                        if not (line.product_id and existing.config_id.module_pos_discount and line.product_id == existing.config_id.discount_product_id)
                    }
                }

        # Step 2: Call the real sync_from_ui (saves everything to DB)
        result = super().sync_from_ui(orders)

        # Step 3: Compare line data AFTER — record initial order or new reorder rounds
        orders_to_increment = []
        for order_id, before_info in line_data_before.items():
            order = self.browse(order_id)
            old_lines = before_info['lines']
            has_rounds = bool(order.kitchen_round_ids)

            # Case A: Order has NO rounds yet at all -> this sync is the INITIAL ORDER
            if not has_rounds:
                initial_round_lines = []
                for line in order.lines:
                    if line.product_id and order.config_id.module_pos_discount and line.product_id == order.config_id.discount_product_id:
                        continue
                    prod = line.product_id
                    cat_id = prod.pos_categ_ids[0].id if prod and prod.pos_categ_ids else False
                    cat_name = prod.pos_categ_ids[0].name if prod and prod.pos_categ_ids else "General"
                    prod_name = line.full_product_name or (line.product_id and line.product_id.display_name) or ''
                    initial_round_lines.append((0, 0, {
                        'product_id': line.product_id.id,
                        'product_name': prod_name,
                        'pos_category_id': cat_id,
                        'category_name': cat_name,
                        'qty': line.qty,
                        'note': line.customer_note or '',
                    }))
                if initial_round_lines:
                    self.env['pos.kitchen.round'].create({
                        'order_id': order.id,
                        'sequence': 0,
                        'round_type': 'order',
                        'line_ids': initial_round_lines,
                    })
                    order.write({
                        'kitchen_state': 'pending',
                        'is_sent_to_kitchen': True,
                    })
                    for l in order.lines:
                        l.write({'is_sent_to_kitchen': True})
                    orders_to_increment.append(order_id)
                continue

            # Case B: Order ALREADY has rounds -> detect delta and create REORDER round
            new_round_lines = []
            for line in order.lines:
                # Ignore global discount line
                if line.product_id and order.config_id.module_pos_discount and line.product_id == order.config_id.discount_product_id:
                    continue

                prod = line.product_id
                cat_id = prod.pos_categ_ids[0].id if prod and prod.pos_categ_ids else False
                cat_name = prod.pos_categ_ids[0].name if prod and prod.pos_categ_ids else "General"
                prod_name = line.full_product_name or (line.product_id and line.product_id.display_name) or ''

                if line.id not in old_lines:
                    # New product added to the order
                    new_round_lines.append((0, 0, {
                        'product_id': line.product_id.id,
                        'product_name': prod_name,
                        'pos_category_id': cat_id,
                        'category_name': cat_name,
                        'qty': line.qty,
                        'note': line.customer_note or '',
                    }))
                    line.write({
                        'is_reorder': True,
                        'reorder_qty': line.qty,
                        'reorder_note': 'New Item',
                        'is_sent_to_kitchen': True,
                    })
                else:
                    old_info = old_lines[line.id]
                    old_qty = old_info['qty']
                    if line.qty > old_qty:
                        added_qty = line.qty - old_qty
                        new_round_lines.append((0, 0, {
                            'product_id': line.product_id.id,
                            'product_name': prod_name,
                            'pos_category_id': cat_id,
                            'category_name': cat_name,
                            'qty': added_qty,
                            'note': line.customer_note or '',
                        }))
                        line.write({
                            'is_reorder': True,
                            'reorder_qty': added_qty,
                            'reorder_note': f"+{int(added_qty) if added_qty.is_integer() else added_qty} Reordered",
                            'is_sent_to_kitchen': True,
                        })
                    elif line.qty < old_qty:
                        reduced_qty = line.qty - old_qty
                        new_round_lines.append((0, 0, {
                            'product_id': line.product_id.id,
                            'product_name': prod_name,
                            'pos_category_id': cat_id,
                            'category_name': cat_name,
                            'qty': reduced_qty,
                            'note': f"Reduced by {int(abs(reduced_qty)) if reduced_qty.is_integer() else abs(reduced_qty)}",
                        }))
                        line.write({
                            'is_reorder': True,
                            'reorder_qty': line.qty,
                            'reorder_note': f"Qty {int(old_qty) if old_qty.is_integer() else old_qty} ➔ {int(line.qty) if line.qty.is_integer() else line.qty}",
                            'is_sent_to_kitchen': True,
                        })
                    else:
                        line.write({'is_sent_to_kitchen': True})

            if new_round_lines:
                next_seq = max(order.kitchen_round_ids.mapped('sequence') or [0]) + 1
                self.env['pos.kitchen.round'].create({
                    'order_id': order.id,
                    'sequence': next_seq,
                    'round_type': 'reorder',
                    'line_ids': new_round_lines,
                })
                order.write({
                    'kitchen_state': 'pending',
                    'is_sent_to_kitchen': True,
                })
                orders_to_increment.append(order_id)

        if orders_to_increment:
            self.browse(orders_to_increment).invalidate_recordset(['reorder_count', 'kitchen_state', 'kitchen_order_lines_summary', 'kitchen_round_ids'])

        return result


class PosOrderLine(models.Model):
    _inherit = 'pos.order.line'

    is_reorder = fields.Boolean(string='Is Reorder', default=False)
    reorder_qty = fields.Float(string='Reordered Quantity', default=0.0)
    reorder_note = fields.Char(string='Reorder Note', default='')
    is_sent_to_kitchen = fields.Boolean(string='Sent to Kitchen', default=False)

    @api.model
    def _load_pos_data_fields(self, config):
        res = super()._load_pos_data_fields(config)
        return res + ['is_sent_to_kitchen', 'is_reorder', 'reorder_qty', 'reorder_note']

    def unlink(self):
        if not self.env.context.get('allow_sent_line_unlink'):
            for line in self:
                if line.is_sent_to_kitchen and line.order_id and line.order_id.state not in ('cancel',):
                    from odoo.exceptions import UserError
                    from odoo import _
                    raise UserError(_("Order line '%s' has already been sent to the kitchen and cannot be deleted.") % (line.full_product_name or (line.product_id and line.product_id.display_name) or 'Item'))
        return super().unlink()
