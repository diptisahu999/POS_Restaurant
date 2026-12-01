# -*- coding: utf-8 -*-
from odoo import fields, models


class PosPaymentResettlement(models.Model):
    """Audit log recording every payment resettlement performed on a POS order."""

    _name = 'pos.payment.resettlement'
    _description = 'POS Payment Resettlement History'
    _order = 'resettled_at desc, id desc'

    order_id = fields.Many2one(
        'pos.order',
        string='POS Order',
        required=True,
        ondelete='cascade',
        index=True,
    )
    order_ref = fields.Char(
        string='Receipt / Bill Ref',
        related='order_id.pos_reference',
        store=True,
        readonly=True,
    )
    session_id = fields.Many2one(
        'pos.session',
        string='Session',
        related='order_id.session_id',
        store=True,
        readonly=True,
    )
    config_id = fields.Many2one(
        'pos.config',
        string='POS Outlet',
        related='order_id.config_id',
        store=True,
        readonly=True,
    )
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        related='order_id.company_id',
        store=True,
        readonly=True,
    )
    currency_id = fields.Many2one(
        'res.currency',
        related='order_id.currency_id',
        readonly=True,
    )
    amount_total = fields.Monetary(
        string='Order Total',
        related='order_id.amount_total',
        currency_field='currency_id',
        readonly=True,
    )
    resettled_by = fields.Many2one(
        'res.users',
        string='Resettled By',
        default=lambda self: self.env.user,
        required=True,
        readonly=True,
    )
    resettled_at = fields.Datetime(
        string='Resettled On',
        default=fields.Datetime.now,
        required=True,
        readonly=True,
    )
    old_payments_summary = fields.Char(
        string='Previous Settlement',
        required=True,
        readonly=True,
    )
    new_payments_summary = fields.Char(
        string='New Settlement',
        required=True,
        readonly=True,
    )
    old_nc_reason = fields.Char(string='Previous NC Reason', readonly=True)
    new_nc_reason = fields.Char(string='New NC Reason', readonly=True)
    reason = fields.Char(string='Resettlement Reason', readonly=True)
