# -*- coding: utf-8 -*-
from odoo import fields, models


class ResUsers(models.Model):
    _inherit = 'res.users'

    has_delete_pos_order_access = fields.Boolean(
        string='Allow Delete POS Orders',
        compute='_compute_has_delete_pos_order_access',
        inverse='_set_has_delete_pos_order_access',
        store=False,
        help='If enabled, the user can see and use the Delete action on POS Orders.',
    )

    def _compute_has_delete_pos_order_access(self):
        group = self.env.ref(
            'custom_pos_order_delete_access.group_allow_delete_pos_order',
            raise_if_not_found=False,
        )
        for user in self:
            user.has_delete_pos_order_access = group in user.group_ids if group else False

    def _set_has_delete_pos_order_access(self):
        group = self.env.ref(
            'custom_pos_order_delete_access.group_allow_delete_pos_order',
            raise_if_not_found=False,
        )
        if not group:
            return
        for user in self:
            if user.has_delete_pos_order_access:
                user.group_ids = [(4, group.id)]
            else:
                user.group_ids = [(3, group.id)]
