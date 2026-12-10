/** @odoo-module */

import { patch } from "@web/core/utils/patch";
import { PosStore } from "@point_of_sale/app/services/pos_store";
import { AlertDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { _t } from "@web/core/l10n/translation";
import { user } from "@web/core/user";

patch(PosStore.prototype, {
    async checkAccessRight() {
        await super.checkAccessRight(...arguments);
        try {
            this._liveCancelOrderAccess = await user.hasGroup(
                "custom_acceess_rights.group_allow_cancel_pos_order"
            );
        } catch {
            // Offline or RPC unavailable: fall back to loaded POS user data
        }
    },

    hasCancelOrderAccess() {
        if (this._liveCancelOrderAccess !== undefined) {
            return Boolean(this._liveCancelOrderAccess);
        }
        return Boolean(
            this.user?._has_cancel_pos_order_access ??
                this.user?.raw?._has_cancel_pos_order_access ??
                this.user?.raw?.has_cancel_pos_order_access ??
                this.user?.has_cancel_pos_order_access
        );
    },

    _showCancelPermissionDenied() {
        this.dialog.add(AlertDialog, {
            title: _t("Permission Denied"),
            body: _t(
                "You do not have permission to cancel orders or items. "
                + "Please contact your administrator to enable 'Allow Cancel Order / Items' in your user settings."
            ),
        });
    },

    async onDeleteOrder(order) {
        if (!this.hasCancelOrderAccess()) {
            this._showCancelPermissionDenied();
            return false;
        }
        return await super.onDeleteOrder(...arguments);
    },

    async executeCancelOrderResult(order, result) {
        if (!this.hasCancelOrderAccess()) {
            this._showCancelPermissionDenied();
            return { cancelled: false, fullOrderCancelled: false };
        }
        return await super.executeCancelOrderResult(...arguments);
    },

    async _cancelSelectedOrderItems(order, selectedItems, reason = "") {
        if (!this.hasCancelOrderAccess()) {
            this._showCancelPermissionDenied();
            return false;
        }
        return await super._cancelSelectedOrderItems(...arguments);
    },
});
