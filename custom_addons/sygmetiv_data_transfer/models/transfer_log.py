# -*- coding: utf-8 -*-

from odoo import fields, models


class SygmetivTransferLog(models.Model):
    _name = 'sygmetiv.transfer.log'
    _description = 'Data Transfer Log'
    _order = 'id desc'

    source_id = fields.Many2one(
        'sygmetiv.transfer.source',
        required=True,
        ondelete='cascade',
        index=True,
    )
    level = fields.Selection(
        [('info', 'Info'), ('warning', 'Warning'), ('error', 'Error')],
        required=True,
        default='info',
        index=True,
    )
    remote_model = fields.Char(string="Remote Model")
    remote_id = fields.Integer(string="Remote ID")
    message = fields.Text(required=True)
