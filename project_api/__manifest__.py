# -*- coding: utf-8 -*-
{
    'name': 'Project API - Guest & In-Room Dining Mobile API',
    'version': '1.0.0',
    'category': 'Point of Sale/API',
    'summary': 'REST APIs for Guest Mobile App to browse menu and place In-Room Dining food orders',
    'description': """
        Project API for Guest Mobile Application:
        =========================================
        - Menu & Category Browsing:
          - GET  /api/v1/ird/menu (Full Menu Page: categories with nested products & all products list)
          - GET  /api/v1/ird/info
          - GET  /api/v1/ird/categories
          - GET  /api/v1/ird/products (filtered for In-Room Dining, supports ?limit=0 for all)
          - GET  /api/v1/ird/products/<id>
          - GET  /api/v1/ird/rooms
        - Guest Food Ordering:
          - POST /api/v1/ird/orders (places order with Room/Villa number, guest details, items, notes)
          - Automatically creates Draft POS Order in In-Room Dining POS
          - Automatically creates Kitchen Ticket in Kitchen Display (pos_custom_kitchen)
        - Live Order Tracking:
          - GET  /api/v1/ird/orders/<id_or_ref> (tracks kitchen preparation status)
        - Security & Settings:
          - Optional API-Key authentication (header: X-API-Key)
          - Public guest mode supported
    """,
    'author': 'Techvizor',
    'depends': ['base', 'point_of_sale', 'pos_restaurant', 'custom_pos', 'pos_custom_kitchen'],
    'data': [
        'security/ir.model.access.csv',
        'views/pos_order_views.xml',
        'views/res_config_settings_views.xml',
    ],
    'installable': True,
    'application': True,
    'auto_install': False,
    'license': 'LGPL-3',
}
