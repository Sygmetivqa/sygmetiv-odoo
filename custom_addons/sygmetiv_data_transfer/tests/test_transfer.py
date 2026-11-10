# -*- coding: utf-8 -*-

from odoo.tests import tagged
from odoo.addons.sale.tests.common import SaleCommon

from odoo.addons.sygmetiv_data_transfer.models.transfer_rpc import clean_base_url, id_list, m2o_id


class FakeRpc:
    """Stand-in for the XML-RPC client. Records are the payloads Odoo would return."""

    def __init__(self, rows):
        self.rows = rows
        self.uid = 5
        self.authenticated = False

    def authenticate(self):
        self.authenticated = True
        return self.uid

    def server_version(self):
        return '16.0'

    def search(self, model, domain, offset=0, limit=None):
        matched = [row for row in self.rows.get(model, []) if self._match(row, domain)]
        matched.sort(key=lambda row: row['id'])
        chunk = matched[offset:]
        if limit:
            chunk = chunk[:limit]
        return [row['id'] for row in chunk]

    def read(self, model, ids):
        by_id = {row['id']: row for row in self.rows.get(model, [])}
        return [by_id[item] for item in ids if item in by_id]

    def _match(self, row, domain):
        ops = {
            '=': lambda left, right: left == right,
            '!=': lambda left, right: left != right,
            '>=': lambda left, right: left >= right,
            '<=': lambda left, right: left <= right,
            'in': lambda left, right: left in (right or []),
        }
        for token in domain or []:
            if not isinstance(token, (list, tuple)) or len(token) != 3:
                continue
            field_name, operator, value = token
            if not ops[operator](row.get(field_name), value):
                return False
        return True


