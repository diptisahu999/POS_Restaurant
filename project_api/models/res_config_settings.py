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
