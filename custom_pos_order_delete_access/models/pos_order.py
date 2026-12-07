# -*- coding: utf-8 -*-
from odoo import api, models, _
from odoo.exceptions import AccessError


class PosOrder(models.Model):
    _inherit = 'pos.order'

    def _has_pos_order_delete_access(self):
        return (
            self.env.is_superuser()
            or self.env.user.has_group('custom_pos_order_delete_access.group_allow_delete_pos_order')
        )

    @api.model
    def _get_view_cache_key(self, view_id=None, view_type='form', **options):
        return super()._get_view_cache_key(view_id=view_id, view_type=view_type, **options) + (
            self._has_pos_order_delete_access(),
        )

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        arch, view = super()._get_view(view_id=view_id, view_type=view_type, **options)
        if view_type in ('list', 'tree', 'form', 'kanban') and not self._has_pos_order_delete_access():
            arch.attrib['delete'] = 'false'
        return arch, view

    def unlink(self):
        if not self.env.su and not self._has_pos_order_delete_access():
            raise AccessError(_(
                "You do not have permission to delete POS Orders. "
                "Please enable 'Allow Delete POS Orders' in your user settings."
            ))
        return super().unlink()
