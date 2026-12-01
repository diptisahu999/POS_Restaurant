/** @odoo-module */

import { _t } from "@web/core/l10n/translation";
import { onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { AlertDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { TextInputPopup } from "@point_of_sale/app/components/popups/text_input_popup/text_input_popup";
import { PartnerList } from "@point_of_sale/app/screens/partner_list/partner_list";
import { PaymentScreen } from "@point_of_sale/app/screens/payment_screen/payment_screen";
import { makeAwaitable } from "@point_of_sale/app/utils/make_awaitable_dialog";

function isNcPaymentLine(line) {
    if (!line) {
        return false;
    }
    const name = (line.payment_method_id?.name || "").toLowerCase().trim();
    return name.includes("no charge") || name.includes("(nc)") || name === "nc" || Boolean(line.nc_reason);
}

export class ResettlementPaymentScreen extends PaymentScreen {
    static template = "custom_pos_resettlement.ResettlementPaymentScreen";

    setup() {
        super.setup(...arguments);

        const order = this.pos.models["pos.order"].getBy("uuid", this.props.orderUuid);
        if (order) {
            if (!order.uiState) {
                order.uiState = {};
            }
            if (!order.uiState.isResettlingPayment && this.pos.canResettlePayment(order)) {
                order.uiState.isResettlingPayment = true;
                order.uiState.resettlementReturnScreen = order.uiState.resettlementReturnScreen || "ReceiptScreen";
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
            }
        }

        this.resettlementState = useState({
            isSubmitting: false,
            reason: order?.uiState?.resettlementReason || "",
        });

        onWillUnmount(() => {
            const current = this.currentOrder;
            if (current?.uiState?.isResettlingPayment && !this.resettlementState.isSubmitting) {
                this.pos.finishOrCancelResettlementRefresh(current);
            }
        });
    }

    syncElectronicPaymentLines() {
        // Preserve existing settled payment lines untouched when opening ResettlementPaymentScreen
    }

    onMounted() {
        const order = this.currentOrder;
        if (!order || !this.pos.canResettlePayment(order)) {
            const fallback = this.pos.defaultPage;
            this.pos.navigate(fallback.page, fallback.params);
            return;
        }
        order.uiState.isResettlingPayment = true;
        for (const p of [...order.payment_ids]) {
            if (p.is_change) {
                p.delete();
            }
        }
        if (order.payment_ids.length) {
            this.selectPaymentLine(order.payment_ids[0].uuid);
        }
    }

    get originalPaymentsText() {
        const orig = this.currentOrder?.uiState?.resettlementOriginalPayments || [];
        if (!orig.length) {
            return _t("None");
        }
        return orig
            .map((p) => `${p.name}: ${this.env.utils.formatCurrency(p.amount)}`)
            .join(", ");
    }

    clearDraftPayments() {
        const order = this.currentOrder;
        if (!order) {
            return;
        }
        for (const line of [...order.payment_ids]) {
            order.removePaymentline(line);
        }
        this.numberBuffer.reset();
    }

    async selectPartnerForResettlement() {
        const order = this.currentOrder;
        if (!order) {
            return false;
        }
        const currentPartner = order.getPartner();
        const payload = await makeAwaitable(this.dialog, PartnerList, {
            partner: currentPartner,
        });
        // Update partner directly on the order without re-running pricelist/tax recomputation
        order.partner_id = payload || false;
        return payload;
    }

    async editResettlementReason() {
        const reason = await makeAwaitable(this.dialog, TextInputPopup, {
            title: _t("Resettlement Reason (Optional)"),
            startingValue: this.resettlementState.reason || "",
            placeholder: _t("Enter reason or select a quick option below..."),
            buttons: [
                { label: _t("Customer changed payment method") },
                { label: _t("Wrong tender selected by cashier") },
                { label: _t("Split payment requested") },
                { label: _t("Converted to No Charge (NC)") },
            ],
            rows: 3,
        });
        if (reason !== undefined && reason !== null) {
            const clean = String(reason).trim();
            this.resettlementState.reason = clean;
            if (this.currentOrder?.uiState) {
                this.currentOrder.uiState.resettlementReason = clean;
            }
        }
    }

    async cancelResettlement() {
        const order = this.currentOrder;
        if (!order) {
            return;
        }
        const returnScreen = order.uiState?.resettlementReturnScreen || "ReceiptScreen";
        await this.pos.finishOrCancelResettlementRefresh(order);
        if (returnScreen === "TicketScreen") {
            this.pos.navigate("TicketScreen");
        } else {
            this.pos.navigate("ReceiptScreen", { orderUuid: order.uuid });
        }
    }

    _checkCashRounding(order) {
        if (!this.pos.config.hasCashRounding) {
            return true;
        }
        const cashRounding = this.pos.config.rounding_method;
        const currency = this.pos.currency;
        for (const payment of order.payment_ids) {
            if (!payment.payment_method_id?.is_cash_count) {
                continue;
            }
            const amountPaid = payment.getAmount();
            const expectedAmountPaid = cashRounding.round(amountPaid);
            if (!currency.isZero(expectedAmountPaid - amountPaid)) {
                this.dialog.add(AlertDialog, {
                    title: _t("Rounding error in payment lines"),
                    body: _t("Please adjust the cash payment amount to match the cash rounding rule."),
                });
                return false;
            }
        }
        return true;
    }

    async validateOrder(isForceValidate = false) {
        return await this.confirmResettlement();
    }

    async confirmResettlement() {
        const order = this.currentOrder;
        if (!order || this.resettlementState.isSubmitting) {
            return false;
        }
        if (!this.pos.canResettlePayment(order)) {
            this.dialog.add(AlertDialog, {
                title: _t("Resettlement Not Allowed"),
                body: _t("This order can no longer be resettled."),
            });
            return false;
        }

        this.numberBuffer.capture();

        if (!this._checkCashRounding(order)) {
            return false;
        }

        // Remove zero-amount or incomplete draft payment lines
        const toRemove = [];
        for (const line of order.payment_ids) {
            if (!line.isDone() || line.getAmount() === 0) {
                if (!this.pos.currency.isZero(order.priceIncl) || order.payment_ids.length > 1) {
                    toRemove.push(line);
                }
            }
        }
        for (const line of toRemove) {
            order.removePaymentline(line);
        }

        if (!this.pos.currency.isZero(order.priceIncl) && order.payment_ids.length === 0) {
            this.notification.add(_t("Select at least one payment method to confirm resettlement."));
            return false;
        }

        if (!order.isPaid()) {
            this.notification.add(_t("Remaining balance must be paid before confirming resettlement."));
            return false;
        }

        const hasCashLine = order.payment_ids.some((p) => p.payment_method_id?.is_cash_count);
        const overpaidDiff = this.pos.currency.round(order.amountPaid - order.totalDue);
        if (order.priceIncl >= 0 && !hasCashLine && !this.pos.currency.isZero(overpaidDiff) && overpaidDiff > 0) {
            this.dialog.add(AlertDialog, {
                title: _t("Invalid Non-Cash Overpayment"),
                body: _t("Non-cash payment total cannot exceed the bill amount."),
            });
            return false;
        }

        if (
            Math.abs(order.priceIncl - order.amountPaid + order.appliedRounding) > 0.00001 &&
            !this.pos.models["pos.payment.method"].some((pm) => pm.is_cash_count)
        ) {
            this.dialog.add(AlertDialog, {
                title: _t("Cannot return change without a cash payment method"),
                body: _t("Please pay the exact amount or configure a cash payment method."),
            });
            return false;
        }

        if (!order.isRefund) {
            for (const line of order.payment_ids) {
                if (line.getAmount() < -0.005) {
                    this.dialog.add(AlertDialog, {
                        title: _t("Negative Payment Not Allowed"),
                        body: _t("Payment amount cannot be negative for a regular order."),
                    });
                    return false;
                }
            }
        }

        const requiresPartner = order.payment_ids.some((p) => p.payment_method_id?.split_transactions);
        if (requiresPartner && !order.getPartner()) {
            const partner = await this.selectPartnerForResettlement();
            if (!partner) {
                this.dialog.add(AlertDialog, {
                    title: _t("Customer Required"),
                    body: _t("Please select a Customer for the Customer Account payment method."),
                });
            }
            return false;
        }

        const ncLines = order.payment_ids.filter((p) => isNcPaymentLine(p));
        let finalNcReason = "";
        if (ncLines.length) {
            finalNcReason = (ncLines.find((l) => l.nc_reason)?.nc_reason || order.nc_reason || "").trim();
            if (!finalNcReason) {
                const enteredReason = await makeAwaitable(this.dialog, TextInputPopup, {
                    title: _t("No Charge (NC) - Reason Required"),
                    placeholder: _t("Select a quick reason above or enter reason here..."),
                    buttons: [
                        { label: _t("Complimentary") },
                        { label: _t("Manager Approval") },
                        { label: _t("Staff Meal") },
                        { label: _t("VIP / Owner Guest") },
                        { label: _t("Food Quality Issue") },
                    ],
                    rows: 3,
                });
                if (!enteredReason || !enteredReason.trim()) {
                    return false;
                }
                finalNcReason = enteredReason.trim();
                for (const l of ncLines) {
                    l.nc_reason = finalNcReason;
                }
            }
        }

        const paymentsPayload = order.payment_ids.map((p) => ({
            payment_method_id: p.payment_method_id.id,
            amount: p.getAmount(),
            nc_reason: isNcPaymentLine(p) ? (p.nc_reason || finalNcReason) : "",
            card_type: p.card_type || false,
            card_brand: p.card_brand || false,
            card_no: p.card_no || false,
            cardholder_name: p.cardholder_name || false,
            payment_ref_no: p.payment_ref_no || false,
            transaction_id: p.transaction_id || false,
        }));

        this.resettlementState.isSubmitting = true;
        this.pos.env.services.ui.block();
        try {
            await this.pos.data.call(
                "pos.order",
                "action_resettle_payments",
                [
                    [order.id],
                    paymentsPayload,
                    finalNcReason,
                    this.resettlementState.reason || "",
                    order.partner_id?.id || false,
                ],
                {},
                false
            );
            await this.pos.finishOrCancelResettlementRefresh(order);
            this.notification.add(_t("Payment resettled successfully."), { type: "success" });
            this.pos.navigate("ReceiptScreen", {
                orderUuid: order.uuid,
            });
            return true;
        } finally {
            this.resettlementState.isSubmitting = false;
            this.pos.env.services.ui.unblock();
        }
    }
}

registry.category("pos_pages").add("ResettlementPaymentScreen", {
    name: "ResettlementPaymentScreen",
    component: ResettlementPaymentScreen,
    route: `/pos/ui/${odoo.pos_config_id}/resettle/{string:orderUuid}`,
    params: {
        orderUuid: true,
        orderFinalized: true,
    },
});
