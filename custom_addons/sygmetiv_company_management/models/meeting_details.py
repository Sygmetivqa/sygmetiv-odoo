# -*- coding: utf-8 -*-

from odoo import api, fields, models
from odoo.exceptions import ValidationError


class SygMeetingDetailsMixin(models.AbstractModel):
    _name = 'syg.meeting.details.mixin'
    _description = 'Meeting details for demo, training and meeting tasks'

    syg_task_type_id = fields.Many2one(
        'syg.task.type',
        string="Task Type",
        index=True,
        tracking=True,
    )
    syg_is_meeting = fields.Boolean(compute='_compute_syg_is_meeting')

    @api.depends('syg_task_type_id.is_meeting')
    def _compute_syg_is_meeting(self):
        for rec in self:
            rec.syg_is_meeting = bool(rec.syg_task_type_id.is_meeting)

    def _check_syg_meeting_values(self):
        for rec in self:
            if not rec.syg_is_meeting:
                continue
            if not rec.syg_attendee_line_ids:
                raise ValidationError(self.env._(
                    "Demo, training and meeting tasks need at least one attendee and a role type."
                ))


class SygMeetingAttendee(models.Model):
    _name = 'syg.meeting.attendee'
    _description = 'Meeting Attendee'
    _order = 'id'

    task_id = fields.Many2one(
        'project.task',
        string="Task",
        ondelete='cascade',
        index=True,
    )
    request_id = fields.Many2one(
        'syg.task.request',
        string="Task Request",
        ondelete='cascade',
        index=True,
    )
    user_id = fields.Many2one(
        'res.users',
        string="Attendee",
        required=True,
        ondelete='restrict',
        domain="[('share', '=', False), ('active', '=', True)]",
    )
    role_type_id = fields.Many2one(
        'syg.role.type',
        string="Role Type",
        required=True,
        ondelete='restrict',
    )
    requires_presentation = fields.Boolean(
        related='role_type_id.requires_presentation',
    )
    presentation_time = fields.Float(
        string="Presentation Time",
        help="Optional length of the presentation. Only presenter roles use this.",
    )

    _user_task_unique = models.Constraint(
        'unique(task_id, user_id)',
        "This user is already an attendee of the task.",
    )
    _user_request_unique = models.Constraint(
        'unique(request_id, user_id)',
        "This user is already an attendee of the task request.",
    )

    @api.onchange('role_type_id')
    def _onchange_role_type_id(self):
        if not self.role_type_id.requires_presentation:
            self.presentation_time = 0.0

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines._clear_unused_presentation_time()
        return lines

    def write(self, vals):
        res = super().write(vals)
        if not self.env.context.get('syg_skip_presentation_cleanup') and (
            'role_type_id' in vals or 'presentation_time' in vals
        ):
            self._clear_unused_presentation_time()
        if {'user_id', 'task_id'} & set(vals):
            self.task_id._syg_add_attendees_as_assignees()
        return res

    def _clear_unused_presentation_time(self):
        to_clear = self.filtered(
            lambda line: line.presentation_time and not line.role_type_id.requires_presentation
        )
        if to_clear:
            to_clear.with_context(syg_skip_presentation_cleanup=True).write({
                'presentation_time': 0.0,
            })
