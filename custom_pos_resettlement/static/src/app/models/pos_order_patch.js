/** @odoo-module */

import { patch } from "@web/core/utils/patch";
import { PosOrder } from "@point_of_sale/app/models/pos_order";

patch(PosOrder.prototype, {
    assertEditable() {
        if (this.uiState?.isResettlingPayment) {
            return true;
        }
        return super.assertEditable(...arguments);
    },

    removePaymentline(line) {
        if (this.uiState?.isResettlingPayment) {
            if (this.getSelectedPaymentline() === line) {
                this.selectPaymentline(undefined);
            }
            line.delete();
            return;
        }
        return super.removePaymentline(...arguments);
    },

    isDirty() {
        if (this.uiState?.isResettlingPayment) {
            return false;
        }
        return super.isDirty(...arguments);
    },
});
