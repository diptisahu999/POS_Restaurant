# -*- coding: utf-8 -*-
from odoo import _, api, models
from odoo.exceptions import AccessError


class PosOrderCancelAccess(models.Model):
    _inherit = 'pos.order'

    def _has_cancel_pos_order_access(self):
        return (
            self.env.is_superuser()
            or self.env.user.has_group('custom_acceess_rights.group_allow_cancel_pos_order')
        )

    def _check_cancel_pos_order_access(self):
        if not self._has_cancel_pos_order_access():
            raise AccessError(_(
                "Permission Denied: You do not have permission to cancel orders or items. "
                "Please enable 'Allow Cancel Order / Items' in your user access rights."
            ))

    @api.model
    def cancel_order_items(self, order_id=False, order_uuid=False, items=None, reason=''):
        self._check_cancel_pos_order_access()
        return super().cancel_order_items(
            order_id=order_id,
            order_uuid=order_uuid,
            items=items,
            reason=reason,
        )

    @api.model
    def log_full_order_cancel(self, order_id=False, order_uuid=False, reason=''):
        self._check_cancel_pos_order_access()
        return super().log_full_order_cancel(
            order_id=order_id,
            order_uuid=order_uuid,
            reason=reason,
        )

    def action_pos_order_cancel(self):
        if self.env.context.get('from_backend_cancel_action'):
            self._check_cancel_pos_order_access()
        return super().action_pos_order_cancel()
