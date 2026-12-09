/** @odoo-module */

import { Navbar } from "@point_of_sale/app/components/navbar/navbar";
import { patch } from "@web/core/utils/patch";

patch(Navbar.prototype, {
    get showCreateProductButton() {
        return super.showCreateProductButton && this.pos.router?.state?.current !== "FloorScreen";
    },

    get activeOrderCount() {
        const orders = this.pos?.models?.["pos.order"];
        if (!orders) {
            return 0;
        }
        const activeScreens = ["ReceiptScreen", "TipScreen"];
        return orders.filter((order) => {
            const screenName = order.getScreenData?.().name;
            return (!order.finalized || activeScreens.includes(screenName)) && order.uiState?.displayed;
        }).length;
    },
});
