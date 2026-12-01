/** @odoo-module */

import { TicketScreen } from "@point_of_sale/app/screens/ticket_screen/ticket_screen";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";

function isAppOrderPaid(order) {
    const isApp = Boolean(
        order?.is_app_order ||
            order?.raw?.is_app_order ||
            (typeof order?.pos_reference === "string" && order.pos_reference.startsWith("App Order"))
    );
    if (!isApp) {
        return false;
    }
    const payStatus = order?.payment_status || order?.raw?.payment_status;
    const confirmed = Boolean(order?.is_order_confirmed || order?.raw?.is_order_confirmed);
    return order.state === "paid" || order.state === "done" || payStatus === "paid" || confirmed;
}

patch(TicketScreen.prototype, {
    getStatus(order) {
        if (isAppOrderPaid(order)) {
            return _t("Order Confirmed");
        }
        return super.getStatus(...arguments);
    },
});
