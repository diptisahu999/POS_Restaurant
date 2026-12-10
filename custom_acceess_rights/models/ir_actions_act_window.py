# -*- coding: utf-8 -*-
from odoo import models, _
from odoo.exceptions import AccessError


POS_ACTION_XMLIDS = (
    'point_of_sale.action_pos_config_kanban',
    'point_of_sale.action_pos_config_tree',
    'point_of_sale.action_pos_pos_form',
    'point_of_sale.action_pos_session',
    'point_of_sale.action_pos_configuration',
    'point_of_sale.action_pos_payment_method_form',
    'point_of_sale.action_pos_payment_form',
    'point_of_sale.action_report_pos_order_all',
    'point_of_sale.action_pos_preset_form',
    'point_of_sale.action_pos_bill',
    'point_of_sale.action_report_pos_details',
    'point_of_sale.action_report_pos_daily_sales_reports',
    'point_of_sale.product_template_action_pos_product',
    'point_of_sale.product_product_action',
    'point_of_sale.product_pos_category_action',
    'point_of_sale.action_pos_note_model',
    'point_of_sale.action_pos_printer_form',
    'pos_restaurant.action_restaurant_floor_form',
    'custom_transaction_details.action_pos_transaction_wizard',
    'custom_transaction_details.action_pos_transaction_details',
    'custom_pos_resettlement.action_pos_payment_resettlement',
    'project_api.action_food_order_payment',
)


class IrActionsActWindow(models.Model):
    _inherit = 'ir.actions.act_window'

    def _get_action_dict(self):
        self.ensure_one()
        if not self.env.is_superuser():
            user = self.env.user
            if getattr(user, 'hide_kitchen', False):
                kitchen_act = self.env.ref('pos_custom_kitchen.action_pos_kitchen_display', raise_if_not_found=False)
                if kitchen_act and self.id == kitchen_act.id:
                    raise AccessError(_("You do not have permission to access Kitchen."))

            if getattr(user, 'hide_kitchen_printer', False):
                kp_ids = {
                    act.id
                    for act in (
                        self.env.ref('custom_kitchen_printer.action_pos_kitchen_printer_logs', raise_if_not_found=False),
                        self.env.ref('custom_kitchen_printer.action_pos_kitchen_printers_setup', raise_if_not_found=False),
                        self.env.ref('point_of_sale.action_pos_printer_form', raise_if_not_found=False),
                    )
                    if act
                }
                if self.id in kp_ids:
                    raise AccessError(_("You do not have permission to access Kitchen Printer."))

            if getattr(user, 'hide_pos', False):
                pos_ids = {
                    act.id
                    for x in POS_ACTION_XMLIDS
                    if (act := self.env.ref(x, raise_if_not_found=False))
                }
                if self.path == 'point-of-sale' or self.id in pos_ids:
                    raise AccessError(_("You do not have permission to access Point of Sale."))

        return super()._get_action_dict()
