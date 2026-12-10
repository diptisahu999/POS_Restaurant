# -*- coding: utf-8 -*-
from odoo import Command, api, fields, models


class ResUsersCancelAccess(models.Model):
    _inherit = 'res.users'

    has_cancel_pos_order_access = fields.Boolean(
        string='Allow Cancel Order / Items',
        compute='_compute_has_cancel_pos_order_access',
        inverse='_set_has_cancel_pos_order_access',
        store=False,
        help='If enabled, the user can cancel POS orders and items from Point of Sale and backend.',
    )

    def _compute_has_cancel_pos_order_access(self):
        group = self.env.ref('custom_acceess_rights.group_allow_cancel_pos_order', raise_if_not_found=False)
        for user in self:
            user.has_cancel_pos_order_access = bool(group and group in user.all_group_ids)

    def _set_has_cancel_pos_order_access(self):
        group = self.env.ref('custom_acceess_rights.group_allow_cancel_pos_order', raise_if_not_found=False)
        if not group:
            return
        for user in self:
            if user.has_cancel_pos_order_access:
                user.group_ids = [Command.link(group.id)]
            else:
                user.group_ids = [Command.unlink(group.id)]
        self.env.registry.clear_cache()

    @api.model
    def _load_pos_data_read(self, records, config):
        read_records = super()._load_pos_data_read(records, config)
        if read_records and records:
            allowed = bool(
                records[:1]._has_group('custom_acceess_rights.group_allow_cancel_pos_order')
            )
            read_records[0]['_has_cancel_pos_order_access'] = allowed
            read_records[0]['has_cancel_pos_order_access'] = allowed
        return read_records
