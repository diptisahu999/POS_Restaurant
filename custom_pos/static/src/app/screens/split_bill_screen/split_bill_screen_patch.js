/** @odoo-module */

import { patch } from "@web/core/utils/patch";
import { SplitBillScreen } from "@pos_restaurant/app/screens/split_bill_screen/split_bill_screen";

function escapeRegExp(str) {
    return str.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

patch(SplitBillScreen.prototype, {
    _getSplitBaseName(order) {
        if (!order) {
            return "";
        }
        if (order.table_id) {
            return order.table_id.table_number.toString();
        }
        if (order.split_base_name) {
            return order.split_base_name;
        }
        return this._getOrderName(order);
    },

    _findRootTableOrder(baseName, excludeUuid) {
        if (!baseName) {
            return null;
        }
        return this.pos.models["pos.order"].find(
            (o) =>
                o.uuid !== excludeUuid &&
                !o.finalized &&
                o.table_id &&
                o.table_id.table_number.toString() === baseName
        );
    },

    _getMaxLocalSplitSuffixIndex(baseName, originalOrder) {
        let maxIdx = Math.max(0, Number(originalOrder?.split_count || 0));
        const rootOrder =
            originalOrder && !originalOrder.table_id
                ? this._findRootTableOrder(baseName, originalOrder.uuid)
                : null;
        if (rootOrder?.split_count && rootOrder.split_count > maxIdx) {
            maxIdx = rootOrder.split_count;
        }

        if (!baseName) {
            return maxIdx;
        }

        const pattern = new RegExp(`^${escapeRegExp(baseName)}([A-Z])$`);
        const originDate = rootOrder?.date_order || originalOrder?.date_order;

        const allOrders = this.pos.models["pos.order"]?.getAll?.() || [];
        for (const order of allOrders) {
            if (order.state === "cancel") {
                continue;
            }
            const orderName = this._getOrderName(order);
            const match = orderName.match(pattern);
            if (!match) {
                continue;
            }

            const isLinkedSplit =
                order.uiState?.splittedOrderUuid === originalOrder?.uuid ||
                originalOrder?.uiState?.splittedOrderUuid === order.uuid;
            const orderTs = order.date_order?.ts ?? order.date_order;
            const originTs = originDate?.ts ?? originDate;
            const isSameSitting =
                !order.finalized ||
                isLinkedSplit ||
                !originTs ||
                !orderTs ||
                orderTs >= originTs;

            if (!isSameSitting) {
                continue;
            }

            const idx = match[1].charCodeAt(0) - 65;
            if (idx >= 1 && idx <= 25 && idx > maxIdx) {
                maxIdx = idx;
            }
        }
        return maxIdx;
    },

    async _resolveNextSplitInfo(originalOrder) {
        const baseName = this._getSplitBaseName(originalOrder);
        let maxIdx = this._getMaxLocalSplitSuffixIndex(baseName, originalOrder);

        try {
            if (!this.pos.data.network.offline) {
                const res = await this.pos.data.call(
                    "pos.order",
                    "get_next_split_name",
                    [],
                    {
                        order_uuid: originalOrder.uuid,
                        config_id: this.pos.config.id,
                        base_name: baseName,
                        local_max_index: maxIdx,
                    }
                );
                if (res?.next_split_count && res.next_split_count - 1 > maxIdx) {
                    maxIdx = res.next_split_count - 1;
                }
            }
        } catch (err) {
            console.warn("Could not query backend split count, using local split history:", err);
        }

        const nextIdx = maxIdx + 1;
        if (nextIdx > 25) {
            throw new Error("You cannot split the order into more than 26 parts!");
        }
        return {
            baseName,
            nextIdx,
            newOrderName: `${baseName}${String.fromCharCode(65 + nextIdx)}`,
        };
    },

    async createSplittedOrder() {
        const curOrderUuid = this.currentOrder.uuid;
        const originalOrder = this.pos.models["pos.order"].find((o) => o.uuid === curOrderUuid);
        if (!originalOrder) {
            return;
        }

        // Guard to prevent multiple simultaneous splits of the same order
        if (originalOrder.uiState.isSplitInProgress) {
            return;
        }
        originalOrder.uiState.isSplitInProgress = true;
        try {
            const { baseName, nextIdx, newOrderName } = await this._resolveNextSplitInfo(
                originalOrder
            );
            const newOrder = await this._createNewSplitOrder(
                originalOrder,
                newOrderName,
                curOrderUuid
            );

            originalOrder.split_count = nextIdx;
            newOrder.split_base_name = baseName;

            const ordersToSync = [originalOrder, newOrder];
            if (!originalOrder.table_id) {
                const rootOrder = this._findRootTableOrder(baseName, originalOrder.uuid);
                if (rootOrder && (rootOrder.split_count || 0) < nextIdx) {
                    rootOrder.split_count = nextIdx;
                    ordersToSync.push(rootOrder);
                }
            }

            await this.pos.syncAllOrders({ orders: ordersToSync });
            originalOrder.customer_count -= 1;
            originalOrder.setScreenData({ name: "ProductScreen" });
            this.pos.selectedOrderUuid = null;
            this.pos.setOrder(newOrder);
            this.back();
        } finally {
            originalOrder.uiState.isSplitInProgress = false;
        }
    },
});
