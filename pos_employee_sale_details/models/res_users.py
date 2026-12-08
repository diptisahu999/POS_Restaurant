# -*- coding: utf-8 -*-
from odoo import Command, models, fields


class ResUsers(models.Model):
    _inherit = 'res.users'

    has_sale_details_financial_access = fields.Boolean(
        string='Sale Details: Financial & Cash Access',
        compute='_compute_sale_details_access',
        inverse='_set_sale_details_financial_access',
        store=False,
        help='Allows the user to view Money Flow, Cash Management, and Cash Collection reports.',
    )
    has_sale_details_manager_access = fields.Boolean(
        string='Sale Details: Full Manager Access',
        compute='_compute_sale_details_access',
        inverse='_set_sale_details_manager_access',
        store=False,
        help='Allows full Sale Details access across all POS outlets and cashiers.',
    )
    restrict_sale_details_own_only = fields.Boolean(
        string='Sale Details: Restrict to Own Orders Only',
        compute='_compute_sale_details_access',
        inverse='_set_sale_details_own_only',
        store=False,
        help='If enabled, restricts this user to seeing only orders handled by themselves.',
    )

    def _compute_sale_details_access(self):
        fin_group = self.env.ref('pos_employee_sale_details.group_pos_sale_details_financial', raise_if_not_found=False)
        mgr_group = self.env.ref('pos_employee_sale_details.group_pos_sale_details_manager', raise_if_not_found=False)
        own_group = self.env.ref('pos_employee_sale_details.group_pos_sale_details_own_only', raise_if_not_found=False)
        for user in self:
            user.has_sale_details_financial_access = bool(fin_group and fin_group in user.all_group_ids)
            user.has_sale_details_manager_access = bool(mgr_group and mgr_group in user.all_group_ids)
            user.restrict_sale_details_own_only = bool(own_group and own_group in user.all_group_ids)

    def _set_sale_details_financial_access(self):
        fin_group = self.env.ref('pos_employee_sale_details.group_pos_sale_details_financial', raise_if_not_found=False)
        if not fin_group:
            return
        for user in self:
            if user.has_sale_details_financial_access:
                user.group_ids = [Command.link(fin_group.id)]
            else:
                user.group_ids = [Command.unlink(fin_group.id)]

    def _set_sale_details_manager_access(self):
        mgr_group = self.env.ref('pos_employee_sale_details.group_pos_sale_details_manager', raise_if_not_found=False)
        if not mgr_group:
            return
        for user in self:
            if user.has_sale_details_manager_access:
                user.group_ids = [Command.link(mgr_group.id)]
            else:
                user.group_ids = [Command.unlink(mgr_group.id)]

    def _set_sale_details_own_only(self):
        own_group = self.env.ref('pos_employee_sale_details.group_pos_sale_details_own_only', raise_if_not_found=False)
        if not own_group:
            return
        for user in self:
            if user.restrict_sale_details_own_only:
                user.group_ids = [Command.link(own_group.id)]
            else:
                user.group_ids = [Command.unlink(own_group.id)]
