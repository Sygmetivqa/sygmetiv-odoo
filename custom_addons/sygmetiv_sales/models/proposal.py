# -*- coding: utf-8 -*-

from odoo import api, fields, models


class ProposalConfig(models.Model):
    _name = 'sygmetiv.proposal.config'
    _description = 'Proposal Report Settings'

    report_title = fields.Char(
        string="Report Title",
        default="Odoo Implementation Proposal",
        required=True,
    )
    contents_title = fields.Char(
        string="Contents Title",
        default="Contents",
        required=True,
    )
    closing_body = fields.Text(
        string="Closing",
        default=(
            "Thanks again for giving us an opportunity to offer our services "
            "to your business.\n\n"
            "We wish you good luck with the proposal and sincerely aspire for "
            "a long-standing and mutually beneficial association.\n\n"
            "Sincerely,\n"
            "Sygmetiv Business Solutions WLL"
        ),
    )

    @api.model
    def get_config(self):
        config = self.search([], limit=1, order='id')
        if not config:
            config = self.create({})
        return config

    @api.model
    def action_open_config(self):
        config = self.get_config()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Proposal Settings',
            'res_model': self._name,
            'res_id': config.id,
            'view_mode': 'form',
            'target': 'current',
        }


class ProposalModule(models.Model):
    _name = 'sygmetiv.proposal.module'
    _description = 'Proposal Module'
    _order = 'sequence, id'

    name = fields.Char(required=True)
    short_name = fields.Char(
        string="Name in Scope",
        help="Used in the project scope sentence. Sales Management is printed as Sales.",
    )
    code = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    summary = fields.Text(string="Introduction")
    feature_label = fields.Char(
        string="Features Heading",
        default="Standard Features Included:",
    )
    benefit_label = fields.Char(
        string="Benefits Heading",
        default="Benefits:",
    )
    line_ids = fields.One2many(
        'sygmetiv.proposal.module.line',
        'module_id',
        string="Lines",
    )
    feature_ids = fields.One2many(
        'sygmetiv.proposal.module.line',
        'module_id',
        string="Features",
        domain=[('line_type', '=', 'feature')],
    )
    benefit_ids = fields.One2many(
        'sygmetiv.proposal.module.line',
        'module_id',
        string="Benefits",
        domain=[('line_type', '=', 'benefit')],
    )

    _code_unique = models.Constraint(
        'unique(code)',
        'Each proposal module needs a unique code.',
    )


class ProposalModuleLine(models.Model):
    _name = 'sygmetiv.proposal.module.line'
    _description = 'Proposal Module Line'
    _order = 'sequence, id'

    module_id = fields.Many2one(
        'sygmetiv.proposal.module',
        required=True,
        ondelete='cascade',
    )
    sequence = fields.Integer(default=10)
    line_type = fields.Selection(
        [('feature', 'Feature'), ('benefit', 'Benefit')],
        required=True,
        default='feature',
    )
    name = fields.Char(required=True)


class ProposalSection(models.Model):
    _name = 'sygmetiv.proposal.section'
    _description = 'Proposal Section'
    _order = 'sequence, id'

    name = fields.Char(required=True)
    code = fields.Char(required=True)
    number = fields.Char(
        string="Section Number",
        help="Printed in the heading and contents, for example 1 or 4. Leave empty for a subheading.",
    )
    sequence = fields.Integer(default=10)
    toc_level = fields.Integer(string="Contents Level", default=1)
    kind = fields.Selection(
        [
            ('html', 'Text'),
            ('bullets', 'Bullet List'),
            ('phases', 'Phases'),
            ('modules', 'Selected Modules'),
            ('pricing', 'Pricing'),
            ('terms', 'Terms and Conditions'),
            ('approval', 'Client Approval'),
        ],
        required=True,
        default='html',
    )
    body = fields.Text(
        help="Use {{client}} for the customer on the sales order and {{modules}} for the selected modules.",
    )
    footnote = fields.Text(
        string="Note After Modules",
        help="Printed in italics after the selected modules.",
    )
    active = fields.Boolean(default=True)
    line_ids = fields.One2many(
        'sygmetiv.proposal.section.line',
        'section_id',
        string="Lines",
    )

    _code_unique = models.Constraint(
        'unique(code)',
        'Each proposal section needs a unique code.',
    )


class ProposalSectionLine(models.Model):
    _name = 'sygmetiv.proposal.section.line'
    _description = 'Proposal Section Line'
    _order = 'sequence, id'

    section_id = fields.Many2one(
        'sygmetiv.proposal.section',
        required=True,
        ondelete='cascade',
    )
    sequence = fields.Integer(default=10)
    name = fields.Text(required=True)


class ProposalPrice(models.Model):
    _name = 'sygmetiv.proposal.price'
    _description = 'Proposal Price Table'
    _order = 'sequence, id'

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    show_unit_price = fields.Boolean(string="Show Unit Price")
    unit_header = fields.Char(string="Unit Price Heading", default="Unit Price")
    total_header = fields.Char(
        string="Total Heading",
        default="Total Price",
        required=True,
    )
    grand_total_label = fields.Char(string="Grand Total Text", required=True)
    grand_total_value = fields.Char(string="Grand Total Amount", required=True)
    line_ids = fields.One2many(
        'sygmetiv.proposal.price.line',
        'price_id',
        string="Lines",
    )


class ProposalPriceLine(models.Model):
    _name = 'sygmetiv.proposal.price.line'
    _description = 'Proposal Price Line'
    _order = 'sequence, id'

    price_id = fields.Many2one(
        'sygmetiv.proposal.price',
        required=True,
        ondelete='cascade',
    )
    sequence = fields.Integer(default=10)
    part_no = fields.Text(string="Part No")
    description = fields.Text(required=True)
    qty = fields.Char(string="Qty")
    unit_price = fields.Char(string="Unit Price")
    total_price = fields.Char(string="Total Price")


class ProposalTerm(models.Model):
    _name = 'sygmetiv.proposal.term'
    _description = 'Proposal Term'
    _order = 'sequence, id'

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    line_ids = fields.One2many(
        'sygmetiv.proposal.term.line',
        'term_id',
        string="Points",
    )


class ProposalTermLine(models.Model):
    _name = 'sygmetiv.proposal.term.line'
    _description = 'Proposal Term Point'
    _order = 'sequence, id'

    term_id = fields.Many2one(
        'sygmetiv.proposal.term',
        required=True,
        ondelete='cascade',
    )
    sequence = fields.Integer(default=10)
    name = fields.Text(required=True)
    url = fields.Char(string="Link")
