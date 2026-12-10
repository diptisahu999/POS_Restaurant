# -*- coding: utf-8 -*-
from odoo import api, models


class IrUiMenu(models.Model):
    _inherit = 'ir.ui.menu'

    @api.model
    def _visible_menu_ids(self, debug=False):
        visible_ids = super()._visible_menu_ids(debug=debug)
        if self.env.is_superuser():
            return visible_ids

        user = self.env.user
        to_hide_roots = []
        if getattr(user, 'hide_kitchen', False):
            to_hide_roots.append('pos_custom_kitchen.menu_pos_kitchen_root')
        if getattr(user, 'hide_kitchen_printer', False):
            to_hide_roots.append('custom_kitchen_printer.menu_custom_kitchen_printer_root')
            to_hide_roots.append('custom_kitchen_printer.menu_pos_kitchen_printers_config')
        if getattr(user, 'hide_pos', False):
            to_hide_roots.append('point_of_sale.menu_point_root')

        if to_hide_roots:
            menus_to_remove = set()
            for xmlid in to_hide_roots:
                root = self.env.ref(xmlid, raise_if_not_found=False)
                if root:
                    children = self.search([('id', 'child_of', root.id)])
                    menus_to_remove.update(children.ids)
            if menus_to_remove:
                visible_ids = frozenset(visible_ids - menus_to_remove)

        return visible_ids
