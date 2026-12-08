# -*- coding: utf-8 -*-
from . import models
from . import controllers
from . import report


def post_init_hook(env):
    """Grant Sale Details access to existing POS users & managers once on install.
    Administrators can toggle this permission ON or OFF per user at any time.
    """
    sd_group = env.ref('pos_employee_sale_details.group_pos_sale_details_access', raise_if_not_found=False)
    pos_user_group = env.ref('point_of_sale.group_pos_user', raise_if_not_found=False)
    pos_mgr_group = env.ref('point_of_sale.group_pos_manager', raise_if_not_found=False)
    if sd_group and (pos_user_group or pos_mgr_group):
        gids = [g.id for g in (pos_user_group, pos_mgr_group) if g]
        users = env['res.users'].sudo().search([('all_group_ids', 'in', gids)])
        if users:
            sd_group.sudo().write({'user_ids': [(4, u.id) for u in users]})
