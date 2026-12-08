# -*- coding: utf-8 -*-
from . import models
from . import controllers
from . import report


def post_init_hook(env):
    """Grant financial & cash management view access to existing POS users by default.
    Because it is assigned directly (not via implied_ids), administrators can revoke
    this permission individually on any employee's user form.
    """
    fin_group = env.ref('pos_employee_sale_details.group_pos_sale_details_financial', raise_if_not_found=False)
    pos_user_group = env.ref('point_of_sale.group_pos_user', raise_if_not_found=False)
    if fin_group and pos_user_group:
        users = env['res.users'].sudo().search([('all_group_ids', 'in', [pos_user_group.id])])
        if users:
            fin_group.sudo().write({'user_ids': [(4, u.id) for u in users]})