@tagged('post_install', '-at_install')
class TestDataTransfer(SaleCommon):

    def _source(self, **extra):
        vals = {
            'name': 'Old database',
            'url': 'https://old.example.com',
            'db_name': 'old_prod',
            'username': 'admin',
            'password': 'secret',
            'company_id': self.env.company.id,
            'transfer_sales': False,
            'transfer_pickings': False,
            'transfer_quants': False,
            'transfer_account_moves': False,
            'confirm_sale_orders': False,
            'validate_pickings': False,
            'post_account_moves': True,
        }
        vals.update(extra)
        return self.env['sygmetiv.transfer.source'].create(vals)

    def test_clean_base_url_and_ids(self):
        self.assertEqual(clean_base_url('https://old.example.com/web/'), 'https://old.example.com')
        self.assertEqual(clean_base_url('http://127.0.0.1:8069/xmlrpc/2/object'), 'http://127.0.0.1:8069')
        self.assertEqual(m2o_id([12, 'Customer']), 12)
        self.assertEqual(m2o_id(False), False)
        self.assertEqual(id_list([[4, 'A'], False, [8, 'B']]), [4, 8])
        self.assertEqual(id_list([4, 8, 0]), [4, 8])

    def test_connection_uses_configured_credentials(self):
        source = self._source()
        fake = FakeRpc({})
        source.with_context(syg_transfer_rpc_factory=lambda current: fake).action_test_connection()
        self.assertTrue(fake.authenticated)

    def test_transfers_sales_stock_and_moves(self):
        company = self.env.company
        warehouse = self.env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
        self.assertTrue(warehouse, 'The test company needs a warehouse.')
        stock_location = warehouse.lot_stock_id
        supplier_location = self.env.ref('stock.stock_location_suppliers')
        picking_type = warehouse.in_type_id
        receivable = self.env['account.account'].search([
            ('account_type', '=', 'asset_receivable'),
            ('company_ids', 'in', company.id),
        ], limit=1)
        revenue = self.env['account.account'].search([
            ('account_type', '=', 'income'),
            ('company_ids', 'in', company.id),
        ], limit=1)
        journal = self.env['account.journal'].search([
            ('type', '=', 'general'),
            ('company_id', '=', company.id),
        ], limit=1)
        if not journal:
            journal = self.env['account.journal'].create({
                'name': 'Misc Transfer',
                'code': 'MTR',
                'type': 'general',
                'company_id': company.id,
            })
        self.assertTrue(receivable and revenue and journal)

        rows = {
            'res.partner': [{
                'id': 10,
                'name': 'Imported Customer',
                'email': 'imported.customer@example.com',
                'vat': 'QA-TRANSFER-10',
                'phone': '555',
                'is_company': True,
                'customer_rank': 1,
                'supplier_rank': 0,
                'street': '1 Main',
                'city': 'Doha',
                'ref': 'CUST10',
                'parent_id': False,
                'country_id': False,
            }],
            'product.product': [{
                'id': 3,
                'name': 'Imported Widget',
                'default_code': 'WID-TRANSFER',
                'barcode': False,
                'list_price': 25.0,
                'standard_price': 10.0,
                'type': 'product',
                'detailed_type': 'product',
                'sale_ok': True,
                'purchase_ok': True,
                'categ_id': False,
                'tracking': 'none',
            }],
            'sale.order': [{
                'id': 100,
                'name': 'SO-OLD-100',
                'state': 'sale',
                'partner_id': [10, 'Imported Customer'],
                'partner_invoice_id': [10, 'Imported Customer'],
                'partner_shipping_id': [10, 'Imported Customer'],
                'date_order': '2024-05-01 08:00:00',
                'client_order_ref': 'PO-9',
                'origin': False,
                'note': 'From old db',
                'currency_id': False,
                'order_line': [1000],
            }],
            'sale.order.line': [{
                'id': 1000,
                'order_id': [100, 'SO-OLD-100'],
                'product_id': [3, 'Imported Widget'],
                'name': 'Imported Widget',
                'product_uom_qty': 2,
                'price_unit': 25.0,
                'discount': 0,
                'display_type': False,
                'tax_id': [],
                'product_uom': False,
            }],
            'stock.picking.type': [{
                'id': 4,
                'name': picking_type.name,
                'code': 'incoming',
            }],
            'stock.picking': [{
                'id': 8,
                'name': 'WH/IN/OLD-8',
                'state': 'done',
                'partner_id': [10, 'Imported Customer'],
                'picking_type_id': [4, picking_type.display_name],
                'location_id': [1, supplier_location.complete_name],
                'location_dest_id': [2, stock_location.complete_name],
                'origin': 'SO-OLD-100',
                'scheduled_date': '2024-05-02 08:00:00',
                'move_ids': [80],
                'note': False,
            }],
            'stock.move': [{
                'id': 80,
                'name': 'Imported Widget',
                'picking_id': [8, 'WH/IN/OLD-8'],
                'product_id': [3, 'Imported Widget'],
                'product_uom_qty': 4,
                'product_uom': False,
                'location_id': [1, supplier_location.complete_name],
                'location_dest_id': [2, stock_location.complete_name],
                'state': 'done',
            }],
            'stock.quant': [{
                'id': 9,
                'quantity': 7,
                'location_id': [2, stock_location.complete_name],
                'product_id': [3, 'Imported Widget'],
                'lot_id': False,
                'package_id': False,
                'owner_id': False,
            }],
            'account.journal': [{
                'id': 7,
                'name': journal.name,
                'code': journal.code,
                'type': 'general',
            }],
            'account.account': [
                {
                    'id': 21,
                    'name': receivable.name,
                    'code': receivable.code,
                    'account_type': 'asset_receivable',
                    'reconcile': True,
                },
                {
                    'id': 22,
                    'name': revenue.name,
                    'code': revenue.code,
                    'account_type': 'income',
                    'reconcile': False,
                },
            ],
            'account.move': [{
                'id': 50,
                'name': 'MISC/OLD/0099',
                'state': 'posted',
                'move_type': 'entry',
                'date': '2024-05-01',
                'invoice_date': False,
                'journal_id': [7, journal.code],
                'partner_id': [10, 'Imported Customer'],
                'ref': 'Opening',
                'currency_id': False,
                'narration': False,
                'line_ids': [501, 502],
            }],
            'account.move.line': [
                {
                    'id': 501,
                    'move_id': [50, 'MISC/OLD/0099'],
                    'account_id': [21, receivable.code],
                    'name': 'Debit',
                    'debit': 50.0,
                    'credit': 0.0,
                    'partner_id': [10, 'Imported Customer'],
                    'display_type': False,
                    'quantity': 0,
                    'price_unit': 0,
                    'amount_currency': 0,
                    'currency_id': False,
                    'tax_ids': [],
                },
                {
                    'id': 502,
                    'move_id': [50, 'MISC/OLD/0099'],
                    'account_id': [22, revenue.code],
                    'name': 'Credit',
                    'debit': 0.0,
                    'credit': 50.0,
                    'partner_id': [10, 'Imported Customer'],
                    'display_type': False,
                    'quantity': 0,
                    'price_unit': 0,
                    'amount_currency': 0,
                    'currency_id': False,
                    'tax_ids': [],
                },
            ],
        }
        fake = FakeRpc(rows)
        source = self._source(
            transfer_sales=True,
            transfer_pickings=True,
            transfer_quants=True,
            transfer_account_moves=True,
        )
        counts = source.with_context(syg_transfer_rpc_factory=lambda current: fake)._run_transfer()
        self.assertEqual(source.state, 'done')
        self.assertEqual(counts['sale.order']['created'], 1)
        self.assertEqual(counts['stock.picking']['created'], 1)
        self.assertEqual(counts['stock.quant']['created'], 1)
        self.assertEqual(counts['account.move']['created'], 1)
        self.assertFalse(counts['sale.order']['failed'])
        self.assertFalse(counts['account.move']['failed'])

        order = self.env['sale.order'].search([('name', '=', 'SO-OLD-100')])
        self.assertEqual(len(order), 1)
        self.assertEqual(order.partner_id.vat, 'QA-TRANSFER-10')
        self.assertEqual(order.order_line.product_uom_qty, 2)
        self.assertEqual(order.order_line.price_unit, 25)

        picking = self.env['stock.picking'].search([('name', '=', 'WH/IN/OLD-8')])
        self.assertEqual(len(picking), 1)
        self.assertNotEqual(picking.state, 'done')
        self.assertEqual(picking.move_ids.product_uom_qty, 4)

        product = self.env['product.product'].search([('default_code', '=', 'WID-TRANSFER')], limit=1)
        quant_qty = sum(self.env['stock.quant'].sudo().search([
            ('product_id', '=', product.id),
            ('location_id', '=', stock_location.id),
        ]).mapped('quantity'))
        self.assertEqual(quant_qty, 7)

        move = self.env['account.move'].search([('name', '=', 'MISC/OLD/0099')])
        self.assertEqual(len(move), 1)
        self.assertEqual(move.state, 'posted')
        self.assertEqual(sum(move.line_ids.mapped('debit')), 50)
        self.assertEqual(sum(move.line_ids.mapped('credit')), 50)

        again = source.with_context(syg_transfer_rpc_factory=lambda current: fake)._run_transfer()
        self.assertEqual(again['sale.order']['created'], 0)
        self.assertEqual(again['sale.order']['skipped'], 1)
        self.assertEqual(again['account.move']['skipped'], 1)
        self.assertEqual(self.env['sale.order'].search_count([('name', '=', 'SO-OLD-100')]), 1)
        self.assertEqual(sum(self.env['stock.quant'].sudo().search([
            ('product_id', '=', product.id),
            ('location_id', '=', stock_location.id),
        ]).mapped('quantity')), 7)
