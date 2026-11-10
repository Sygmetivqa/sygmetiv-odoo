# -*- coding: utf-8 -*-

from odoo import api, fields, models


class SygmetivTransferMap(models.Model):
    _name = 'sygmetiv.transfer.map'
    _description = 'Data Transfer ID Map'
    _order = 'remote_model, remote_id'

    source_id = fields.Many2one(
        'sygmetiv.transfer.source',
        required=True,
        ondelete='cascade',
        index=True,
    )
    remote_model = fields.Char(required=True, index=True)
    remote_id = fields.Integer(required=True, index=True)
    local_model = fields.Char(required=True)
    local_res_id = fields.Integer(required=True, string="Local ID")
    local_display = fields.Char(string="Local Record", compute='_compute_local_display')

    _remote_unique = models.Constraint(
        'unique(source_id, remote_model, remote_id)',
        'This remote record is already mapped.',
    )

    @api.depends('local_model', 'local_res_id')
    def _compute_local_display(self):
        for item in self:
            record = item._local_record()
            item.local_display = record.display_name if record else False

    def _local_record(self):
        self.ensure_one()
        if not self.local_model or self.local_model not in self.env or not self.local_res_id:
            return self.env['sygmetiv.transfer.map']
        return self.env[self.local_model].browse(self.local_res_id).exists()
