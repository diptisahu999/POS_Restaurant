# -*- coding: utf-8 -*-
from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    ird_pos_config_id = fields.Many2one(
        'pos.config',
        string='In-Room Dining POS Outlet',
        config_parameter='project_api.ird_pos_config_id',
        help='Select the POS outlet used for In-Room Dining guest orders.'
    )

    ird_api_key = fields.Char(
        string='Guest Mobile API Key',
        config_parameter='project_api.ird_api_key',
        help='Optional secret API key. If configured, client requests must pass header "X-API-Key: <key>". Leave blank to allow open guest access.'
    )

    ird_unpaid_expiry_minutes = fields.Integer(
        string='Unpaid Food Order Expiry (Minutes)',
        default=120,
        config_parameter='project_api.ird_unpaid_expiry_minutes',
        help='Automatically delete unpaid food orders if payment status is not changed to paid within this many minutes (default: 120 minutes = 2 hours). Set to 0 to disable auto-deletion.',
    )

    def set_values(self):
        super().set_values()
        if (self.ird_unpaid_expiry_minutes or 0) <= 0:
            self.env['ir.config_parameter'].sudo().set_param(
                'project_api.ird_unpaid_expiry_minutes', '0'
            )
