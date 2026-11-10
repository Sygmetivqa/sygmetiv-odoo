# -*- coding: utf-8 -*-

import logging

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import config

from .transfer_rpc import OdooRpcClient

_logger = logging.getLogger(__name__)


class SygmetivTransferSource(models.Model):
    _name = 'sygmetiv.transfer.source'
    _description = 'Odoo Data Transfer Source'
    _inherit = ['mail.thread', 'sygmetiv.transfer.mixin']
    _order = 'name, id'

    name = fields.Char(required=True, default='Old Odoo')
    url = fields.Char(
        string="URL",
        required=True,
        help="Base address of the old Odoo, for example https://old.example.com or http://127.0.0.1:8069.",
    )
    db_name = fields.Char(string="Database", required=True)
    username = fields.Char(
        required=True,
        help="Login of a user who can read sales, inventory and accounting on the old database.",
    )
    password = fields.Char(
        required=True,
        help="Password or API key of that user.",
    )
    verify_ssl = fields.Boolean(
        string="Verify SSL",
        default=True,
        help="Turn this off only when the old server uses a certificate this server does not trust.",
    )
    company_id = fields.Many2one(
        'res.company',
        string="Company",
        required=True,
        default=lambda self: self.env.company,
        help="Company that receives the imported records.",
    )
    batch_size = fields.Integer(default=100, required=True)
    timeout = fields.Integer(string="Timeout (seconds)", default=300, required=True)
    limit_records = fields.Integer(
        string="Limit per model",
        default=0,
        help="Maximum documents to read for each model. Zero reads the whole selection.",
    )
    date_from = fields.Date(string="From")
    date_to = fields.Date(string="To")
    transfer_sales = fields.Boolean(string="Sales Orders", default=True)
    transfer_pickings = fields.Boolean(string="Stock Transfers", default=True)
    transfer_quants = fields.Boolean(string="On-hand Quantities", default=True)
    transfer_account_moves = fields.Boolean(string="Journal Entries", default=True)
    transfer_cancelled = fields.Boolean(
        string="Include Cancelled",
        help="Also copy documents whose state in the old database is cancelled. They are created here as drafts.",
    )
    confirm_sale_orders = fields.Boolean(
        string="Confirm Sales Orders",
        help="Confirm orders that are confirmed in the old database. Deliveries created by that confirmation "
             "are cancelled when stock transfers are not validated, so the imported on-hand quantity stays in place.",
    )
    validate_pickings = fields.Boolean(
        string="Validate Stock Transfers",
        help="Mark imported receipts and deliveries done. That changes on-hand stock. "
             "Leave this off when On-hand Quantities is also selected, or the same stock is applied twice.",
    )
    post_account_moves = fields.Boolean(
        string="Post Journal Entries",
        default=True,
        help="Post entries that are posted in the old database.",
    )
    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('queued', 'Queued'),
            ('running', 'Running'),
            ('done', 'Done'),
            ('failed', 'Failed'),
        ],
        default='draft',
        required=True,
        tracking=True,
        copy=False,
    )
    last_run = fields.Datetime(string="Last Run", copy=False, readonly=True)
    last_summary = fields.Text(string="Last Result", copy=False, readonly=True)
    log_ids = fields.One2many('sygmetiv.transfer.log', 'source_id')
    log_count = fields.Integer(compute='_compute_log_counts')
    error_count = fields.Integer(compute='_compute_log_counts')

    @api.depends('log_ids.level')
    def _compute_log_counts(self):
        Log = self.env['sygmetiv.transfer.log']
        for source in self:
            source.log_count = Log.search_count([('source_id', '=', source.id)])
            source.error_count = Log.search_count([
                ('source_id', '=', source.id),
                ('level', '=', 'error'),
            ])

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        for source in self:
            if source.date_from and source.date_to and source.date_from > source.date_to:
                raise ValidationError('The start date must be on or before the end date.')

    @api.constrains('batch_size', 'timeout', 'limit_records')
    def _check_limits(self):
        for source in self:
            if source.batch_size < 1:
                raise ValidationError('Batch size must be at least 1.')
            if source.timeout < 1:
                raise ValidationError('Timeout must be at least 1 second.')
            if source.limit_records < 0:
                raise ValidationError('Limit cannot be negative.')

    def copy(self, default=None):
        default = dict(default or {})
        default.setdefault('state', 'draft')
        default.setdefault('last_summary', False)
        default.setdefault('last_run', False)
        return super().copy(default)

    def _check_ready(self):
        self.ensure_one()
        missing = []
        if not self.url:
            missing.append('URL')
        if not self.db_name:
            missing.append('database')
        if not self.username:
            missing.append('username')
        if not self.password:
            missing.append('password')
        if missing:
            raise UserError('Set the %s before connecting.' % ', '.join(missing))
        if not any((self.transfer_sales, self.transfer_pickings, self.transfer_quants, self.transfer_account_moves)):
            raise UserError('Choose at least one of sales, stock transfers, on-hand quantities or journal entries.')

    def _rpc_client(self):
        self.ensure_one()
        factory = self.env.context.get('syg_transfer_rpc_factory')
        if factory:
            return factory(self)
        return OdooRpcClient(
            url=self.url,
            db=self.db_name,
            username=self.username,
            password=self.password,
            timeout=self.timeout,
            verify_ssl=self.verify_ssl,
            batch_size=self.batch_size,
        )

    def _commit_progress(self):
        if config['test_enable']:
            self.env.flush_all()
            return
        self.env.cr.commit()
        self.env.invalidate_all()

    def action_test_connection(self):
        self.ensure_one()
        self._check_ready()
        client = self._rpc_client()
        uid = client.authenticate()
        version = client.server_version()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': 'Connected',
                'message': f'Signed in to {self.db_name} as user {uid} (Odoo {version}).',
                'type': 'success',
                'sticky': False,
            },
        }

    def action_queue(self):
        self.ensure_one()
        self._check_ready()
        if self.state == 'running':
            raise UserError('A transfer is already running for this connection.')
        self.write({'state': 'queued', 'last_summary': 'Queued. The scheduled job will start the transfer.'})
        self._commit_progress()
        cron = self.env.ref('sygmetiv_data_transfer.ir_cron_syg_data_transfer', raise_if_not_found=False)
        if cron and hasattr(cron, '_trigger'):
            cron._trigger()
        elif cron:
            cron.sudo().write({'nextcall': fields.Datetime.now()})
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': 'Queued',
                'message': 'The transfer is queued. Refresh this page to see progress.',
                'type': 'success',
                'sticky': False,
            },
        }

    def action_run_now(self):
        """Run in this request. Large databases can hit the HTTP time limit; use Queue Transfer for those."""
        self.ensure_one()
        if self.state == 'running':
            raise UserError('A transfer is already running for this connection.')
        self._run_transfer()
        self.invalidate_recordset(['last_summary', 'state', 'error_count', 'log_count'])
        level = 'success' if self.state == 'done' else 'warning'
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': 'Transfer finished' if self.state == 'done' else 'Transfer failed',
                'message': self.last_summary or 'Finished.',
                'type': level,
                'sticky': self.state != 'done',
            },
        }

    def action_set_draft(self):
        """Clear a stuck Queued or Running flag after a crashed job."""
        self.ensure_one()
        self.write({
            'state': 'draft',
            'last_summary': 'Marked as draft. Start the transfer again if the previous run stopped.',
        })

    def action_reset_mappings(self):
        self.ensure_one()
        if self.state == 'running':
            raise UserError('Wait until the running transfer finishes.')
        self.env['sygmetiv.transfer.map'].search([('source_id', '=', self.id)]).unlink()
        self.log_ids.unlink()
        self.write({
            'state': 'draft',
            'last_summary': 'Mappings cleared. Records already created in this database were kept.',
        })

    def action_view_logs(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Transfer Logs',
            'res_model': 'sygmetiv.transfer.log',
            'view_mode': 'list,form',
            'domain': [('source_id', '=', self.id)],
            'context': {'default_source_id': self.id},
        }

    @api.model
    def _cron_run_queued(self):
        for source in self.search([('state', '=', 'queued')]):
            try:
                source._run_transfer()
            except Exception:
                _logger.exception('Data transfer failed for source %s', source.id)

    def _run_transfer(self):
        self.ensure_one()
        self._check_ready()
        self.write({'state': 'running', 'last_run': fields.Datetime.now(), 'last_summary': 'Starting.'})
        self.log_ids.unlink()
        self._commit_progress()
        counts = {}
        try:
            client = self._rpc_client()
            client.authenticate()
            version = client.server_version()
            self._begin_runtime(client)
            self._progress(f'Connected to {self.db_name} (Odoo {version}).')
            if self.transfer_sales:
                self._import_sales(counts)
            if self.transfer_pickings:
                self._import_pickings(counts)
            if self.transfer_quants:
                self._import_quants(counts)
            if self.transfer_account_moves:
                self._import_moves(counts)
            summary = self._format_summary(version, counts)
            self.write({'state': 'done', 'last_summary': summary})
            self._commit_progress()
            try:
                self.message_post(body=summary)
            except Exception:
                _logger.exception('Could not post the transfer summary')
            return counts
        except Exception as error:
            _logger.exception('Data transfer failed for %s', self.db_name)
            message = str(error)
            if not config['test_enable']:
                self.env.cr.rollback()
                source = self.browse(self.id)
                if source.exists():
                    source.write({'state': 'failed', 'last_summary': message})
                    source._log('error', 'sygmetiv.transfer.source', source.id, message)
                    source._commit_progress()
                return counts
            self.write({'state': 'failed', 'last_summary': message})
            self._log('error', 'sygmetiv.transfer.source', self.id, message)
            raise

    def _format_summary(self, version, counts):
        lines = [f'Connected to {self.db_name} (Odoo {version}).']
        labels = {
            'sale.order': 'Sales orders',
            'stock.picking': 'Stock transfers',
            'stock.quant': 'On-hand quantities',
            'account.move': 'Journal entries',
        }
        for model, label in labels.items():
            stat = counts.get(model)
            if not stat:
                continue
            done_word = 'updated' if model == 'stock.quant' else 'created'
            lines.append(
                f"{label}: {stat['created']} {done_word}, {stat['skipped']} skipped, {stat['failed']} failed."
            )
        runtime = getattr(self.env.cr, 'syg_transfer_runtime', {}).get(self.id, {})
        masters = runtime.get('masters') or {}
        if masters:
            lines.append(
                'Created %s partners, %s products, %s accounts, %s journals and %s taxes.'
                % (
                    masters.get('res.partner', 0),
                    masters.get('product.product', 0),
                    masters.get('account.account', 0),
                    masters.get('account.journal', 0),
                    masters.get('account.tax', 0),
                )
            )
        errors = self.env['sygmetiv.transfer.log'].search_count([
            ('source_id', '=', self.id),
            ('level', '=', 'error'),
        ])
        if errors:
            lines.append(f'{errors} error(s) are listed in the log.')
        return '\n'.join(lines)
