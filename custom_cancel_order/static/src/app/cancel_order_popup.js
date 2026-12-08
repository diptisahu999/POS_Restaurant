/** @odoo-module */

import { Component, useState } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { _t } from "@web/core/l10n/translation";

export class CancelOrderPopup extends Component {
    static template = "custom_cancel_order.CancelOrderPopup";
    static components = { Dialog };
    static props = ["close", "getPayload", "order", "pos", "preselectLineUuid?", "preselectProductId?"];

    setup() {
        super.setup();
        const order = this.props.order;
        const config = this.props.pos?.config;
        const rawLines = (order?.getOrderlines?.() || order?.lines || []).filter((line) => {
            if (!line) {
                return false;
            }
            const isDiscount = Boolean(
                line.isDiscountLine ||
                    line.uiState?.isDiscountLine ||
                    (config?.module_pos_discount &&
                        line.product_id?.id === config?.discount_product_id?.id)
            );
            if (isDiscount || line.combo_parent_id) {
                return false;
            }
            return Number(line.qty || 0) > 0;
        });

        const preUuid = this.props.preselectLineUuid;
        const preProdId = this.props.preselectProductId;
        let matchedPre = false;
        const items = rawLines.map((line) => {
            const qty = Number(line.qty || 0);
            const priceIncl = Number(line.priceIncl ?? 0);
            const perUnitIncl = qty > 0 ? priceIncl / qty : Number(line.price_unit || 0);
            const isPreselected = Boolean(
                (preUuid && line.uuid === preUuid) ||
                (!preUuid && !matchedPre && preProdId && (line.product_id?.id || line.product_id) === preProdId)
            );
            if (isPreselected) {
                matchedPre = true;
            }
            return {
                uuid: line.uuid,
                lineId: typeof line.id === "number" ? line.id : false,
                line,
                name: line.full_product_name || line.product_id?.display_name || _t("Item"),
                note: line.customer_note || "",
                qty,
                perUnitIncl,
                isSentToKitchen: Boolean(line.is_sent_to_kitchen),
                selected: isPreselected,
                cancelQty: qty,
            };
        });

        this.state = useState({
            mode: items.length > 0 ? "items" : "full", // 'items' | 'full'
            items,
            reason: "",
        });
    }

    get orderTitle() {
        const order = this.props.order;
        const ref = order?.pos_reference || order?.name || "";
        const total = this.formatCurrency(order?.priceIncl || 0);
        return ref ? `${ref} • ${total}` : total;
    }

    get hasCancellableItems() {
        return this.state.items.length > 0;
    }

    get selectedItems() {
        return this.state.items.filter((it) => it.selected && it.cancelQty > 0);
    }

    get allItemsSelected() {
        return (
            this.state.items.length > 0 &&
            this.state.items.every((it) => it.selected && it.cancelQty >= it.qty)
        );
    }

    get selectedCancelTotal() {
        return this.selectedItems.reduce(
            (sum, it) => sum + it.perUnitIncl * it.cancelQty,
            0
        );
    }

    get orderTotalFormatted() {
        return this.formatCurrency(this.props.order?.priceIncl || 0);
    }

    get tableOrContextLabel() {
        const order = this.props.order;
        if (order?.table_id?.table_number !== undefined && order?.table_id?.table_number !== false) {
            return _t("Table %s", order.table_id.table_number);
        }
        if (order?.table_id?.display_name) {
            return order.table_id.display_name;
        }
        if (order?.room_number) {
            return _t("Room %s", order.room_number);
        }
        return _t("Current Order");
    }

    formatCurrency(amount) {
        try {
            if (this.env.utils?.formatCurrency) {
                return this.env.utils.formatCurrency(amount || 0);
            }
        } catch {
            // fallback
        }
        return `${Number(amount || 0).toFixed(2)}`;
    }

    formatQty(qty) {
        const num = Number(qty || 0);
        return Number.isInteger(num) ? String(num) : String(Number(num.toFixed(2)));
    }

    setMode(mode) {
        this.state.mode = mode;
    }

    toggleItem(item) {
        item.selected = !item.selected;
        if (item.selected && (!item.cancelQty || item.cancelQty <= 0)) {
            item.cancelQty = item.qty;
        }
    }

    toggleSelectAll() {
        const selectAll = !this.allItemsSelected;
        for (const item of this.state.items) {
            item.selected = selectAll;
            if (selectAll) {
                item.cancelQty = item.qty;
            }
        }
    }

    decreaseCancelQty(item) {
        if (!item.selected) {
            item.selected = true;
        }
        if (item.cancelQty > 1) {
            item.cancelQty = Math.max(1, item.cancelQty - 1);
        }
    }

    increaseCancelQty(item) {
        if (!item.selected) {
            item.selected = true;
        }
        if (item.cancelQty < item.qty) {
            item.cancelQty = Math.min(item.qty, item.cancelQty + 1);
        }
    }

    confirmCancelItems() {
        const selected = this.selectedItems;
        if (!selected.length) {
            return;
        }
        this.props.getPayload({
            action: "items",
            reason: (this.state.reason || "").trim(),
            items: selected.map((it) => ({
                line: it.line,
                lineId: it.lineId,
                lineUuid: it.uuid,
                cancelQty: it.cancelQty,
            })),
        });
        this.props.close();
    }

    confirmCancelFullOrder() {
        this.props.getPayload({
            action: "full",
            reason: (this.state.reason || "").trim(),
        });
        this.props.close();
    }

    cancelPopup() {
        this.props.close();
    }
}
