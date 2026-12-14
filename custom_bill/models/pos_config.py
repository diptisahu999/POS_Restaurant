# -*- coding: utf-8 -*-
import base64
import logging
import psycopg2
# pyrefly: ignore [missing-import]
from odoo import api, fields, models

_logger = logging.getLogger(__name__)

# Clean SVG icons encoded in base64 for payment buttons
UPI_ICON_SVG = base64.b64encode(b'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" width="100" height="100">
  <rect width="100" height="100" rx="20" fill="#097939"/>
  <path d="M25 35 L45 65 L40 75 L20 45 Z" fill="#ffffff"/>
  <path d="M45 25 L75 25 L55 75 L25 75 Z" fill="#f37021"/>
  <text x="50" y="90" font-family="Arial,sans-serif" font-size="16" font-weight="bold" fill="#ffffff" text-anchor="middle">UPI</text>
</svg>''').decode('ascii')

NC_ICON_SVG = base64.b64encode(b'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" width="100" height="100">
  <rect width="100" height="100" rx="20" fill="#D32F2F"/>
  <circle cx="50" cy="50" r="38" fill="none" stroke="#ffffff" stroke-width="4"/>
  <text x="50" y="58" font-family="Arial,sans-serif" font-size="30" font-weight="900" fill="#ffffff" text-anchor="middle">NC</text>
  <text x="50" y="80" font-family="Arial,sans-serif" font-size="10" font-weight="bold" fill="#ffffff" text-anchor="middle" letter-spacing="1">NO CHARGE</text>
</svg>''').decode('ascii')


def _setup_custom_bill_pos_configs(env):
    """Ensure all POS configs have their appropriate bill_prefix and bill printing configured."""
    for config in env['pos.config'].search([]):
        vals = {}
        if not config.bill_prefix:
            cname = (config.name or '').upper()
            if 'ARECA' in cname or 'ARICA' in cname:
                prefix = 'ARC'
            elif 'DELIGHT' in cname or 'DDL' in cname:
                prefix = 'DDL'
            elif 'TAKE' in cname or 'AWAY' in cname:
                prefix = 'TA'
            elif 'ROOM' in cname or 'IRD' in cname or 'DINING' in cname:
                prefix = 'IRD'
            else:
                words = [w for w in cname.split() if w]
                prefix = ''.join(w[0] for w in words)[:3] if words else 'ARC'
            vals['bill_prefix'] = prefix
        if hasattr(config, 'iface_printbill') and not config.iface_printbill:
            vals['iface_printbill'] = True
        if hasattr(config, 'iface_splitbill') and not config.iface_splitbill:
            vals['iface_splitbill'] = True
        if vals:
            try:
                with env.cr.savepoint():
                    config.write(vals)
            except psycopg2.errors.SerializationFailure:
                raise
            except Exception as err:
                _logger.warning("Could not write POS config %s: %s", config.name, err)


