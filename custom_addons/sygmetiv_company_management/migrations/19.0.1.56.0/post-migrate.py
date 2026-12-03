# -*- coding: utf-8 -*-


def _has_table(cr, table):
    cr.execute(
        """
        SELECT 1
          FROM information_schema.tables
         WHERE table_name = %s
        """,
        (table,),
    )
    return bool(cr.fetchone())


def migrate(cr, version):
    if not _has_table(cr, 'syg_meeting_attendee_migrate'):
        return
    if not _has_table(cr, 'syg_meeting_attendee'):
        return
    cr.execute("""
        INSERT INTO syg_meeting_attendee
            (task_id, user_id, role_type_id, presentation_time, create_date, write_date)
        SELECT migrated.parent_id, employee.user_id, migrated.role_type_id,
               COALESCE(migrated.presentation_time, 0),
               NOW() AT TIME ZONE 'UTC', NOW() AT TIME ZONE 'UTC'
          FROM syg_meeting_attendee_migrate migrated
          JOIN hr_employee employee ON employee.id = migrated.employee_id
         WHERE migrated.parent_model = 'project.task'
           AND employee.user_id IS NOT NULL
           AND NOT EXISTS (
                SELECT 1
                  FROM syg_meeting_attendee line
                 WHERE line.task_id = migrated.parent_id
                   AND line.user_id = employee.user_id
           )
    """)
    cr.execute("""
        INSERT INTO syg_meeting_attendee
            (request_id, user_id, role_type_id, presentation_time, create_date, write_date)
        SELECT migrated.parent_id, employee.user_id, migrated.role_type_id,
               COALESCE(migrated.presentation_time, 0),
               NOW() AT TIME ZONE 'UTC', NOW() AT TIME ZONE 'UTC'
          FROM syg_meeting_attendee_migrate migrated
          JOIN hr_employee employee ON employee.id = migrated.employee_id
         WHERE migrated.parent_model = 'syg.task.request'
           AND employee.user_id IS NOT NULL
           AND NOT EXISTS (
                SELECT 1
                  FROM syg_meeting_attendee line
                 WHERE line.request_id = migrated.parent_id
                   AND line.user_id = employee.user_id
           )
    """)
    cr.execute("DROP TABLE syg_meeting_attendee_migrate")
