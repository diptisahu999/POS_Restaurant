# -*- coding: utf-8 -*-
from odoo import models, _
from odoo.exceptions import AccessError


class IrActionsClient(models.Model):
    _inherit = 'ir.actions.client'

    def read(self, fields=None, load='_classic_read'):
        if (
            not self.env.is_superuser()
            and not self.env.user.has_group('pos_employee_sale_details.group_pos_sale_details_access')
        ):
            sd_action = self.env.ref('pos_employee_sale_details.action_pos_employee_sale_details_dashboard', raise_if_not_found=False)
            for action in self:
                if action.tag == 'pos_employee_sale_details.dashboard' or (sd_action and action.id == sd_action.id):
                    raise AccessError(_("You do not have permission to access Sale Details."))
        return super().read(fields=fields, load=load)
