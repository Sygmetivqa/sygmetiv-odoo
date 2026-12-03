import { Component, status, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import { useService } from "@web/core/utils/hooks";

import { getDeviceCoordinates } from "@sygmetiv_attendance/js/device_coordinates";

export class SygCheckInOutButton extends Component {
    static template = "sygmetiv_company_management.SygCheckInOutButton";
    static props = { ...standardFieldProps };

    setup() {
        this.action = useService("action");
        this.orm = useService("orm");
        this.state = useState({ busy: false });
    }

    get checkedIn() {
        return Boolean(this.props.record.data[this.props.name]);
    }

    async onClick(ev) {
        ev.preventDefault();
        ev.stopPropagation();
        if (this.state.busy) {
            return;
        }
        this.state.busy = true;
        try {
            const tracking = Boolean(this.props.record.data.attendance_device_tracking);
            const coords = tracking ? await getDeviceCoordinates() : null;
            const action = await this.orm.call(
                "syg.workplace.dashboard",
                "action_check_in_out",
                [[this.props.record.resId]],
                {
                    latitude: coords ? coords.latitude : false,
                    longitude: coords ? coords.longitude : false,
                    context: this.props.record.context,
                },
            );
            if (action) {
                await this.action.doAction(action);
            }
        } finally {
            if (status(this) !== "destroyed") {
                this.state.busy = false;
            }
        }
    }
}

export const sygCheckInOutButton = {
    component: SygCheckInOutButton,
    supportedTypes: ["boolean"],
};

registry.category("fields").add("syg_check_in_out", sygCheckInOutButton);
