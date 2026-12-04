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
            this._livePaymentResettlementAccess = await user.hasGroup(
                "custom_pos_resettlement.group_allow_payment_resettlement"
            );
        } catch {
            // Offline or RPC unavailable: fall back to cached POS user data
        }
    },

    hasPaymentResettlementAccess() {
        if (this._livePaymentResettlementAccess !== undefined) {
            return Boolean(this._livePaymentResettlementAccess);
        }
        return Boolean(
            this.user?._has_payment_resettlement_access ??
                this.user?.raw?._has_payment_resettlement_access ??
                this.user?.raw?.has_payment_resettlement_access ??
                this.user?.has_payment_resettlement_access
        );
    },

    canEditPayment(order) {
        if (!this.hasPaymentResettlementAccess()) {
            return false;
        }
        return super.canEditPayment(...arguments);
    },

    canResettlePayment(order) {
        if (!order || !order.isSynced) {
            return false;
        }
        if (!this.hasPaymentResettlementAccess()) {
            return false;
        }
        if (order.state !== "paid") {
            return false;
        }
        if (order.raw?.account_move || order.account_move) {
            return false;
        }
        const orderSessionId = order.session_id?.id || order.raw?.session_id;
        if (orderSessionId && this.session?.id && orderSessionId !== this.session.id) {
            return false;
        }
        return true;
    },

    startPaymentResettlement(order, returnScreen = "ReceiptScreen") {
        if (!this.hasPaymentResettlementAccess()) {
            this.dialog.add(AlertDialog, {
                title: _t("Permission Required"),
                body: _t(
                    "You do not have permission to resettle payments. Please enable 'Allow Payment Resettlement' in your user settings."
                ),
            });
            return;
        }
        if (!this.canResettlePayment(order)) {
            this.dialog.add(AlertDialog, {
                title: _t("Resettlement Not Available"),
                body: _t("Only paid, non-invoiced orders in the currently open POS session can be resettled."),
            });
            return;
        }

        if (!order.uiState) {
            order.uiState = {};
        }
        order.uiState.isResettlingPayment = true;
        order.uiState.resettlementReturnScreen = returnScreen;
        order.uiState.resettlementOriginalPayments = (order.payment_ids || [])
            .filter((p) => !p.is_change)
            .map((p) => ({
                id: p.id,
                name: p.payment_method_id?.name || _t("Payment"),
                amount: p.getAmount(),
            }));
        order.uiState.resettlementOriginalNcReason = order.nc_reason || "";
        order.uiState.resettlementOriginalPartnerId = order.partner_id?.id || false;
        order.uiState.resettlementReason = "";

        // Remove server change lines locally so the payment screen computes change cleanly
        for (const p of [...(order.payment_ids || [])]) {
            if (p.is_change) {
                p.delete();
            }
        }

        this.navigate("ResettlementPaymentScreen", {
            orderUuid: order.uuid,
        });
    },

    async finishOrCancelResettlementRefresh(order) {
        if (!order) {
            return;
        }
        if (order.uiState) {
            order.uiState.isResettlingPayment = false;
            delete order.uiState.resettlementReason;
            delete order.uiState.resettlementOriginalPayments;
            delete order.uiState.resettlementOriginalNcReason;
            delete order.uiState.resettlementOriginalPartnerId;
        }
        for (const p of [...(order.payment_ids || [])]) {
            p.delete();
        }
        await this.data.loadServerOrders([["id", "=", order.id]]);
    },

    async onClickBackButton() {
        if (this.router.state.current === "ResettlementPaymentScreen") {
            const uuid = this.router.state.params?.orderUuid;
            const order = uuid ? this.models["pos.order"].getBy("uuid", uuid) : null;
            if (order) {
                const returnScreen = order.uiState?.resettlementReturnScreen || "ReceiptScreen";
                await this.finishOrCancelResettlementRefresh(order);
                if (returnScreen === "TicketScreen") {
                    this.navigate("TicketScreen");
                } else {
                    this.navigate("ReceiptScreen", { orderUuid: order.uuid });
                }
                return;
            }
        }
        return await super.onClickBackButton(...arguments);
    },
});
