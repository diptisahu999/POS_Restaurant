# -*- coding: utf-8 -*-
from odoo import api, models


class IrUiMenu(models.Model):
    _inherit = 'ir.ui.menu'

    @api.model
    def _visible_menu_ids(self, debug=False):
        visible_ids = super()._visible_menu_ids(debug=debug)
        if self.env.is_superuser():
            return visible_ids

        if not self.env.user.has_group('pos_employee_sale_details.group_pos_sale_details_access'):
            sd_menu = self.env.ref('pos_employee_sale_details.menu_pos_sale_details_root', raise_if_not_found=False)
            if sd_menu:
                sd_menus = self.search([('id', 'child_of', sd_menu.id)])
                visible_ids = frozenset(visible_ids - set(sd_menus.ids))

        return visible_ids
