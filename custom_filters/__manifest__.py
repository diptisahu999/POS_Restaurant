# -*- coding: utf-8 -*-
{
    'name': 'Custom Global Filters',
    'version': '19.0.1.0.0',
    'category': 'Technical',
    'summary': 'Make default saved filters global across all users and sessions',
    'description': 'Automatically shares any saved default filter with all users across every session and clears conflicting older defaults for the same view/action.',
    'author': 'Techvizor',
    'depends': ['base', 'web'],
    'data': [
        'data/global_filters_data.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'custom_filters/static/src/web/search_model_global_filters.js',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
    'license': 'LGPL-3',
}
