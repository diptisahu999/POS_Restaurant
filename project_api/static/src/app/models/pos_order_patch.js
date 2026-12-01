/** @odoo-module */

import { PosOrder } from "@point_of_sale/app/models/pos_order";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";

function isAppOrder(order) {
    return Boolean(
        order?.is_app_order ||
            order?.raw?.is_app_order ||
            (typeof order?.pos_reference === "string" && order.pos_reference.startsWith("App Order"))
    );
}

function getAppGuestDisplayName(order) {
    const guest = order?.guest_name || order?.raw?.guest_name;
    const floating = order?.floating_order_name || order?.raw?.floating_order_name;
    const room = order?.room_number || order?.raw?.room_number;
    const resName = order?.res_name || order?.raw?.res_name;
    const val = guest || floating || room || resName || "";
    return typeof val === "string" ? val.trim() : "";
}

patch(PosOrder.prototype, {
    get floatingOrderName() {
        if (isAppOrder(this)) {
            const appName = getAppGuestDisplayName(this);
            if (appName) {
                return appName;
            }
        }
        const track =
            this.tracking_number && this.tracking_number !== false
                ? this.tracking_number.toString()
                : "";
        return (this.floating_order_name || "") || track || "";
    },

    getName() {
        if (isAppOrder(this)) {
            const appName = getAppGuestDisplayName(this);
            if (appName) {
                return this.isRefund ? `${appName}${_t(" (Refund)")}` : appName;
            }
        }
        const name = super.getName(...arguments);
        if (name === "false") {
            return this.pos_reference || "";
        }
        return name;
    },
});
