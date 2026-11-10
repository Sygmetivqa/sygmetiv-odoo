# -*- coding: utf-8 -*-

from odoo.tests import tagged
from odoo.addons.sale.tests.common import SaleCommon


@tagged('post_install', '-at_install')
class TestProposalReport(SaleCommon):

    def test_quote_number_follows_sequence_format(self):
        order = self.sale_order.copy()
        self.assertRegex(order.quote_number, r'^MA/\d{4}/\d{4}$')
        self.assertNotEqual(order.quote_number, self.sale_order.quote_number)
        self.assertEqual(order.revision_number, '0')
        self.assertEqual(order.proposal_quote, f'{order.quote_number}/Rev0')

    def test_revision_is_appended_on_the_proposal_quote(self):
        format_quote = self.env['sale.order']._format_proposal_quote
        self.assertEqual(format_quote('MA/3581/2026', '0'), 'MA/3581/2026/Rev0')
        self.assertEqual(format_quote('MA/3581/2026', 'Rev2'), 'MA/3581/2026/Rev2')
        self.sale_order.revision_number = '1'
        self.assertEqual(
            self.sale_order.proposal_quote,
            f'{self.sale_order.quote_number}/Rev1',
        )

    def test_scope_lists_only_selected_modules(self):
        sales = self.env.ref('sygmetiv_sales.proposal_module_sales')
        purchase = self.env.ref('sygmetiv_sales.proposal_module_purchase')
        inventory = self.env.ref('sygmetiv_sales.proposal_module_inventory')
        accounting = self.env.ref('sygmetiv_sales.proposal_module_accounting')
        order = self.sale_order
        order.proposal_module_ids = sales | purchase | inventory | accounting
        self.assertEqual(
            order._proposal_module_phrase(),
            'Sales, Purchase, Inventory, and Accounting',
        )
        order.proposal_module_ids = sales | accounting
        self.assertEqual(order._proposal_module_phrase(), 'Sales and Accounting')
        html = order._proposal_paragraphs('Prepared for {{client}}. Scope: {{modules}}.')
        self.assertIn(order.partner_id.name, str(html))
        self.assertIn('<strong>Sales and Accounting</strong>', str(html))
        self.assertNotIn('{{client}}', str(html))
        labels = [entry['label'] for entry in order._proposal_toc()]
        self.assertIn('3.1 Sales Management', labels)
        self.assertIn('3.2 Accounting Management', labels)
        self.assertFalse(any('Purchase' in label for label in labels))
        order.proposal_module_ids = False
        labels = [entry['label'] for entry in order._proposal_toc()]
        self.assertFalse(any(label.startswith('3.') for label in labels))
        self.assertTrue(any(label.startswith('4. ') for label in labels))

    def test_wizard_prints_selected_modules_only(self):
        sales = self.env.ref('sygmetiv_sales.proposal_module_sales')
        wizard = self.env['sygmetiv.proposal.report.wizard'].with_context(
            active_model='sale.order',
            active_id=self.sale_order.id,
            active_ids=[self.sale_order.id],
        ).create({})
        self.assertEqual(
            wizard.module_ids,
            self.env['sygmetiv.proposal.module'].search([]),
        )
        wizard.module_ids = sales
        action = wizard.action_print()
        self.assertEqual(self.sale_order.proposal_module_ids, sales)
        self.assertEqual(action['report_name'], 'sygmetiv_sales.report_proposal')
