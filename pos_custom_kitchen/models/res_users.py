# -*- coding: utf-8 -*-
from odoo import api, fields, models


class ResUsers(models.Model):
    _inherit = 'res.users'

    has_pos_discount_access = fields.Boolean(
        string='Allow POS Discount',
        compute='_compute_has_pos_discount_access',
        inverse='_set_has_pos_discount_access',
        store=False,
        help='If enabled, the Discount button in the POS register is enabled and clickable for this user.',
    )

    def _compute_has_pos_discount_access(self):
        group = self.env.ref('pos_custom_kitchen.group_allow_pos_discount', raise_if_not_found=False)
        for user in self:
            user.has_pos_discount_access = group in user.group_ids if group else False

    def _set_has_pos_discount_access(self):
        group = self.env.ref('pos_custom_kitchen.group_allow_pos_discount', raise_if_not_found=False)
        if not group:
            return
        for user in self:
            if user.has_pos_discount_access:
                user.group_ids = [(4, group.id)]
            else:
                user.group_ids = [(3, group.id)]
        self.env.registry.clear_cache()

    @api.model
    def _load_pos_data_read(self, records, config):
        read_records = super()._load_pos_data_read(records, config)
        if read_records and records:
            allowed = bool(
                records[:1]._has_group('pos_custom_kitchen.group_allow_pos_discount')
            )
            read_records[0]['_has_pos_discount_access'] = allowed
            read_records[0]['has_pos_discount_access'] = allowed
        return read_records
