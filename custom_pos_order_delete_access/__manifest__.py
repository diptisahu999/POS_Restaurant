# -*- coding: utf-8 -*-
{
    'name': 'Custom POS Order Delete Access',
    'version': '19.0.1.0.0',
    'category': 'Point of Sale',
    'summary': 'Control Delete button and delete access on POS Orders user-wise',
    'author': 'Techvizor',
    'depends': ['base', 'point_of_sale'],
    'data': [
        'security/groups.xml',
        'views/res_users_views.xml',
    ],
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}
