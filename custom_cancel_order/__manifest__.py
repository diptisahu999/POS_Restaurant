# -*- coding: utf-8 -*-
{
    'name': 'Custom Cancel Order',
    'version': '1.0',
    'category': 'Point of Sale',
    'author': 'Techvizor',
    'summary': 'Cancel individual items or full POS orders from Cancel Order action',
    'description': """
        Enhances POS Cancel Order flow to let cashiers choose between:
        - Cancelling specific items (full or partial quantity), including items already sent to kitchen
        - Cancelling the full order
        Updates kitchen rounds, order totals, and order chatter with cancellation details.
    """,
    'depends': ['point_of_sale', 'pos_restaurant', 'pos_custom_kitchen'],
    'data': [],
    'assets': {
        'point_of_sale._assets_pos': [
            'custom_cancel_order/static/src/app/**/*',
        ],
    },
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}
