# -*- coding: utf-8 -*-
{
    'name': 'Custom Access Rights',
    'version': '19.0.1.0.0',
    'category': 'Point of Sale',
    'summary': 'Hide Kitchen, Kitchen Printer, and Point of Sale modules per user',
    'description': 'Adds per-user toggles on the user form to hide Kitchen, Kitchen Printer, and Point of Sale.',
    'author': 'Techvizor',
    'depends': ['base', 'point_of_sale', 'pos_custom_kitchen', 'custom_kitchen_printer'],
    'data': [
        'views/res_users_views.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
    'license': 'LGPL-3',
}
