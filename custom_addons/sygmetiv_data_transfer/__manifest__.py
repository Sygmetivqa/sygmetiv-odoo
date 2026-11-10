# -*- coding: utf-8 -*-
{
    'name': 'Sygmetiv Data Transfer',
    'version': '19.0.1.0.0',
    'category': 'Tools',
    'summary': 'Copy sales, inventory and journal entries from another Odoo database over XML-RPC',
    'description': """
Transfer data from an old Odoo database into this one.

The connection (URL, database name, username and password or API key) is stored
on a transfer source. A run reads the remote records with XML-RPC and creates
the matching sales orders, stock on-hand, stock transfers and journal entries
in the selected company. Running it again skips documents that were already
copied.
    """,
    'license': 'LGPL-3',
    'author': 'Sygmetiv Business Solutions',
    'website': 'https://sygmetiv.qa',
    'depends': [
        'mail',
        'sale_management',
        'stock',
        'account',
    ],
    'data': [
        'security/ir.model.access.csv',
        'data/ir_cron.xml',
        'views/transfer_source_views.xml',
        'views/menus.xml',
    ],
    'installable': True,
    'application': True,
}
