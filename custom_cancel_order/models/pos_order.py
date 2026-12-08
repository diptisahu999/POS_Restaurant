# -*- coding: utf-8 -*-
import logging
from odoo import _, api, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class PosOrder(models.Model):
    _inherit = 'pos.order'

    def _resolve_order_for_cancel(self, order_id=False, order_uuid=False):
        """Find a draft POS order by numeric ID or UUID for cancellation."""
        order = self.env['pos.order']
        if order_id:
            try:
                order = self.browse(int(order_id))
            except (TypeError, ValueError):
                order = self.env['pos.order']
        if not order.exists() and order_uuid:
            order = self.search([('uuid', '=', order_uuid)], limit=1, order='id desc')
        if not order.exists():
            return self.env['pos.order']
        if order.state != 'draft':
            raise UserError(_("Only draft orders can be modified or cancelled (current state: %s).") % order.state)
        return order

    def _is_discount_order_line(self, line):
        self.ensure_one()
        return bool(
            line.product_id
            and self.config_id.module_pos_discount
            and self.config_id.discount_product_id
            and line.product_id == self.config_id.discount_product_id
        )

    @api.model
    def cancel_order_items(self, order_id=False, order_uuid=False, items=None, reason=''):
        """Cancel specific items (full or partial qty) on a synced draft POS order.

        Updates kitchen rounds with negative cancellation lines when items were already
        sent to kitchen, recomputes order prices, and posts an audit note to chatter.
        If all non-discount lines are removed, cancels the full order.
        """
        order = self._resolve_order_for_cancel(order_id=order_id, order_uuid=order_uuid)
        if not order:
            return {'found': False, 'full_order_cancelled': False}

        items = items or []
        reason_clean = (reason or '').strip()
        cancelled_summary = []
        kitchen_cancel_lines = []

        for item in items:
            line_id = item.get('line_id')
            line_uuid = item.get('line_uuid')
            try:
                cancel_qty = float(item.get('cancel_qty', 0) or 0)
            except (TypeError, ValueError):
                cancel_qty = 0.0
            if cancel_qty <= 0:
                continue

            line = self.env['pos.order.line']
            if line_id:
                try:
                    line = order.lines.filtered(lambda l: l.id == int(line_id))[:1]
                except (TypeError, ValueError):
                    line = self.env['pos.order.line']
            if not line and line_uuid:
                line = order.lines.filtered(lambda l: l.uuid == line_uuid)[:1]
            if not line:
                continue

            current_qty = float(line.qty or 0.0)
            if current_qty <= 0:
                continue

            actual_cancel_qty = min(cancel_qty, current_qty)
            remaining_qty = current_qty - actual_cancel_qty
            prod = line.product_id
            prod_name = line.full_product_name or (prod and prod.display_name) or _('Item')

            qty_str = (
                f"{int(actual_cancel_qty)}"
                if float(actual_cancel_qty).is_integer()
                else f"{actual_cancel_qty:g}"
            )
            cancelled_summary.append(f"{qty_str}x {prod_name}")

            if getattr(line, 'is_sent_to_kitchen', False) or (
                hasattr(order, 'kitchen_round_ids') and order.kitchen_round_ids
            ):
                cat_id = prod.pos_categ_ids[0].id if prod and prod.pos_categ_ids else False
                cat_name = prod.pos_categ_ids[0].name if prod and prod.pos_categ_ids else 'General'
                note_text = _('Cancelled') if not reason_clean else _('Cancelled: %s') % reason_clean
                kitchen_cancel_lines.append((0, 0, {
                    'product_id': prod.id if prod else False,
                    'product_name': prod_name,
                    'pos_category_id': cat_id,
                    'category_name': cat_name,
                    'qty': -actual_cancel_qty,
                    'note': note_text,
                }))

            if remaining_qty <= 1e-6:
                if getattr(line, 'is_sent_to_kitchen', False):
                    line.write({'is_sent_to_kitchen': False})
                line.unlink()
            else:
                line.write({'qty': remaining_qty})
                line.write(line._compute_amount_line_all())

        remaining_non_discount = order.lines.filtered(lambda l: not order._is_discount_order_line(l))
        if not remaining_non_discount:
            discount_lines = order.lines.filtered(lambda l: order._is_discount_order_line(l))
            if discount_lines:
                discount_lines.write({'is_sent_to_kitchen': False})
                discount_lines.unlink()

            if kitchen_cancel_lines and 'pos.kitchen.round' in self.env:
                next_seq = max(order.kitchen_round_ids.mapped('sequence') or [0]) + 1
                self.env['pos.kitchen.round'].create({
                    'order_id': order.id,
                    'sequence': next_seq,
                    'round_type': 'cancel',
                    'line_ids': kitchen_cancel_lines,
                })

            order.action_pos_order_cancel()
            order._compute_prices()
            self._post_cancel_chatter(
                order,
                _("Full order cancelled via POS (all items cancelled): %s") % (', '.join(cancelled_summary) or '-'),
                reason_clean,
            )
            return {'found': True, 'full_order_cancelled': True, 'order_id': order.id}

        if kitchen_cancel_lines and 'pos.kitchen.round' in self.env:
            next_seq = max(order.kitchen_round_ids.mapped('sequence') or [0]) + 1
            self.env['pos.kitchen.round'].create({
                'order_id': order.id,
                'sequence': next_seq,
                'round_type': 'cancel',
                'line_ids': kitchen_cancel_lines,
            })
            order.invalidate_recordset([
                'reorder_count', 'kitchen_state', 'kitchen_order_lines_summary', 'kitchen_round_ids'
            ])

        order._compute_prices()
        if 'is_sent_to_kitchen' in order._fields:
            order.write({'is_sent_to_kitchen': any(getattr(l, 'is_sent_to_kitchen', False) for l in order.lines)})

        if cancelled_summary:
            self._post_cancel_chatter(
                order,
                _("Cancelled item(s) via POS: %s") % ', '.join(cancelled_summary),
                reason_clean,
            )

        return {
            'found': True,
            'full_order_cancelled': False,
            'order_id': order.id,
            'amount_total': order.amount_total,
        }

    @api.model
    def log_full_order_cancel(self, order_id=False, order_uuid=False, reason=''):
        """Log full order cancellation reason in chatter before/when cancelling."""
        order = self._resolve_order_for_cancel(order_id=order_id, order_uuid=order_uuid)
        if not order:
            return False
        reason_clean = (reason or '').strip()
        self._post_cancel_chatter(
            order,
            _("Full order cancelled via POS (%s)") % (order.pos_reference or order.name),
            reason_clean,
        )
        return True

    @api.model
    def _post_cancel_chatter(self, order, summary_msg, reason=''):
        if not order or not hasattr(order, 'message_post'):
            return
        body = summary_msg
        if reason:
            body = f"{summary_msg} | {_('Reason')}: {reason}"
        try:
            order.sudo().message_post(
                body=body,
                message_type='comment',
                subtype_xmlid='mail.mt_note',
            )
        except Exception as err:
            _logger.warning("Could not post cancellation chatter on POS order %s: %s", order.name, err)
