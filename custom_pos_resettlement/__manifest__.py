# -*- coding: utf-8 -*-
{
    'name': 'Custom POS Payment Resettlement',
    'version': '19.0.1.0.0',
    'category': 'Point of Sale',
    'author': 'Techvizor',
    'summary': 'Resettle payments on paid POS orders using the Payment Screen with audit history and user permission',
    'description': """
        Adds Payment Resettlement for paid POS orders in open sessions:
        - Adds an 'Allow Payment Resettlement' permission toggle in User Settings (Access Rights).
        - Adds a Resettlement button on the Receipt Screen and POS Orders (TicketScreen).
        - Opens the POS Payment Screen in Resettlement mode so authorized users can change or split payment methods (e.g. Cash -> UPI) and update the receipt.
        - Adds a backend Resettle Payment wizard and full Resettlement History audit log.
    """,
    'depends': ['point_of_sale', 'pos_restaurant', 'custom_bill'],
    'data': [
        'security/groups.xml',
        'security/ir.model.access.csv',
        'views/res_users_views.xml',
        'views/pos_resettlement_views.xml',
        'wizard/pos_payment_resettlement_wizard_views.xml',
        'views/pos_order_views.xml',
    ],
    'assets': {
        'point_of_sale._assets_pos': [
            'custom_pos_resettlement/static/src/**/*',
        ],
    },
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}
