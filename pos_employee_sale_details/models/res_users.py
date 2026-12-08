# -*- coding: utf-8 -*-
from odoo import Command, models, fields


class ResUsers(models.Model):
    _inherit = 'res.users'

    has_sale_details_access = fields.Boolean(
        string='Allow Sale Details Access',
        compute='_compute_has_sale_details_access',
        inverse='_set_has_sale_details_access',
        store=False,
        help='If enabled, the user can view and access the Sale Details module and reports.',
    )

    def _compute_has_sale_details_access(self):
        group = self.env.ref('pos_employee_sale_details.group_pos_sale_details_access', raise_if_not_found=False)
        for user in self:
            user.has_sale_details_access = bool(group and group in user.all_group_ids)

    def _set_has_sale_details_access(self):
        group = self.env.ref('pos_employee_sale_details.group_pos_sale_details_access', raise_if_not_found=False)
        if not group:
            return
        for user in self:
            if user.has_sale_details_access:
                user.group_ids = [Command.link(group.id)]
            else:
                user.group_ids = [Command.unlink(group.id)]
        self.env.registry.clear_cache()
