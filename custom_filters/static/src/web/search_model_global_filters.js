/** @odoo-module */

import { patch } from "@web/core/utils/patch";
import { SearchModel } from "@web/search/search_model";

patch(SearchModel.prototype, {
    async createNewFavorite(params) {
        const nextParams = params?.isDefault ? { ...params, isShared: true } : params;
        const prevDefaultIds = nextParams?.isDefault
            ? Object.values(this.searchItems || {})
                  .filter((item) => item?.type === "favorite" && item.isDefault)
                  .map((item) => item.id)
            : [];

        const serverSideId = await super.createNewFavorite(nextParams);

        if (nextParams?.isDefault && prevDefaultIds.length) {
            for (const itemId of prevDefaultIds) {
                if (this.searchItems[itemId]) {
                    this.searchItems[itemId].isDefault = false;
                }
            }
            this._notify();
        }
        return serverSideId;
    },
});