def _setup_custom_bill_payment_methods(env):
    """Creates/updates default payment methods and assigns them to POS configs, ensuring Cash is available on all shops."""
    company = env.company
    bank_journal = env['account.journal'].search([
        ('type', '=', 'bank'),
        ('company_id', '=', company.id)
    ], limit=1)
    if not bank_journal:
        bank_journal = env['account.journal'].search([('type', '=', 'bank')], limit=1)

    PaymentMethod = env['pos.payment.method']

    # 1. UPI / Online
    upi_pm = PaymentMethod.search([
        ('name', '=', 'UPI / Online'),
        ('company_id', '=', company.id)
    ], limit=1)
    if not upi_pm:
        upi_pm = PaymentMethod.create({
            'name': 'UPI / Online',
            'journal_id': bank_journal.id if bank_journal else False,
            'company_id': company.id,
            'payment_method_type': 'none',
            'image': UPI_ICON_SVG,
        })
    elif not upi_pm.image:
        upi_pm.write({'image': UPI_ICON_SVG})

    # 2. No Charge (NC)
    nc_pm = PaymentMethod.search([
        ('name', '=', 'No Charge (NC)'),
        ('company_id', '=', company.id)
    ], limit=1)

    if not nc_pm:
        nc_pm = PaymentMethod.create({
            'name': 'No Charge (NC)',
            'journal_id': bank_journal.id if bank_journal else False,
            'company_id': company.id,
            'payment_method_type': 'none',
            'image': NC_ICON_SVG,
        })
    elif not nc_pm.image:
        nc_pm.write({'image': NC_ICON_SVG})

    # 3. Primary Cash Payment Method
    cash_pm = PaymentMethod.search([
        ('company_id', '=', company.id),
        ('is_cash_count', '=', True),
    ], limit=1)
    if not cash_pm:
        cash_pm = PaymentMethod.search([
            ('name', 'ilike', 'Cash'),
            ('company_id', '=', company.id)
        ], limit=1)

    # 4. Link required payment methods (UPI, NC, and Cash) to all active POS configs
    pos_configs = env['pos.config'].search([])
    for config in pos_configs:
        commands = []
        if upi_pm and upi_pm.id not in config.payment_method_ids.ids:
            commands.append((4, upi_pm.id))
        if nc_pm and nc_pm.id not in config.payment_method_ids.ids:
            commands.append((4, nc_pm.id))
        if cash_pm and cash_pm.id not in config.payment_method_ids.ids:
            commands.append((4, cash_pm.id))

        if commands:
            try:
                with env.cr.savepoint():
                    config.with_context(bypass_payment_method_ids_forbidden_change=True).write({
                        'payment_method_ids': commands
                    })
                    env.cr.execute(
                        "UPDATE pos_config SET last_data_change = NOW(), write_date = NOW() WHERE id = %s;",
                        (config.id,),
                    )
                _logger.info("Updated payment methods for POS shop %s: added %s", config.name, commands)
            except psycopg2.errors.SerializationFailure:
                raise
            except Exception as w_err:
                _logger.warning("Could not write payment_method_ids on config %s: %s", config.name, w_err)


class PosPaymentMethod(models.Model):
    _inherit = 'pos.payment.method'

    def _is_write_forbidden(self, fields):
        # Whitelist fields so Cash and other methods can be assigned / modified across POS shops without open session errors
        return super()._is_write_forbidden(fields - {'image', 'name', 'config_ids', 'sequence'})

    @api.constrains('config_ids', 'is_cash_count', 'journal_id')
    def _check_cash_method_single_shop(self):
        # Allow assigning the same Cash payment method to multiple POS Shops (ARECA, Daily Delight Cafe, etc.)
        pass


class PosConfig(models.Model):
    _inherit = 'pos.config'

    bill_prefix = fields.Char(
        string='Bill Prefix',
        help='Prefix for Bill Number on receipts and reports (e.g. ARC for Areca, DDL for Daily Delight Cafe, TA for Take Away, IRD for In Room Dining)'
    )
    upi_id = fields.Char(
        string='UPI ID / VPA',
        default='merchant@upi',
        help='UPI Virtual Payment Address for customer QR payments (e.g. restaurant@upi, 9876543210@paytm)'
    )
    show_upi_qr_on_bill = fields.Boolean(
        string='Show UPI QR Code on Bill',
        default=True,
        help='Display a dynamic UPI QR Code on restaurant bills and receipts for instant scanning and payment'
    )

    @api.constrains('payment_method_ids')
    def _check_payment_method_ids_journal(self):
        # Allow sharing cash payment methods across multiple POS shops without validation error on register open
        pass

    @api.model
    def _load_pos_data_fields(self, config_id):
        try:
            with self.env.cr.savepoint():
                _setup_custom_bill_payment_methods(self.env)
                _setup_custom_bill_pos_configs(self.env)
        except psycopg2.errors.SerializationFailure:
            raise
        except Exception as e:
            _logger.warning("Could not auto-setup payment methods or pos configs: %s", e)
        res = super()._load_pos_data_fields(config_id)
        if res and 'bill_prefix' not in res:
            res.append('bill_prefix')
        return res