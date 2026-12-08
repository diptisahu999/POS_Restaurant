/** @odoo-module */

import { patch } from "@web/core/utils/patch";
import { PosStore } from "@point_of_sale/app/services/pos_store";
import { PosOrder } from "@point_of_sale/app/models/pos_order";
import { PosOrderline } from "@point_of_sale/app/models/pos_order_line";
import { makeAwaitable } from "@point_of_sale/app/utils/make_awaitable_dialog";
import { CancelOrderPopup } from "@custom_cancel_order/app/cancel_order_popup";
import { AlertDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { _t } from "@web/core/l10n/translation";

/**
 * Temporarily allow modifying/removing a line that was already sent to kitchen
 * strictly when executed via the Cancel Order -> Cancel Items dialog.
 */
function runWithCancelBypass(line, fn) {
    if (!line) {
        return fn();
    }
    const targetLines =
        typeof line.getAllLinesInCombo === "function" ? line.getAllLinesInCombo() : [line];
    const savedState = targetLines.map((l) => ({
        line: l,
        wasSent: Boolean(l.is_sent_to_kitchen),
    }));
    for (const entry of savedState) {
        entry.line._allowCancelBypass = true;
        if (entry.wasSent) {
            entry.line.is_sent_to_kitchen = false;
        }
    }
    try {
        return fn();
    } finally {
        for (const entry of savedState) {
            entry.line._allowCancelBypass = false;
            if (entry.wasSent && typeof entry.line.is_sent_to_kitchen !== "undefined") {
                entry.line.is_sent_to_kitchen = entry.wasSent;
            }
        }
    }
}

patch(PosOrderline.prototype, {
    setQuantity(quantity, keep_price) {
        if (this._allowCancelBypass) {
            const wasSent = Boolean(this.is_sent_to_kitchen);
            this.is_sent_to_kitchen = false;
            try {
                return super.setQuantity(...arguments);
            } finally {
                this.is_sent_to_kitchen = wasSent;
            }
        }
        return super.setQuantity(...arguments);
    },

    delete() {
        if (this._allowCancelBypass) {
            const wasSent = Boolean(this.is_sent_to_kitchen);
            this.is_sent_to_kitchen = false;
            try {
                return super.delete(...arguments);
            } finally {
                this.is_sent_to_kitchen = wasSent;
            }
        }
        return super.delete(...arguments);
    },
});

patch(PosOrder.prototype, {
    removeOrderline(line) {
        if (line && line._allowCancelBypass) {
            return runWithCancelBypass(line, () => super.removeOrderline(...arguments));
        }
        return super.removeOrderline(...arguments);
    },
});

patch(PosStore.prototype, {
    async beforeDeleteOrder(order, opts = {}) {
        if (order && order._skipCancelConfirm) {
            return true;
        }
        return await super.beforeDeleteOrder(...arguments);
    },

    async onDeleteOrder(order) {
        if (!order || order._skipCancelPopup) {
            return await super.onDeleteOrder(...arguments);
        }

        const lines = order.getOrderlines ? order.getOrderlines() : order.lines || [];
        if (!lines.length) {
            return await super.onDeleteOrder(...arguments);
        }

        const result = await makeAwaitable(this.dialog, CancelOrderPopup, {
            order,
            pos: this,
        });

        if (!result) {
            return false;
        }

        const cancelRes = await this.executeCancelOrderResult(order, result);
        return Boolean(cancelRes?.fullOrderCancelled);
    },

    async executeCancelOrderResult(order, result) {
        if (!order || !result) {
            return { cancelled: false, fullOrderCancelled: false };
        }

        if (result.action === "full") {
            if (order.isSynced && result.reason) {
                try {
                    await this.data.call("pos.order", "log_full_order_cancel", [
                        order.id || false,
                        order.uuid || false,
                        result.reason,
                    ]);
                } catch (err) {
                    console.warn("Could not log full order cancellation reason:", err);
                }
            }
            order._skipCancelConfirm = true;
            try {
                const deleted = await super.onDeleteOrder(order);
                return { cancelled: Boolean(deleted), fullOrderCancelled: Boolean(deleted) };
            } finally {
                order._skipCancelConfirm = false;
            }
        }

        if (result.action === "items" && Array.isArray(result.items) && result.items.length > 0) {
            const fullCancelled = await this._cancelSelectedOrderItems(
                order,
                result.items,
                result.reason || ""
            );
            return { cancelled: true, fullOrderCancelled: Boolean(fullCancelled) };
        }

        return { cancelled: false, fullOrderCancelled: false };
    },

    async _cancelSelectedOrderItems(order, selectedItems, reason = "") {
        const config = this.config;
        const nonDiscountLines = (order.getOrderlines ? order.getOrderlines() : order.lines || []).filter(
            (l) => {
                if (!l || l.combo_parent_id) {
                    return false;
                }
                const isDiscount = Boolean(
                    l.isDiscountLine ||
                        l.uiState?.isDiscountLine ||
                        (config?.module_pos_discount &&
                            l.product_id?.id === config?.discount_product_id?.id)
                );
                return !isDiscount && Number(l.qty || 0) > 0;
            }
        );

        const cancelByUuid = new Map(selectedItems.map((it) => [it.lineUuid, it.cancelQty]));
        const willCancelAllItems =
            nonDiscountLines.length > 0 &&
            nonDiscountLines.every((l) => (cancelByUuid.get(l.uuid) || 0) >= Number(l.qty || 0));

        if (order.isSynced) {
            try {
                const payloadItems = selectedItems.map((it) => ({
                    line_id: it.lineId || false,
                    line_uuid: it.lineUuid || false,
                    cancel_qty: it.cancelQty,
                }));
                const res = await this.data.call("pos.order", "cancel_order_items", [
                    order.id || false,
                    order.uuid || false,
                    payloadItems,
                    reason,
                ]);
                if (res?.full_order_cancelled) {
                    order._skipCancelConfirm = true;
                    try {
                        return await super.onDeleteOrder(order);
                    } finally {
                        order._skipCancelConfirm = false;
                    }
                }
            } catch (err) {
                this.dialog.add(AlertDialog, {
                    title: _t("Cancellation Failed"),
                    body: err?.data?.message || err?.message || _t("Could not cancel the selected items."),
                });
                return false;
            }
        }

        if (willCancelAllItems) {
            order._skipCancelConfirm = true;
            try {
                return await super.onDeleteOrder(order);
            } finally {
                order._skipCancelConfirm = false;
            }
        }

        const cancelledLabels = [];
        for (const item of selectedItems) {
            const line = item.line;
            if (!line) {
                continue;
            }
            const currentQty = Number(line.qty || 0);
            const cancelQty = Number(item.cancelQty || 0);
            if (cancelQty <= 0 || currentQty <= 0) {
                continue;
            }
            const prodName = line.full_product_name || line.product_id?.display_name || _t("Item");
            cancelledLabels.push(`${cancelQty}x ${prodName}`);

            if (cancelQty >= currentQty) {
                runWithCancelBypass(line, () => order.removeOrderline(line));
            } else {
                runWithCancelBypass(line, () => line.setQuantity(currentQty - cancelQty, true));
            }
        }

        if ("is_sent_to_kitchen" in order) {
            order.is_sent_to_kitchen = (order.lines || []).some((l) => Boolean(l.is_sent_to_kitchen));
        }

        if (cancelledLabels.length > 0 && this.notification) {
            this.notification.add(
                _t("Cancelled: %s", cancelledLabels.join(", ")),
                { type: "info" }
            );
        }

        return false;
    },
});
