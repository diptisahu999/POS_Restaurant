# -*- coding: utf-8 -*-
import pytz
from odoo import fields, models


class PosOrder(models.Model):
    _inherit = 'pos.order'

    table_transfer_history = fields.Text(
        string='Table Transfer / Merge History',
        readonly=True,
        copy=False,
        help='Audit trail of table transfers or merges performed on this order.',
    )

    def write(self, vals):
        if 'table_id' in vals:
            new_table_id = vals.get('table_id')
            new_table = self.env['restaurant.table'].browse(new_table_id) if new_table_id else False
            tz_name = self.env.context.get('tz') or self.env.user.tz or 'Asia/Kolkata'
            try:
                user_tz = pytz.timezone(tz_name)
            except Exception:
                user_tz = pytz.timezone('Asia/Kolkata')
            now_str = pytz.utc.localize(fields.Datetime.now()).astimezone(user_tz).strftime('%d-%m-%Y %I:%M %p')
            for order in self:
                old_table = order.table_id
                if old_table and new_table and old_table.id != new_table.id:
                    old_lbl = f"{old_table.floor_id.name + ' / ' if old_table.floor_id else ''}Table {old_table.table_number or old_table.name}"
                    new_lbl = f"{new_table.floor_id.name + ' / ' if new_table.floor_id else ''}Table {new_table.table_number or new_table.name}"
                    entry = f"[{now_str}] Transferred from {old_lbl} to {new_lbl} (by {self.env.user.name})"
                    existing = (order.table_transfer_history or '').strip()
                    vals_copy = dict(vals)
                    vals_copy['table_transfer_history'] = f"{existing}\n{entry}".strip() if existing else entry
                    super(PosOrder, order).write(vals_copy)
                    continue
                super(PosOrder, order).write(vals)
            return True
        return super().write(vals)
