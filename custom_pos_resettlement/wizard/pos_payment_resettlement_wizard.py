# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class PosPaymentResettlementWizard(models.TransientModel):
    _name = 'custom.pos.payment.resettlement.wizard'
    _description = 'POS Payment Resettlement Wizard'

    order_id = fields.Many2one('pos.order', string='POS Order', required=True, readonly=True)
    config_id = fields.Many2one('pos.config', related='order_id.config_id', readonly=True)
    currency_id = fields.Many2one('res.currency', related='order_id.currency_id', readonly=True)
    amount_total = fields.Monetary(string='Order Total', related='order_id.amount_total', currency_field='currency_id', readonly=True)
    available_payment_method_ids = fields.Many2many(
        'pos.payment.method',
        related='order_id.available_payment_method_ids',
        readonly=True,
    )
    partner_id = fields.Many2one('res.partner', string='Customer')
    current_payment_summary = fields.Char(string='Current Settlement', readonly=True)
    nc_reason = fields.Char(string='NC Reason')
    reason = fields.Char(string='Resettlement Reason')
    line_ids = fields.One2many(
        'custom.pos.payment.resettlement.wizard.line',
        'wizard_id',
        string='New Payment Lines',
    )
    new_total = fields.Monetary(
        string='New Payment Total',
        compute='_compute_totals',
        currency_field='currency_id',
    )
    difference = fields.Monetary(
        string='Remaining / Change',
        compute='_compute_totals',
        currency_field='currency_id',
    )

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        order_id = res.get('order_id') or self.env.context.get('default_order_id')
        if order_id:
            order = self.env['pos.order'].browse(order_id)
            if order.exists():
                order._check_resettlement_allowed()
                res['current_payment_summary'] = order._format_payment_summary(order.payment_ids)
                res['nc_reason'] = order.nc_reason or ''
                res['partner_id'] = order.partner_id.id or False
                non_change = order.payment_ids.filtered(lambda p: not p.is_change)
                res['line_ids'] = [
                    (0, 0, {
                        'payment_method_id': p.payment_method_id.id,
                        'amount': p.amount,
                        'nc_reason': getattr(p, 'nc_reason', '') or '',
                    })
                    for p in non_change
                ]
        return res

    @api.depends('line_ids.amount', 'amount_total')
    def _compute_totals(self):
        for wiz in self:
            total = sum(wiz.line_ids.mapped('amount'))
            wiz.new_total = total
            wiz.difference = (wiz.amount_total or 0.0) - total

    def action_confirm_resettlement(self):
        self.ensure_one()
        if not self.line_ids:
            raise ValidationError(_("Please add at least one payment line."))
        payments_vals = [
            {
                'payment_method_id': line.payment_method_id.id,
                'amount': line.amount,
                'nc_reason': line.nc_reason or '',
            }
            for line in self.line_ids
        ]
        self.order_id.action_resettle_payments(
            payments_vals=payments_vals,
            nc_reason=self.nc_reason or '',
            reason=self.reason or '',
            partner_id=self.partner_id.id or False,
        )
        return {'type': 'ir.actions.act_window_close'}


class PosPaymentResettlementWizardLine(models.TransientModel):
    _name = 'custom.pos.payment.resettlement.wizard.line'
    _description = 'POS Payment Resettlement Wizard Line'

    wizard_id = fields.Many2one('custom.pos.payment.resettlement.wizard', required=True, ondelete='cascade')
    currency_id = fields.Many2one('res.currency', related='wizard_id.currency_id', readonly=True)
    payment_method_id = fields.Many2one('pos.payment.method', string='Payment Method', required=True)
    amount = fields.Monetary(string='Amount', required=True, currency_field='currency_id')
    nc_reason = fields.Char(string='NC Reason')
