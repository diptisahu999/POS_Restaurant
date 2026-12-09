# -*- coding: utf-8 -*-
import re

from odoo import api, fields, models


class PosOrder(models.Model):
    _inherit = 'pos.order'

    split_count = fields.Integer(
        string='Split Count',
        default=0,
        copy=False,
        help='Highest split suffix index issued for this order (1=B, 2=C, ...).',
    )
    split_base_name = fields.Char(
        string='Split Base Name',
        copy=False,
        help='Original table number or order name used as base for split order suffixes.',
    )

    @api.model
    def _load_pos_data_fields(self, config):
        fields_list = super()._load_pos_data_fields(config)
        if fields_list:
            for fname in ('split_count', 'split_base_name'):
                if fname not in fields_list:
                    fields_list.append(fname)
        return fields_list

    @api.model
    def get_next_split_name(self, order_uuid=False, config_id=False, base_name='', local_max_index=0):
        """Compute the next available split order suffix for a table/order sitting.

        Considers:
        - `split_count` stored on the original (and active root table) order
        - all non-cancelled draft orders matching `<base_name>[A-Z]`
        - all non-cancelled paid/done split orders created since the active sitting started
        so paying `3B` (or reloading POS) never resets the next split back to `3B`.
        """
        base_name = (base_name or '').strip()
        if not base_name:
            return {'next_name': 'B', 'next_split_count': 1}

        max_idx = max(0, int(local_max_index or 0))
        original = self.search([('uuid', '=', order_uuid)], limit=1) if order_uuid else self.browse()

        if original and not config_id:
            config_id = original.config_id.id

        # If splitting an existing child split order, also locate the active root table order.
        root_order = self.browse()
        if config_id:
            root_order = self.search([
                ('config_id', '=', config_id),
                ('state', '=', 'draft'),
                ('table_id.table_number', '=', base_name),
            ], limit=1, order='id asc')

        for rec in (original, root_order):
            if rec and rec.split_count > max_idx:
                max_idx = rec.split_count

        since_dates = [rec.create_date for rec in (original, root_order) if rec and rec.create_date]
        since_dt = min(since_dates) if since_dates else False

        domain = [('state', '!=', 'cancel')]
        if config_id:
            domain.append(('config_id', '=', config_id))

        if since_dt:
            domain += ['|', ('state', '=', 'draft'), ('create_date', '>=', since_dt)]
        else:
            domain.append(('state', '=', 'draft'))

        pattern = re.compile(r'^' + re.escape(base_name) + r'([A-Z])$')
        candidates = self.search(domain)
        for cand in candidates:
            name_val = (cand.floating_order_name or '').strip()
            if not name_val:
                continue
            match = pattern.match(name_val)
            if match:
                idx = ord(match.group(1)) - 65
                if 1 <= idx <= 25 and idx > max_idx:
                    max_idx = idx

        next_idx = max_idx + 1
        suffix = chr(65 + next_idx) if next_idx <= 25 else 'Z'
        return {
            'next_name': f'{base_name}{suffix}',
            'next_split_count': next_idx,
        }
