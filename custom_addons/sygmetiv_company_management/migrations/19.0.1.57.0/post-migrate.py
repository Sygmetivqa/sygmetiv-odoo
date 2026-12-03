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


def migrate(cr, version):
    if not _has_column(cr, 'syg_meeting_attendee', 'user_id'):
        return
    if _has_column(cr, 'syg_meeting_attendee', 'employee_id'):
        cr.execute("""
            UPDATE syg_meeting_attendee line
               SET user_id = employee.user_id
              FROM hr_employee employee
             WHERE line.employee_id = employee.id
               AND line.user_id IS NULL
               AND employee.user_id IS NOT NULL
        """)
        cr.execute("ALTER TABLE syg_meeting_attendee DROP COLUMN employee_id")
