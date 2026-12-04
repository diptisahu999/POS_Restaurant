# -*- coding: utf-8 -*-
from markupsafe import Markup

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_round, formatLang


def _is_nc_payment_method(payment_method):
    name = (payment_method.name or '').lower().strip()
    return 'no charge' in name or '(nc)' in name or name == 'nc'


class PosOrder(models.Model):
    _inherit = 'pos.order'

    resettlement_ids = fields.One2many(
        'pos.payment.resettlement',
        'order_id',
        string='Resettlement History',
        readonly=True,
    )
    resettlement_count = fields.Integer(
        string='Resettlements',
        compute='_compute_resettlement_count',
    )
    can_resettle_payment = fields.Boolean(
        string='Can Resettle Payment',
        compute='_compute_can_resettle_payment',
    )

    @api.depends('resettlement_ids')
    def _compute_resettlement_count(self):
        for order in self:
            order.resettlement_count = len(order.resettlement_ids)

    def _compute_can_resettle_payment(self):
        has_access = self.env.user.has_group('custom_pos_resettlement.group_allow_payment_resettlement')
        for order in self:
            order.can_resettle_payment = bool(
                has_access
                and order.state == 'paid'
                and order.session_id.state == 'opened'
                and not order.account_move
            )

    def _check_resettlement_allowed(self):
        self.ensure_one()
        if not self.env.user.has_group('custom_pos_resettlement.group_allow_payment_resettlement'):
            raise AccessError(_(
                "You do not have permission to resettle payments. "
                "Please enable 'Allow Payment Resettlement' in your user settings."
            ))
        if self.state != 'paid':
            raise UserError(_("Only paid POS orders can be resettled (current status: %s).") % self.state)
        if self.session_id.state != 'opened':
            raise UserError(_("Cannot resettle payments because the POS session '%s' is not open.") % self.session_id.name)
        if self.account_move:
            raise UserError(_("Cannot resettle payments for an order that already has an invoice."))

    def _format_payment_summary(self, payments):
        self.ensure_one()
        non_change = payments.filtered(lambda p: not p.is_change)
        if not non_change:
            return _("None")
        parts = []
        for p in non_change:
            amt = formatLang(self.env, p.amount, currency_obj=self.currency_id)
            parts.append(f"{p.payment_method_id.name}: {amt}")
        return ", ".join(parts)

    def action_open_resettlement_wizard(self):
        """Open the backend Resettlement Wizard for this paid order."""
        self._check_resettlement_allowed()
        return {
            'name': _('Resettle Payment - %s') % (self.pos_reference or self.name),
            'type': 'ir.actions.act_window',
            'res_model': 'custom.pos.payment.resettlement.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_order_id': self.id,
                'default_partner_id': self.partner_id.id or False,
            },
        }

    def action_resettle_payments(self, payments_vals, nc_reason='', reason='', partner_id=None):
        """Atomically replace payments on a paid open-session POS order and log the resettlement."""
        self._check_resettlement_allowed()

        if not payments_vals:
            raise ValidationError(_("Please add at least one payment method before confirming resettlement."))

        currency = self.currency_id
        config = self.config_id
        allowed_pm_ids = set(config.payment_method_ids.ids)
        is_refund_order = self._is_refund_or_return_order()

        cleaned_vals = []
        has_cash_line = False
        has_nc_line = False
        requires_customer = False
        line_nc_reason = ''

        PaymentMethod = self.env['pos.payment.method']
        for item in payments_vals:
            pm_id = int(item.get('payment_method_id') or 0)
            pm = PaymentMethod.browse(pm_id)
            if not pm.exists() or pm.id not in allowed_pm_ids:
                raise ValidationError(_("Payment method '%s' is not allowed on POS '%s'.") % (pm.display_name or pm_id, config.name))

            amount = currency.round(float(item.get('amount') or 0.0))
            if currency.is_zero(amount) and not currency.is_zero(self.amount_total):
                continue
            if not is_refund_order and amount < -0.01:
                raise ValidationError(_("Payment amount (%.2f) cannot be negative for a non-refund order.") % amount)

            if pm.is_cash_count:
                has_cash_line = True
            if pm.split_transactions:
                requires_customer = True

            is_nc = _is_nc_payment_method(pm) or bool(item.get('nc_reason'))
            if is_nc:
                has_nc_line = True
                if item.get('nc_reason'):
                    line_nc_reason = str(item['nc_reason']).strip()

            cleaned_vals.append({
                'payment_method': pm,
                'amount': amount,
                'is_nc': is_nc,
                'nc_reason': str(item.get('nc_reason') or '').strip(),
                'card_type': item.get('card_type') or False,
                'card_brand': item.get('card_brand') or False,
                'card_no': item.get('card_no') or False,
                'cardholder_name': item.get('cardholder_name') or False,
                'payment_ref_no': item.get('payment_ref_no') or False,
                'transaction_id': item.get('transaction_id') or False,
            })

        if not cleaned_vals:
            raise ValidationError(_("Please enter a valid non-zero payment amount."))

        if partner_id is not None:
            if partner_id:
                partner = self.env['res.partner'].browse(int(partner_id))
                if not partner.exists():
                    raise ValidationError(_("Selected customer does not exist."))
                if self.partner_id != partner:
                    self.write({'partner_id': partner.id})
            elif not requires_customer:
                self.write({'partner_id': False})

        if requires_customer and not self.partner_id:
            raise ValidationError(_("A Customer must be selected for this payment method."))

        final_nc_reason = ''
        if has_nc_line:
            final_nc_reason = (nc_reason or line_nc_reason or self.nc_reason or '').strip()
            if not final_nc_reason:
                raise ValidationError(_("Please enter an NC Reason for the No Charge (NC) payment."))

        total_entered = currency.round(sum(v['amount'] for v in cleaned_vals))
        if not config.cash_rounding or (config.only_round_cash_method and not has_cash_line):
            expected_total = self.amount_total
        else:
            expected_total = float_round(
                self.amount_total,
                precision_rounding=config.rounding_method.rounding,
                rounding_method=config.rounding_method.rounding_method,
            )

        diff = currency.round(expected_total - total_entered)
        if self.amount_total >= 0:
            if currency.compare_amounts(total_entered, expected_total) < 0:
                if config.cash_rounding and has_cash_line and config.rounding_method:
                    max_diff = (
                        currency.round(config.rounding_method.rounding / 2)
                        if config.rounding_method.rounding_method == 'HALF-UP'
                        else currency.round(config.rounding_method.rounding)
                    )
                    if abs(diff) > max_diff:
                        raise ValidationError(_(
                            "Total payment (%.2f) is less than order total (%.2f)."
                        ) % (total_entered, expected_total))
                else:
                    raise ValidationError(_(
                        "Total payment (%.2f) is less than order total (%.2f)."
                    ) % (total_entered, expected_total))

            if currency.compare_amounts(diff, 0) < 0 and not has_cash_line:
                raise ValidationError(_("Non-cash payment total cannot exceed the order total."))
        else:
            if currency.compare_amounts(total_entered, expected_total) > 0:
                raise ValidationError(_(
                    "Refund payment total (%.2f) does not match order total (%.2f)."
                ) % (total_entered, expected_total))

        old_payments = self.payment_ids
        old_summary = self._format_payment_summary(old_payments)
        old_nc_reason = self.nc_reason or ''
        base_payment_date = old_payments.filtered(lambda p: not p.is_change)[:1].payment_date or self.date_order or fields.Datetime.now()

        change_amount = currency.round(expected_total - total_entered)
        cash_pm = self.session_id.payment_method_ids.filtered('is_cash_count')[:1]
        if not currency.is_zero(change_amount) and not cash_pm:
            raise UserError(_("No cash payment method configured on this session to record return change."))

        # Replace payment rows inside the same transaction
        old_payments.unlink()
        PosPayment = self.env['pos.payment']
        for entry in cleaned_vals:
            pm = entry['payment_method']
            pay_vals = {
                'name': self.pos_reference or self.name,
                'pos_order_id': self.id,
                'amount': entry['amount'],
                'payment_method_id': pm.id,
                'payment_date': base_payment_date,
                'is_change': False,
            }
            if entry['is_nc']:
                pay_vals['nc_reason'] = entry['nc_reason'] or final_nc_reason
            for extra_key in ('card_type', 'card_brand', 'card_no', 'cardholder_name', 'payment_ref_no', 'transaction_id'):
                if entry[extra_key]:
                    pay_vals[extra_key] = entry[extra_key]
            PosPayment.create(pay_vals)

        if not currency.is_zero(change_amount):
            PosPayment.create({
                'name': _('return'),
                'pos_order_id': self.id,
                'amount': change_amount,
                'payment_method_id': cash_pm.id,
                'payment_date': base_payment_date,
                'is_change': True,
            })

        self.write({
            'amount_paid': self._compute_amount_paid(),
            'amount_return': -sum(p.amount for p in self.payment_ids if p.amount < 0),
            'nc_reason': final_nc_reason or False,
        })

        new_summary = self._format_payment_summary(self.payment_ids)
        clean_reason = (reason or '').strip()

        self.env['pos.payment.resettlement'].create({
            'order_id': self.id,
            'resettled_by': self.env.uid,
            'resettled_at': fields.Datetime.now(),
            'old_payments_summary': old_summary,
            'new_payments_summary': new_summary,
            'old_nc_reason': old_nc_reason or False,
            'new_nc_reason': final_nc_reason or False,
            'reason': clean_reason or False,
        })

        body = Markup("<p><b>%s</b></p><ul><li>%s: %s</li><li>%s: %s</li>") % (
            _("Payment Resettlement"),
            _("Previous"),
            old_summary,
            _("Updated"),
            new_summary,
        )
        if clean_reason:
            body += Markup("<li>%s: %s</li>") % (_("Reason"), clean_reason)
        body += Markup("</ul>")
        self.message_post(body=body)

        return True
