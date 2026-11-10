# -*- coding: utf-8 -*-

import base64

from markupsafe import Markup, escape

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import file_open

_PROPOSAL_ASSET_URI = {}
_PROPOSAL_FONT_CSS = {}


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    state = fields.Selection(
        selection_add=[('waiting_approval', "Waiting Approval")],
        ondelete={'waiting_approval': 'set default'},
    )
    is_sale_approver = fields.Boolean(
        compute='_compute_is_sale_approver',
    )
    approval_requested_by = fields.Many2one(
        'res.users',
        string="Approval Requested By",
        copy=False,
        readonly=True,
        tracking=True,
    )
    approval_requested_date = fields.Datetime(
        string="Approval Requested On",
        copy=False,
        readonly=True,
        tracking=True,
    )
    approved_by = fields.Many2one(
        'res.users',
        string="Approved By",
        copy=False,
        readonly=True,
        tracking=True,
    )
    approved_date = fields.Datetime(
        string="Approved On",
        copy=False,
        readonly=True,
        tracking=True,
    )
    quote_number = fields.Char(
        string="Quote No",
        copy=False,
        tracking=True,
        index=True,
        help="Generated as MA/3581/2026. Change it only to correct the number.",
    )
    revision_number = fields.Char(
        string="Revision No",
        default="0",
        copy=False,
        tracking=True,
        help="Printed after Rev. Quote MA/3581/2026 and revision 0 become MA/3581/2026/Rev0.",
    )
    proposal_quote = fields.Char(
        string="Proposal Quote",
        compute='_compute_proposal_quote',
    )
    proposal_module_ids = fields.Many2many(
        'sygmetiv.proposal.module',
        'sale_order_proposal_module_rel',
        'order_id',
        'module_id',
        string="Proposal Modules",
        help="Modules included the last time the proposal was printed.",
    )

    _proposal_quote_unique = models.Constraint(
        'unique(quote_number)',
        'This proposal quote number is already used.',
    )

    @api.depends('quote_number', 'revision_number')
    def _compute_proposal_quote(self):
        for order in self:
            order.proposal_quote = order._format_proposal_quote(
                order.quote_number,
                order.revision_number,
            )

    @api.model
    def _format_proposal_quote(self, quote_number, revision_number):
        if not quote_number:
            return False
        revision = (revision_number or '0').strip()
        if revision.lower().startswith('rev'):
            revision = revision[3:].lstrip(' .-') or '0'
        return f"{quote_number}/Rev{revision}"

    def _assign_proposal_quote_number(self):
        sequence = self.env['ir.sequence'].sudo()
        for order in self.filtered(lambda item: not item.quote_number):
            number = sequence.next_by_code('sygmetiv.sale.proposal.quote')
            if number:
                order.quote_number = number

    @api.model_create_multi
    def create(self, vals_list):
        sequence = self.env['ir.sequence'].sudo()
        for vals in vals_list:
            if not vals.get('quote_number'):
                vals['quote_number'] = sequence.next_by_code(
                    'sygmetiv.sale.proposal.quote'
                )
        return super().create(vals_list)

    def action_open_proposal_wizard(self):
        self.ensure_one()
        self._assign_proposal_quote_number()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Print Standard Implementation'),
            'res_model': 'sygmetiv.proposal.report.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'active_model': 'sale.order',
                'active_id': self.id,
                'active_ids': self.ids,
                'default_sale_order_id': self.id,
            },
        }

    def _proposal_font_css(self):
        cached = _PROPOSAL_FONT_CSS.get('css')
        if cached:
            return Markup(cached)
        faces = []
        specs = (
            ('Carlito', 400, 'normal', 'Carlito-Regular.ttf'),
            ('Carlito', 700, 'normal', 'Carlito-Bold.ttf'),
            ('Carlito', 400, 'italic', 'Carlito-Italic.ttf'),
            ('Carlito', 700, 'italic', 'Carlito-BoldItalic.ttf'),
            ('ProposalSerif', 400, 'normal', 'LiberationSerif-Regular.ttf'),
            ('ProposalSerif', 700, 'normal', 'LiberationSerif-Bold.ttf'),
        )
        for family, weight, style, filename in specs:
            try:
                with file_open(
                    f'sygmetiv_sales/static/src/fonts/{filename}',
                    'rb',
                    filter_ext=('.ttf',),
                ) as handle:
                    payload = base64.b64encode(handle.read()).decode()
            except (FileNotFoundError, ValueError):
                continue
            faces.append(
                "@font-face{"
                f"font-family:'{family}';"
                f"font-style:{style};"
                f"font-weight:{weight};"
                f"src:url(data:font/ttf;base64,{payload}) format('truetype');"
                "}"
            )
        css = ''.join(faces)
        _PROPOSAL_FONT_CSS['css'] = css
        return Markup(css)

    def _proposal_asset_uri(self, filename):
        uri = _PROPOSAL_ASSET_URI.get(filename)
        if uri:
            return uri
        mime = 'image/png' if filename.endswith('.png') else 'image/jpeg'
        with file_open(
            f'sygmetiv_sales/static/src/img/{filename}',
            'rb',
            filter_ext=('.jpg', '.jpeg', '.png'),
        ) as handle:
            payload = base64.b64encode(handle.read()).decode()
        uri = f'data:{mime};base64,{payload}'
        _PROPOSAL_ASSET_URI[filename] = uri
        return uri

    def _proposal_client_name(self):
        self.ensure_one()
        return self.partner_id.name or ''

    def _proposal_prepared_parts(self):
        self.ensure_one()
        partner = self.partner_id
        number = ''
        if 'mobile' in partner._fields and partner.mobile:
            number = partner.mobile
        elif partner.phone:
            number = partner.phone
        return {'name': partner.name or '', 'number': number or ''}

    def _proposal_prepared_for(self):
        parts = self._proposal_prepared_parts()
        if parts['number']:
            return f"{parts['name']} | Mobile: {parts['number']}"
        return parts['name']

    def _proposal_date_parts(self):
        self.ensure_one()
        if self.date_order:
            date = fields.Datetime.context_timestamp(self, self.date_order).date()
        else:
            date = fields.Date.context_today(self)
        day = date.day
        if 10 <= day % 100 <= 20:
            suffix = 'th'
        else:
            suffix = {1: 'st', 2: 'nd', 3: 'rd'}.get(day % 10, 'th')
        return {
            'day': str(day),
            'suffix': suffix,
            'rest': date.strftime('%B %Y'),
        }

    def _proposal_date_label(self):
        parts = self._proposal_date_parts()
        return f"{parts['day']}{parts['suffix']} {parts['rest']}"

    def _proposal_heading(self, section):
        name = section.name or ''
        if not section.number:
            return name
        if name.isupper():
            return f"{section.number}.{name}"
        return f"{section.number}. {name}"

    def _proposal_selected_modules(self):
        self.ensure_one()
        return self.proposal_module_ids.filtered('active').sorted(
            key=lambda module: (module.sequence, module.id)
        )

    def _proposal_module_phrase(self):
        self.ensure_one()
        names = [
            module.short_name or module.name
            for module in self._proposal_selected_modules()
        ]
        if not names:
            return ''
        if len(names) == 1:
            return names[0]
        if len(names) == 2:
            return f"{names[0]} and {names[1]}"
        return ', '.join(names[:-1]) + ', and ' + names[-1]

    def _proposal_sections(self):
        return self.env['sygmetiv.proposal.section'].search([('active', '=', True)])

    def _proposal_prices(self):
        return self.env['sygmetiv.proposal.price'].search([('active', '=', True)])

    def _proposal_terms(self):
        return self.env['sygmetiv.proposal.term'].search([('active', '=', True)])

    def _proposal_toc(self):
        self.ensure_one()
        entries = []
        modules = self._proposal_selected_modules()
        for section in self._proposal_sections():
            if section.kind == 'modules' and not modules:
                continue
            entries.append({
                'level': section.toc_level or 1,
                'label': self._proposal_heading(section),
                'anchor': section.code,
            })
            if section.kind == 'modules':
                for index, module in enumerate(modules, start=1):
                    entries.append({
                        'level': 2,
                        'label': f"{section.number}.{index} {module.name}",
                        'anchor': f"module-{module.code}",
                    })
        return entries

    def _proposal_module_blocks(self):
        self.ensure_one()
        section = self.env['sygmetiv.proposal.section'].search(
            [('code', '=', 'modules'), ('active', '=', True)],
            limit=1,
        )
        number = section.number or '3'
        blocks = []
        for index, module in enumerate(self._proposal_selected_modules(), start=1):
            blocks.append({
                'number': f"{number}.{index}",
                'anchor': f"module-{module.code}",
                'module': module,
            })
        return blocks

    def _proposal_paragraphs(self, text, css_class='body-copy'):
        self.ensure_one()
        client = escape(self._proposal_client_name())
        modules = escape(self._proposal_module_phrase())
        enterprise = 'Odoo ERP Enterprise Edition'
        parts = []
        for raw in (text or '').split('\n\n'):
            paragraph = raw.strip()
            if not paragraph:
                continue
            safe = escape(paragraph).replace('\n', Markup('<br/>'))
            safe = safe.replace('{{client}}', client)
            if modules:
                safe = safe.replace(
                    '{{modules}}',
                    Markup('<strong>%s</strong>') % modules,
                )
            else:
                safe = safe.replace('{{modules}}', 'the agreed')
            safe = safe.replace(
                enterprise,
                Markup('<strong>%s</strong>') % escape(enterprise),
            )
            parts.append(Markup('<p class="%s">%s</p>') % (css_class, safe))
        return Markup('').join(parts)

    @api.depends_context('uid')
    def _compute_is_sale_approver(self):
        is_approver = self.env.user.has_group(
            'sygmetiv_sales.group_sale_approver'
        )
        for order in self:
            order.is_sale_approver = is_approver

    def _user_is_sale_approver(self):
        return self.env.su or self.env.user.has_group(
            'sygmetiv_sales.group_sale_approver'
        )

    def _get_sale_approver_users(self):
        self.ensure_one()
        group = self.env.ref(
            'sygmetiv_sales.group_sale_approver',
            raise_if_not_found=False,
        )
        if not group:
            return self.env['res.users']
        company = self.company_id
        return group.sudo().all_user_ids.filtered(
            lambda user: user.active
            and not user.share
            and company in user.company_ids
        )

    def _sale_order_backend_url(self):
        self.ensure_one()
        return f'{self.get_base_url()}/odoo/sale.order/{self.id}'

    def _sale_approval_action(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'sale.order',
            'res_id': self.id,
            'views': [(False, 'form')],
            'target': 'current',
        }

    def _notify_users_email_and_web(self, users, title, message, template_xmlid):
        self.ensure_one()
        users = users.filtered(lambda user: user.active and not user.share)
        if not users:
            return
        url = self._sale_order_backend_url()
        action = self._sale_approval_action()
        users.sudo().notify_info(
            message=f'{message}\n{url}',
            title=title,
            sticky=True,
            action=action,
        )
        template = self.env.ref(template_xmlid, raise_if_not_found=False)
        if not template:
            return
        for user in users:
            if not user.email:
                continue
            template.send_mail(
                self.id,
                force_send=True,
                email_values={
                    'email_to': user.email_formatted,
                    'recipient_ids': [],
                },
            )

    def _action_request_sale_approval(self):
        for order in self:
            error_msg = order._confirmation_error_message()
            if error_msg:
                raise UserError(error_msg)
            approvers = order._get_sale_approver_users()
            if not approvers:
                raise UserError(
                    self.env._(
                        "No Sales Approver is assigned. "
                        "Add at least one user to the Sales Approver group."
                    )
                )
            order.write({
                'state': 'waiting_approval',
                'approval_requested_by': self.env.user.id,
                'approval_requested_date': fields.Datetime.now(),
                'approved_by': False,
                'approved_date': False,
            })
            order.message_post(
                body=self.env._(
                    "Quotation submitted for approval by %s.",
                    self.env.user.display_name,
                )
            )
            title = self.env._("Sales quotation to approve")
            message = self.env._(
                "%(order)s for %(customer)s is waiting for your approval.",
                order=order.name,
                customer=order.partner_id.display_name,
            )
            order._notify_users_email_and_web(
                approvers,
                title,
                message,
                'sygmetiv_sales.mail_template_sale_approval_request',
            )
        return True

    def action_request_approval(self):
        return self._action_request_sale_approval()

    def action_confirm(self):
        if self.env.context.get('sale_skip_approval'):
            return super().action_confirm()

        to_request = self.env['sale.order']
        to_confirm = self.env['sale.order']
        is_approver = self._user_is_sale_approver()
        for order in self:
            if order.state == 'waiting_approval':
                if not is_approver:
                    raise UserError(
                        self.env._(
                            "Only a Sales Approver can confirm a quotation "
                            "that is waiting for approval."
                        )
                    )
                to_confirm |= order
            elif is_approver:
                to_confirm |= order
            else:
                to_request |= order

        if to_request:
            to_request._action_request_sale_approval()
        if to_confirm:
            super(SaleOrder, to_confirm).action_confirm()
        return True

    def action_approve(self):
        if not self._user_is_sale_approver():
            raise UserError(
                self.env._("Only a Sales Approver can approve quotations.")
            )
        if any(order.state != 'waiting_approval' for order in self):
            raise UserError(
                self.env._("Only quotations waiting for approval can be approved.")
            )
        self.write({
            'approved_by': self.env.user.id,
            'approved_date': fields.Datetime.now(),
        })
        for order in self:
            order.message_post(
                body=self.env._("Quotation approved by %s.", self.env.user.display_name)
            )
            salesperson = order.user_id
            if salesperson:
                title = self.env._("Sales quotation approved")
                message = self.env._(
                    "%(order)s has been approved and confirmed.",
                    order=order.name,
                )
                order._notify_users_email_and_web(
                    salesperson,
                    title,
                    message,
                    'sygmetiv_sales.mail_template_sale_approval_done',
                )
        return self.with_context(sale_skip_approval=True).action_confirm()

    def action_reject_approval(self):
        if not self._user_is_sale_approver():
            raise UserError(
                self.env._("Only a Sales Approver can reject quotations.")
            )
        if any(order.state != 'waiting_approval' for order in self):
            raise UserError(
                self.env._("Only quotations waiting for approval can be rejected.")
            )
        for order in self:
            salesperson = order.user_id
            order.message_post(
                body=self.env._("Quotation rejected by %s.", self.env.user.display_name)
            )
            if salesperson:
                title = self.env._("Sales quotation rejected")
                message = self.env._(
                    "%(order)s was rejected and set back to quotation.",
                    order=order.name,
                )
                order._notify_users_email_and_web(
                    salesperson,
                    title,
                    message,
                    'sygmetiv_sales.mail_template_sale_approval_rejected',
                )
        self.write({
            'state': 'draft',
            'approval_requested_by': False,
            'approval_requested_date': False,
            'approved_by': False,
            'approved_date': False,
        })
        return True

    def action_draft(self):
        waiting = self.filtered(lambda order: order.state == 'waiting_approval')
        if waiting:
            waiting.write({
                'state': 'draft',
                'approval_requested_by': False,
                'approval_requested_date': False,
                'approved_by': False,
                'approved_date': False,
            })
        return super(SaleOrder, self - waiting).action_draft()

    def _confirmation_error_message(self):
        self.ensure_one()
        if (
            self.state == 'waiting_approval'
            and self._user_is_sale_approver()
        ):
            if any(
                not line.display_type
                and not line.is_downpayment
                and not line.product_id
                for line in self.order_line
            ):
                return self.env._(
                    "Some order lines are missing a product, you need to "
                    "correct them before going further."
                )
            return False
        return super()._confirmation_error_message()
