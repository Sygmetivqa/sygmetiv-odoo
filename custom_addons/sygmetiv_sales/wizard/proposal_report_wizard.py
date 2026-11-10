# -*- coding: utf-8 -*-

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command


class ProposalReportWizard(models.TransientModel):
    _name = 'sygmetiv.proposal.report.wizard'
    _description = 'Proposal Report'

    sale_order_id = fields.Many2one('sale.order', required=True)
    module_ids = fields.Many2many(
        'sygmetiv.proposal.module',
        string="Modules Required",
    )

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        if (
            self.env.context.get('active_model') == 'sale.order'
            and len(self.env.context.get('active_ids') or []) > 1
        ):
            raise UserError(self.env._(
                "Open one quotation to print its proposal."
            ))
        order = self.env['sale.order']
        if self.env.context.get('active_model') == 'sale.order':
            order = order.browse(self.env.context.get('active_id')).exists()
        elif res.get('sale_order_id'):
            order = order.browse(res['sale_order_id']).exists()
        if not order:
            return res
        order._assign_proposal_quote_number()
        res['sale_order_id'] = order.id
        if 'module_ids' in fields_list:
            selected = order.proposal_module_ids
            if not selected:
                selected = self.env['sygmetiv.proposal.module'].search([])
            res['module_ids'] = [Command.set(selected.ids)]
        return res

    def action_print(self):
        self.ensure_one()
        order = self.sale_order_id
        order._assign_proposal_quote_number()
        if not order.quote_number:
            raise UserError(self.env._(
                "The proposal quote sequence is missing. "
                "Check the Sales Proposal Quote sequence."
            ))
        order.proposal_module_ids = self.module_ids
        report = self.env.ref('sygmetiv_sales.action_report_proposal')
        return report.with_context(discard_logo_check=True).report_action(order)
