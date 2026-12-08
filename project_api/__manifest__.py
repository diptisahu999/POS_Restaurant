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
          - GET  /api/v1/ird/products (filtered by POS outlet, supports ?pos_outlet_name=..., ?search=..., and ?limit=0)
        - Food Order Payments:
          - POST /api/v1/food_order_payment (create food order payment & POS order with auto-calculated GST/totals)
          - PUT  /api/v1/food_order_payment/<order_id> (update food order payment & settle POS order when paid)
          - GET  /api/v1/food_order_payment/<order_id> (retrieve by order_id)
          - GET  /api/v1/food_order_payment (list food order payment records)
        - Security & Settings:
          - Optional API-Key authentication (header: X-API-Key)
          - Public guest mode supported
    """,
    'author': 'Techvizor',
    'depends': ['base', 'point_of_sale', 'pos_restaurant', 'custom_pos', 'pos_custom_kitchen'],
    'data': [
        'security/ir.model.access.csv',
        'data/ir_cron_data.xml',
        'views/pos_order_views.xml',
        'views/food_order_payment_views.xml',
        'views/res_config_settings_views.xml',
    ],
    'installable': True,
    'application': True,
    'auto_install': False,
    'license': 'LGPL-3',
}
