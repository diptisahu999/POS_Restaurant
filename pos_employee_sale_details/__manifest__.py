# -*- coding: utf-8 -*-
{
    'name': 'Sale Details',
    'version': '19.0.1.0.0',
    'category': 'Point of Sale',
    'summary': 'Restaurant POS Employee Sales, Money Flow, Order Details & Reporting Dashboard',
    'description': """
Sale Details - Restaurant POS Employee Sales & Financial Reporting
==================================================================
Dedicated sidebar application for restaurant employees, cashiers, and POS operators
to track and analyze their own POS sales, orders, payments, and cash handling.

Features:
- 15 Dynamic Sales & Payment Summary KPI Cards
- Searchable, Sortable, Paginated POS Orders Table
- Complete Order Breakdown (Order, Product, Payment & Restaurant/KOT Info)
- Money Flow & Financial Analysis (Sales, Payments & Cash Management)
- 15+ Multi-Filter Controls with Active Filter Indicators
- 9 Filter-Aware Reports in Excel (.xlsx) & PDF (.pdf)
- Strict Backend Employee Record-Level & Permission Security
    """,
    'author': 'Techvizor',
    'depends': [
        'base',
        'web',
        'point_of_sale',
        'pos_restaurant',
        'pos_hr',
        'hr',
    ],
    'data': [
        'security/groups.xml',
        'security/ir.model.access.csv',
        'views/res_users_views.xml',
        'views/sale_details_menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'pos_employee_sale_details/static/src/components/**/*.scss',
            'pos_employee_sale_details/static/src/components/**/*.xml',
            'pos_employee_sale_details/static/src/components/**/*.js',
        ],
    },
    'installable': True,
    'application': True,
    'auto_install': False,
    'post_init_hook': 'post_init_hook',
    'license': 'LGPL-3',
}
