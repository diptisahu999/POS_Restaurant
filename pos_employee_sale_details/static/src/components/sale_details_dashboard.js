/** @odoo-module **/

import { Component, onMounted, onWillStart, onWillUnmount, useRef, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { rpc } from "@web/core/network/rpc";
import { loadBundle } from "@web/core/assets";
import { useService } from "@web/core/utils/hooks";
import { user } from "@web/core/user";
import { browser } from "@web/core/browser/browser";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

const DEFAULT_FILTERS = () => ({
    config_id: "",
    date_preset: "this_month",
    date_from: "",
    date_to: "",
    cover_date: "",
    session_id: "",
    order_number: "",
    receipt_number: "",
    customer_name: "",
    employee_filter: "all",
    product_name: "",
    category_id: "",
    floor_id: "",
    table_id: "",
    order_type: "all",
    order_status: "all",
    payment_status: "all",
    payment_method_id: "",
    refund_status: "all",
    search: "",
});

export class SaleDetailsDashboard extends Component {
    static template = "pos_employee_sale_details.SaleDetailsDashboard";
    static props = { ...standardActionServiceProps };

    setup() {
        this.notification = useService("notification");
        this.menuService = useService("menu");
        this.dateChartCanvas = useRef("dateChartCanvas");
        this.breakdownChartCanvas = useRef("breakdownChartCanvas");
        this.dateChart = null;
        this.breakdownChart = null;
        this._searchTimer = null;

        this.datePresets = [
            { key: "today", label: "Today" },
            { key: "yesterday", label: "Yesterday" },
            { key: "this_week", label: "This Week" },
            { key: "this_month", label: "This Month" },
            { key: "last_month", label: "Last Month" },
            { key: "all", label: "All" },
            { key: "custom", label: "Custom Range" },
        ];

        this.allReports = [
            { key: "complete_sales", label: "Complete Sales Report", needsFin: false },
            { key: "cover_analysis", label: "Cover Analysis - YTD", needsFin: false },
            { key: "date_wise", label: "Day Summary / Date-Wise", needsFin: false },
            { key: "order_wise", label: "Order-Wise Detailed", needsFin: false },
            { key: "product_wise", label: "Item Sale Report", needsFin: false },
            { key: "category_wise", label: "Category-Wise Sales", needsFin: false },
            { key: "cashier_wise", label: "Cashierwise Sales & Collection", needsFin: false },
            { key: "payment_method_wise", label: "Cashier Settlement / Payment", needsFin: false },
            { key: "pending_kot_check", label: "Pending KOT & Checks", needsFin: false },
            { key: "nc_summary", label: "NC / Complimentary Summary", needsFin: false },
            { key: "refund_cancellation", label: "Refund & Cancellation", needsFin: false },
            { key: "pos_session", label: "Session Sales Report", needsFin: false },
            { key: "cash_collection", label: "Cash Collection Report", needsFin: true },
        ];

        this.tableColumns = [
            { key: "order_number", label: "Order #", align: "left" },
            { key: "receipt_number", label: "Receipt #", align: "left" },
            { key: "date_order_iso", label: "Date & Time", align: "left" },
            { key: "config_name", label: "POS Outlet", align: "left" },
            { key: "employee_name", label: "Cashier", align: "left" },
            { key: "customer_name", label: "Customer", align: "left" },
            { key: "table_label", label: "Table #", align: "center" },
            { key: "floor_name", label: "Floor / Area", align: "left" },
            { key: "order_type_label", label: "Order Type", align: "center" },
            { key: "item_count", label: "Items", align: "right" },
            { key: "total_qty", label: "Qty", align: "right" },
            { key: "subtotal", label: "Subtotal", align: "right" },
            { key: "discount", label: "Discount", align: "right" },
            { key: "tax", label: "Tax", align: "right" },
            { key: "total_amount", label: "Total", align: "right" },
            { key: "amount_paid", label: "Paid", align: "right" },
            { key: "payment_methods_label", label: "Payment Method", align: "left" },
            { key: "status_label", label: "Status", align: "center" },
        ];

        this.state = useState({
            hasAccess: false,
            loading: true,
            showFilters: false,
            showSessionCashTable: false,
            chartTab: "payment",
            selectedReport: "complete_sales",
            filters: DEFAULT_FILTERS(),
            sortBy: "date_order_iso",
            sortDir: "desc",
            pagination: { page: 1, page_size: 25, total_count: 0, total_pages: 1 },
            options: {
                can_view_all_employees: true,
                can_view_financial_details: true,
                is_restricted_own_only: false,
                current_user_name: "",
                today_date: "",
                currency: { symbol: "₹", position: "before", digits: 2 },
                outlets: [],
                sessions: [],
                floors: [],
                tables: [],
                categories: [],
                payment_methods: [],
                order_types: [],
                employees: [],
            },
            summary: {},
            outletSummary: [],
            moneyFlow: null,
            hasFinancialAccess: false,
            charts: { date_series: [], outlet_series: [], payment_series: [], order_type_series: [], category_series: [] },
            orders: [],
            dateWiseRows: [],
            coverAnalysis: { for_date: "", for_date_display: "", rows: [], totals: {} },
            pendingKotsChecks: [],
            cashierSummary: [],
            resettlements: [],
            ncOrders: [],
            cancelledOrders: [],
            cancelledItems: [],
            itemSales: [],
            categorySales: [],
            sessionSales: [],
            paymentMethodsReport: [],
            orderDetail: null,
            orderDetailLoading: false,
        });

        onWillStart(async () => {
            try {
                const allowed = await user.hasGroup(
                    "pos_employee_sale_details.group_pos_sale_details_access"
                );
                if (!allowed) {
                    this.state.hasAccess = false;
                    return;
                }
                await loadBundle("web.chartjs_lib");
                const opts = await rpc("/sale_details/filter_options", {});
                this.state.options = opts;
                this.state.hasAccess = true;
            } catch {
                this.state.hasAccess = false;
            }
        });

        onMounted(async () => {
            if (!this.state.hasAccess) {
                this._redirectToAllowedApp();
                return;
            }
            await this.loadDashboard();
        });

        onWillUnmount(() => {
            if (this._searchTimer) {
                clearTimeout(this._searchTimer);
            }
            this._destroyCharts();
        });
    }

    _redirectToAllowedApp() {
        browser.sessionStorage.removeItem("menu_id");
        const apps =
            typeof this.menuService.getApps === "function"
                ? this.menuService.getApps()
                : (this.menuService.getMenu("root")?.children || []);
        const targetApp =
            apps.find(
                (m) =>
                    m?.xmlid === "point_of_sale.menu_point_root" ||
                    m?.actionPath === "point-of-sale"
            ) || apps[0];
        if (targetApp) {
            return this.menuService.selectMenu(targetApp);
        }
        this.env.bus.trigger("WEBCLIENT:LOAD_DEFAULT_APP");
    }

    get availableReports() {
        return this.allReports.filter((r) => !r.needsFin || this.state.hasFinancialAccess);
    }

    get ncTotalAmount() {
        return (this.state.ncOrders || []).reduce((acc, row) => acc + Number(row.nc_amount || 0), 0);
    }

    get filteredSessions() {
        const cid = this.state.filters.config_id;
        if (!cid) {
            return this.state.options.sessions || [];
        }
        return (this.state.options.sessions || []).filter((s) => String(s.config_id) === String(cid));
    }

    get filteredTables() {
        const fid = this.state.filters.floor_id;
        if (!fid) {
            return this.state.options.tables || [];
        }
        return (this.state.options.tables || []).filter((t) => String(t.floor_id) === String(fid));
    }

    get hasNonDefaultFilters() {
        const f = this.state.filters;
        return Boolean(
            f.config_id ||
                f.date_preset !== "this_month" ||
                f.session_id ||
                f.order_number ||
                f.receipt_number ||
                f.customer_name ||
                (f.employee_filter && f.employee_filter !== "all") ||
                f.product_name ||
                f.category_id ||
                f.floor_id ||
                f.table_id ||
                f.order_type !== "all" ||
                f.order_status !== "all" ||
                f.payment_status !== "all" ||
                f.payment_method_id ||
                f.refund_status !== "all" ||
                f.search
        );
    }

    get activeFilterChips() {
        const f = this.state.filters;
        const chips = [];
        const findName = (arr, id) => {
            const m = (arr || []).find((x) => String(x.id) === String(id));
            return m ? m.name : id;
        };

        if (f.config_id) {
            chips.push({ key: "config_id", label: "Outlet", display: findName(this.state.options.outlets, f.config_id) });
        }
        if (f.date_preset !== "this_month") {
            const lbl = this.datePresets.find((d) => d.key === f.date_preset)?.label || f.date_preset;
            const customSuffix =
                f.date_preset === "custom" && (f.date_from || f.date_to)
                    ? ` (${f.date_from || "..."} to ${f.date_to || "..."})`
                    : "";
            chips.push({ key: "date_preset", label: "Period", display: lbl + customSuffix });
        }
        if (f.session_id) {
            chips.push({ key: "session_id", label: "Session", display: findName(this.state.options.sessions, f.session_id) });
        }
        if (f.order_number) {
            chips.push({ key: "order_number", label: "Order #", display: f.order_number });
        }
        if (f.receipt_number) {
            chips.push({ key: "receipt_number", label: "Receipt #", display: f.receipt_number });
        }
        if (f.customer_name) {
            chips.push({ key: "customer_name", label: "Customer", display: f.customer_name });
        }
        if (f.employee_filter && f.employee_filter !== "all" && this.state.options.can_view_all_employees) {
            const emp = (this.state.options.employees || []).find((e) => e.value === f.employee_filter);
            chips.push({ key: "employee_filter", label: "Cashier", display: emp ? emp.label : f.employee_filter });
        }
        if (f.product_name) {
            chips.push({ key: "product_name", label: "Product", display: f.product_name });
        }
        if (f.category_id) {
            chips.push({ key: "category_id", label: "Category", display: findName(this.state.options.categories, f.category_id) });
        }
        if (f.floor_id) {
            chips.push({ key: "floor_id", label: "Floor", display: findName(this.state.options.floors, f.floor_id) });
        }
        if (f.table_id) {
            chips.push({ key: "table_id", label: "Table", display: findName(this.state.options.tables, f.table_id) });
        }
        if (f.order_type && f.order_type !== "all") {
            const ot = (this.state.options.order_types || []).find((o) => o.value === f.order_type);
            chips.push({ key: "order_type", label: "Type", display: ot ? ot.label : f.order_type });
        }
        if (f.order_status && f.order_status !== "all") {
            chips.push({ key: "order_status", label: "Status", display: f.order_status });
        }
        if (f.payment_status && f.payment_status !== "all") {
            chips.push({ key: "payment_status", label: "Pay Status", display: f.payment_status });
        }
        if (f.payment_method_id) {
            chips.push({ key: "payment_method_id", label: "Method", display: findName(this.state.options.payment_methods, f.payment_method_id) });
        }
        if (f.refund_status && f.refund_status !== "all") {
            chips.push({ key: "refund_status", label: "Refund", display: f.refund_status });
        }
        if (f.search) {
            chips.push({ key: "search", label: "Search", display: f.search });
        }
        return chips;
    }

    isSelected(currentVal, optionId) {
        return currentVal !== undefined && currentVal !== null && currentVal !== "" && String(currentVal) === String(optionId);
    }

    fmtCur(val) {
        const num = Number(val || 0);
        const cur = this.state.options.currency || { symbol: "₹", position: "before", digits: 2 };
        const absFormatted = Math.abs(num).toLocaleString("en-IN", {
            minimumFractionDigits: cur.digits ?? 2,
            maximumFractionDigits: cur.digits ?? 2,
        });
        const sign = num < 0 ? "-" : "";
        return cur.position === "after" ? `${sign}${absFormatted} ${cur.symbol}` : `${sign}${cur.symbol}${absFormatted}`;
    }

    fmtInt(val) {
        const num = Number(val || 0);
        return Number.isInteger(num) ? num.toLocaleString("en-IN") : num.toLocaleString("en-IN", { maximumFractionDigits: 2 });
    }

    selectReportView(reportKey) {
        this.state.selectedReport = reportKey;
        if (reportKey === "complete_sales") {
            setTimeout(() => this._renderCharts(), 40);
        }
    }

    toggleFiltersPanel() {
        this.state.showFilters = !this.state.showFilters;
    }

    async toggleOutletRow(configId) {
        const nextVal = this.isSelected(this.state.filters.config_id, configId) ? "" : String(configId);
        await this.onFilterChange("config_id", nextVal);
    }

    async selectDatePreset(presetKey) {
        this.state.filters.date_preset = presetKey;
        this.state.pagination.page = 1;
        if (presetKey === "custom") {
            const today = this.state.options.today_date || new Date().toISOString().slice(0, 10);
            if (!this.state.filters.date_from) {
                this.state.filters.date_from = today;
            }
            if (!this.state.filters.date_to) {
                this.state.filters.date_to = today;
            }
        }
        await this.loadDashboard();
    }

    onSearchInput(ev) {
        this.state.filters.search = ev.target.value;
        this.state.pagination.page = 1;
        if (this._searchTimer) {
            clearTimeout(this._searchTimer);
        }
        this._searchTimer = setTimeout(() => this.loadDashboard(), 300);
    }

    async onFilterChange(key, value) {
        this.state.filters[key] = value;
        if (key === "floor_id") {
            this.state.filters.table_id = "";
        }
        if (key === "config_id") {
            this.state.filters.session_id = "";
        }
        this.state.pagination.page = 1;
        await this.loadDashboard();
    }

    async removeFilterChip(key) {
        const defaults = DEFAULT_FILTERS();
        this.state.filters[key] = defaults[key];
        if (key === "date_preset") {
            this.state.filters.date_from = "";
            this.state.filters.date_to = "";
        }
        this.state.pagination.page = 1;
        await this.loadDashboard();
    }

    async clearAllFilters() {
        this.state.filters = DEFAULT_FILTERS();
        this.state.pagination.page = 1;
        await this.loadDashboard();
    }

    async sortBy(colKey) {
        if (this.state.sortBy === colKey) {
            this.state.sortDir = this.state.sortDir === "asc" ? "desc" : "asc";
        } else {
            this.state.sortBy = colKey;
            this.state.sortDir = "desc";
        }
        await this.loadDashboard();
    }

    async goToPage(p) {
        this.state.pagination.page = p;
        await this.loadDashboard();
    }

    async changePageSize(sz) {
        this.state.pagination.page_size = Number(sz) || 25;
        this.state.pagination.page = 1;
        await this.loadDashboard();
    }

    async loadDashboard() {
        this.state.loading = true;
        try {
            const data = await rpc("/sale_details/dashboard_data", {
                filters: { ...this.state.filters },
                page: this.state.pagination.page,
                page_size: this.state.pagination.page_size,
                sort_by: this.state.sortBy,
                sort_dir: this.state.sortDir,
            });
            this.state.summary = data.summary || {};
            this.state.outletSummary = data.outlet_summary || [];
            this.state.moneyFlow = data.money_flow || null;
            this.state.hasFinancialAccess = Boolean(data.has_financial_access);
            this.state.charts = data.charts || { date_series: [], outlet_series: [], payment_series: [], order_type_series: [], category_series: [] };
            this.state.orders = data.orders || [];
            this.state.pagination = data.pagination || this.state.pagination;
            this.state.dateWiseRows = data.date_wise_rows || [];
            this.state.coverAnalysis = data.cover_analysis || { for_date: "", for_date_display: "", rows: [], totals: {} };
            this.state.pendingKotsChecks = data.pending_kots_checks || [];
            this.state.cashierSummary = data.cashier_summary || [];
            this.state.resettlements = data.resettlements || [];
            this.state.ncOrders = data.nc_orders || [];
            this.state.cancelledOrders = data.cancelled_orders || [];
            this.state.cancelledItems = data.cancelled_items || [];
            this.state.itemSales = data.item_sales || [];
            this.state.categorySales = data.category_sales || [];
            this.state.sessionSales = data.session_sales || [];
            this.state.paymentMethodsReport = data.payment_methods_report || [];
        } catch {
            this.notification.add("Failed to load Sale Details data.", { type: "danger" });
        } finally {
            this.state.loading = false;
            if (this.state.selectedReport === "complete_sales") {
                setTimeout(() => this._renderCharts(), 40);
            }
        }
    }

    async openOrderDetails(orderId) {
        this.state.orderDetailLoading = true;
        this.state.orderDetail = null;
        try {
            const res = await rpc("/sale_details/order_details", { order_id: orderId });
            if (res.error) {
                this.notification.add(res.error, { type: "danger" });
                this.state.orderDetailLoading = false;
                return;
            }
            this.state.orderDetail = res;
        } catch {
            this.notification.add("Could not load order details.", { type: "danger" });
        } finally {
            this.state.orderDetailLoading = false;
        }
    }

    closeOrderDetails() {
        this.state.orderDetail = null;
        this.state.orderDetailLoading = false;
    }

    downloadReport(format) {
        const filtersJson = encodeURIComponent(JSON.stringify(this.state.filters));
        const reportType = encodeURIComponent(this.state.selectedReport);
        const url = `/sale_details/export/${format}?report_type=${reportType}&filters=${filtersJson}`;
        window.open(url, "_blank");
    }

    switchChartTab(tab) {
        this.state.chartTab = tab;
        this._renderBreakdownChart();
    }

    _destroyCharts() {
        if (this.dateChart) {
            this.dateChart.destroy();
            this.dateChart = null;
        }
        if (this.breakdownChart) {
            this.breakdownChart.destroy();
            this.breakdownChart = null;
        }
    }

    _renderCharts() {
        if (typeof window.Chart === "undefined") {
            return;
        }
        this._renderDateChart();
        this._renderBreakdownChart();
    }

    _renderDateChart() {
        if (!this.dateChartCanvas.el) {
            return;
        }
        if (this.dateChart) {
            this.dateChart.destroy();
        }
        const series = this.state.charts.date_series || [];
        const labels = series.map((s) => s.date);
        const ctx = this.dateChartCanvas.el.getContext("2d");
        this.dateChart = new window.Chart(ctx, {
            type: "bar",
            data: {
                labels,
                datasets: [
                    {
                        label: "Net Sales",
                        data: series.map((s) => s.net_sales),
                        backgroundColor: "rgba(93, 141, 168, 0.85)",
                    },
                    {
                        label: "Payments Collected",
                        data: series.map((s) => s.payments_collected),
                        backgroundColor: "rgba(40, 167, 69, 0.80)",
                    },
                    {
                        label: "Refunds",
                        data: series.map((s) => s.refunds),
                        backgroundColor: "rgba(220, 53, 69, 0.80)",
                    },
                ],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: { legend: { position: "bottom" } },
                scales: { y: { beginAtZero: true } },
            },
        });
    }

    _renderBreakdownChart() {
        if (!this.breakdownChartCanvas.el || typeof window.Chart === "undefined") {
            return;
        }
        if (this.breakdownChart) {
            this.breakdownChart.destroy();
        }
        let raw = [];
        if (this.state.chartTab === "payment") {
            raw = (this.state.charts.payment_series || []).filter((x) => Math.abs(x.value) > 0.001);
        } else if (this.state.chartTab === "outlet") {
            raw = (this.state.charts.outlet_series || []).filter((x) => Math.abs(x.value) > 0.001);
        } else if (this.state.chartTab === "order_type") {
            raw = (this.state.charts.order_type_series || []).filter((x) => Math.abs(x.value) > 0.001);
        } else {
            raw = (this.state.charts.category_series || []).filter((x) => Math.abs(x.value) > 0.001);
        }

        const palette = ["#5D8DA8", "#243742", "#28A745", "#17A2B8", "#FFAC00", "#DC3545", "#6c757d", "#714B67"];
        const ctx = this.breakdownChartCanvas.el.getContext("2d");
        this.breakdownChart = new window.Chart(ctx, {
            type: "doughnut",
            data: {
                labels: raw.length ? raw.map((r) => r.label) : ["No Data"],
                datasets: [
                    {
                        data: raw.length ? raw.map((r) => Math.max(0, r.value)) : [1],
                        backgroundColor: raw.length ? raw.map((_, i) => palette[i % palette.length]) : ["#e2e8f0"],
                        borderWidth: 2,
                    },
                ],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                cutout: "60%",
                plugins: { legend: { position: "bottom" } },
            },
        });
    }
}

registry.category("actions").add("pos_employee_sale_details.dashboard", SaleDetailsDashboard);
