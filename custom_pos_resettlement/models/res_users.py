# -*- coding: utf-8 -*-
from odoo import api, fields, models


class ResUsers(models.Model):
    _inherit = 'res.users'

    has_payment_resettlement_access = fields.Boolean(
        string='Allow Payment Resettlement',
        compute='_compute_has_payment_resettlement_access',
        inverse='_set_has_payment_resettlement_access',
        store=False,
        help='Allows the user to resettle payments on paid POS orders in an open session.',
    )

    def _compute_has_payment_resettlement_access(self):
        group = self.env.ref('custom_pos_resettlement.group_allow_payment_resettlement', raise_if_not_found=False)
        for user in self:
            user.has_payment_resettlement_access = group in user.group_ids if group else False

    def _set_has_payment_resettlement_access(self):
        group = self.env.ref('custom_pos_resettlement.group_allow_payment_resettlement', raise_if_not_found=False)
        if not group:
            return
        for user in self:
            if user.has_payment_resettlement_access:
                user.group_ids = [(4, group.id)]
            else:
                user.group_ids = [(3, group.id)]

    @api.model
    def _load_pos_data_read(self, records, config):
        read_records = super()._load_pos_data_read(records, config)
        if read_records and records:
            allowed = bool(
                records[:1]._has_group('custom_pos_resettlement.group_allow_payment_resettlement')
            )
            read_records[0]['_has_payment_resettlement_access'] = allowed
            read_records[0]['has_payment_resettlement_access'] = allowed
        return read_records
