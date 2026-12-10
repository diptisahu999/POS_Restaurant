# -*- coding: utf-8 -*-
from odoo import fields, models


class ResUsers(models.Model):
    _inherit = 'res.users'

    hide_kitchen = fields.Boolean(
        string='Hide Kitchen',
        default=False,
        help='If checked, the Kitchen module and all its submenus will be hidden for this user.',
    )
    hide_kitchen_printer = fields.Boolean(
        string='Hide Kitchen Printer',
        default=False,
        help='If checked, the Kitchen Printer module and all its submenus will be hidden for this user.',
    )
    hide_pos = fields.Boolean(
        string='Hide POS',
        default=False,
        help='If checked, the Point of Sale module and all its submenus will be hidden for this user.',
    )

    def write(self, vals):
        res = super().write(vals)
        if any(k in vals for k in ('hide_kitchen', 'hide_kitchen_printer', 'hide_pos')):
            self.env.registry.clear_cache()
        return res
