# -*- coding: utf-8 -*-


def _has_column(cr, table, column):
    cr.execute(
        """
        SELECT 1
          FROM information_schema.columns
         WHERE table_name = %s
           AND column_name = %s
        """,
        (table, column),
    )
    return bool(cr.fetchone())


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
    cr.execute("""
        CREATE TABLE IF NOT EXISTS syg_meeting_attendee_migrate (
            parent_model varchar NOT NULL,
            parent_id integer NOT NULL,
            employee_id integer NOT NULL,
            role_type_id integer,
            presentation_time double precision
        )
    """)
    if (
        _has_table(cr, 'project_task_syg_attendee_rel')
        and _has_column(cr, 'project_task', 'syg_role_type_id')
    ):
        presentation = (
            "CASE WHEN COALESCE(role.requires_presentation, false) "
            "THEN COALESCE(task.syg_presentation_time, 0) ELSE 0 END"
            if _has_column(cr, 'project_task', 'syg_presentation_time')
            else "0"
        )
        cr.execute(f"""
            INSERT INTO syg_meeting_attendee_migrate
                (parent_model, parent_id, employee_id, role_type_id, presentation_time)
            SELECT 'project.task', rel.task_id, rel.employee_id, task.syg_role_type_id,
                   {presentation}
              FROM project_task_syg_attendee_rel rel
              JOIN project_task task ON task.id = rel.task_id
              LEFT JOIN syg_role_type role ON role.id = task.syg_role_type_id
             WHERE task.syg_role_type_id IS NOT NULL
               AND NOT EXISTS (
                    SELECT 1
                      FROM syg_meeting_attendee_migrate migrated
                     WHERE migrated.parent_model = 'project.task'
                       AND migrated.parent_id = rel.task_id
                       AND migrated.employee_id = rel.employee_id
               )
        """)
    if (
        _has_table(cr, 'syg_task_request_attendee_rel')
        and _has_column(cr, 'syg_task_request', 'syg_role_type_id')
    ):
        presentation = (
            "CASE WHEN COALESCE(role.requires_presentation, false) "
            "THEN COALESCE(request.syg_presentation_time, 0) ELSE 0 END"
            if _has_column(cr, 'syg_task_request', 'syg_presentation_time')
            else "0"
        )
        cr.execute(f"""
            INSERT INTO syg_meeting_attendee_migrate
                (parent_model, parent_id, employee_id, role_type_id, presentation_time)
            SELECT 'syg.task.request', rel.request_id, rel.employee_id, request.syg_role_type_id,
                   {presentation}
              FROM syg_task_request_attendee_rel rel
              JOIN syg_task_request request ON request.id = rel.request_id
              LEFT JOIN syg_role_type role ON role.id = request.syg_role_type_id
             WHERE request.syg_role_type_id IS NOT NULL
               AND NOT EXISTS (
                    SELECT 1
                      FROM syg_meeting_attendee_migrate migrated
                     WHERE migrated.parent_model = 'syg.task.request'
                       AND migrated.parent_id = rel.request_id
                       AND migrated.employee_id = rel.employee_id
               )
        """)
