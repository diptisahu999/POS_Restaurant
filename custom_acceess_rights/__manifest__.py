# -*- coding: utf-8 -*-
{
    'name': 'Custom Access Rights',
    'version': '19.0.1.0.0',
    'category': 'Point of Sale',
    'summary': 'Per-user access toggles for Kitchen, Kitchen Printer, POS, and Cancel Order/Items',
    'description': 'Adds per-user toggles on the user form to hide Kitchen, Kitchen Printer, and POS modules and control POS Order/Item cancel access.',
    'author': 'Techvizor',
    'depends': ['base', 'point_of_sale', 'pos_custom_kitchen', 'custom_kitchen_printer', 'custom_cancel_order'],
    'data': [
        'security/cancel_order_groups.xml',
        'views/res_users_views.xml',
        'views/res_users_cancel_views.xml',
        'views/pos_order_cancel_views.xml',
    ],
    'assets': {
        'point_of_sale._assets_pos': [
            'custom_acceess_rights/static/src/app/services/pos_cancel_access.js',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
    'license': 'LGPL-3',
}
