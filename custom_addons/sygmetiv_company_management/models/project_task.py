# -*- coding: utf-8 -*-

from odoo import api, fields, models
from odoo.fields import Command


class ProjectTask(models.Model):
    _inherit = ['project.task', 'syg.meeting.details.mixin']

    syg_attendee_line_ids = fields.One2many(
        'syg.meeting.attendee',
        'task_id',
        string="Attendees",
        copy=True,
    )
    syg_vendor_id = fields.Many2one(
        'res.partner',
        string="Vendor",
        domain="[('supplier_rank', '>', 0)]",
        index=True,
        tracking=True,
    )
    syg_task_request_id = fields.Many2one(
        'syg.task.request',
        string="Task Request",
        readonly=True,
        copy=False,
        index=True,
    )
    syg_task_request_name = fields.Char(related='syg_task_request_id.display_name', string="Task Request")

    @api.constrains('syg_task_type_id', 'syg_attendee_line_ids')
    def _check_syg_meeting_details(self):
        self._check_syg_meeting_values()

    @api.model_create_multi
    def create(self, vals_list):
        tasks = super().create(vals_list)
        tasks._syg_add_attendees_as_assignees()
        return tasks

    def write(self, vals):
        res = super().write(vals)
        if 'syg_attendee_line_ids' in vals and not self.env.context.get('syg_skip_attendee_assign'):
            self._syg_add_attendees_as_assignees()
        return res

    def _syg_add_attendees_as_assignees(self):
        """Employees chosen as attendees are also assignees of the task."""
        for task in self.filtered('syg_is_meeting'):
            users = task.syg_attendee_line_ids.employee_id.user_id.filtered(
                lambda user: user and not user.share
            )
            missing = users - task.user_ids
            if missing:
                task.with_context(syg_skip_attendee_assign=True).write({
                    'user_ids': [Command.link(user.id) for user in missing],
                })

    def action_open_subtasks(self):
        """Open sub-tasks for task forms that still call this button.

        The installed project form uses an object button named
        action_open_subtasks. Current Odoo opens the same list with a window
        action, so the method is no longer on project.task and view validation
        fails while upgrading this module.
        """
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'project.project_task_action_sub_task'
        )
        action['domain'] = [('id', 'child_of', self.id), ('id', '!=', self.id)]
        action['context'] = {
            **self.env.context,
            'show_project_update': False,
            'default_parent_id': self.id,
        }
        return action

    def action_open_task_request(self):
        self.ensure_one()
        if not self.syg_task_request_id:
            return True
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Task Request"),
            'res_model': 'syg.task.request',
            'res_id': self.syg_task_request_id.id,
            'view_mode': 'form',
            'target': 'current',
        }
