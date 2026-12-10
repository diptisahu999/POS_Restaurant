# -*- coding: utf-8 -*-
from odoo import Command, api, models


class IrFilters(models.Model):
    _inherit = 'ir.filters'

    def _clear_conflicting_default_filters(self):
        """Ensure at most one global default filter exists per (model, action, embedded action)."""
        for rec in self:
            domain = [
                ('id', '!=', rec.id),
                ('model_id', '=', rec.model_id),
                ('is_default', '=', True),
                ('action_id', '=', rec.action_id.id or False),
                ('embedded_action_id', '=', rec.embedded_action_id.id or False),
            ]
            if rec.embedded_action_id and rec.embedded_parent_res_id:
                domain.append(('embedded_parent_res_id', '=', rec.embedded_parent_res_id))
            else:
                domain.append(('embedded_parent_res_id', 'in', [0, False]))
            others = self.sudo().search(domain)
            if others:
                others.write({'is_default': False})

    @api.model_create_multi
    def create(self, vals_list):
        normalized = []
        for vals in vals_list:
            v = dict(vals)
            if v.get('is_default'):
                # Default filters must apply globally to all users across every session.
                v['user_ids'] = [Command.clear()]
            normalized.append(v)
        filters = super().create(normalized)
        filters.filtered('is_default')._clear_conflicting_default_filters()
        return filters

    def write(self, vals):
        v = dict(vals)
        if v.get('is_default'):
            v['user_ids'] = [Command.clear()]
        res = super().write(v)
        if v.get('is_default'):
            self.filtered('is_default')._clear_conflicting_default_filters()
        return res

    @api.model
    def _sync_global_default_filters(self):
        """Sync existing default filters so each view/action has one global default filter."""
        defaults = self.sudo().search([('is_default', '=', True)], order='id desc')
        seen_keys = set()
        for rec in defaults:
            key = (
                rec.model_id,
                rec.action_id.id or False,
                rec.embedded_action_id.id or False,
                rec.embedded_parent_res_id or 0,
            )
            if key in seen_keys:
                rec.write({'is_default': False})
            else:
                seen_keys.add(key)
                if rec.user_ids:
                    rec.write({'user_ids': [Command.clear()]})
