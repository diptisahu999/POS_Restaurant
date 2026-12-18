# -*- coding: utf-8 -*-
import logging
from odoo import http
from odoo.exceptions import ValidationError
from odoo.http import request
from .api_base import CORS_HEADERS, json_response, cors_preflight_response

_logger = logging.getLogger(__name__)


class InRoomDiningApiController(http.Controller):

    # --------------------------------------------------------------------------
    # CORS PREFLIGHT (OPTIONS)
    # --------------------------------------------------------------------------
    @http.route([
        '/api/v1/ird',
        '/api/v1/ird/<path:subpath>'
    ], type='http', auth='public', methods=['OPTIONS'], csrf=False)
    def ird_options(self, subpath=None, **kw):
        return cors_preflight_response()

    # --------------------------------------------------------------------------
    # DEBUG ENDPOINT: DIAGNOSE POS OUTLET & PRODUCTS
    # --------------------------------------------------------------------------
    @http.route('/api/v1/ird/debug-pos', type='http', auth='public', methods=['GET'], csrf=False)
    def ird_debug_pos(self, **kw):
        """Diagnose why products do or do not show up in POS UI."""
        config = request.env['pos.config'].sudo().browse(4)
        if not config.exists():
            config = request.env['pos.order'].sudo()._get_ird_pos_config()

        config_data = {
            'id': config.id,
            'name': config.name,
            'company_id': config.company_id.id if config.company_id else False,
            'company_name': config.company_id.name if config.company_id else '',
            'limit_categories': getattr(config, 'limit_categories', False),
            'iface_available_categ_ids': [{'id': c.id, 'name': c.name} for c in config.iface_available_categ_ids] if hasattr(config, 'iface_available_categ_ids') else [],
        }

        # Search for products matching 'ird' or 'ddl'
        templates = request.env['product.template'].sudo().search([
            '|', '|',
            ('name', 'ilike', 'ird'),
            ('name', 'ilike', 'ddl'),
            ('name', 'ilike', 'item')
        ])

        products_info = []
        for tmpl in templates:
            products_info.append({
                'id': tmpl.id,
                'name': tmpl.name,
                'available_in_pos': tmpl.available_in_pos,
                'sale_ok': tmpl.sale_ok,
                'active': tmpl.active,
                'company_id': tmpl.company_id.id if tmpl.company_id else False,
                'is_one_time': getattr(tmpl, 'is_one_time', False),
                'pos_categories': [{'id': c.id, 'name': c.name} for c in tmpl.pos_categ_ids],
                'allowed_pos_outlets': [{'id': c.id, 'name': c.name} for c in tmpl.pos_config_ids] if hasattr(tmpl, 'pos_config_ids') else [],
            })

        # Test what _load_pos_data_domain returns for product.template
        pos_data_domain = []
        loaded_count = 0
        try:
            pos_data_domain = request.env['product.template'].sudo()._load_pos_data_domain({}, config)
            loaded_count = request.env['product.template'].sudo().search_count(pos_data_domain)
        except Exception as e:
            pos_data_domain = str(e)

        return json_response(data={
            'pos_config': config_data,
            'test_products': products_info,
            'pos_template_domain': str(pos_data_domain),
            'pos_loaded_templates_count': loaded_count,
        })

    # --------------------------------------------------------------------------
    # 1. HOTEL / OUTLET INFO
    # --------------------------------------------------------------------------
    def _extract_outlet_filter(self, kw):
        """Extract optional pos_outlet_name and numeric pos_config_id from query params."""
        outlet_name = (
            kw.get('pos_outlet_name')
            or kw.get('restaurant_name')
            or kw.get('resturant_name')
            or ''
        ).strip()
        raw_config_id = kw.get('pos_config_id') or kw.get('config_id')
        config_id = None
        if raw_config_id not in (None, '', False):
            try:
                config_id = int(raw_config_id)
            except (TypeError, ValueError):
                raise ValidationError("Invalid 'pos_config_id'. Must be numeric.")
        return outlet_name, config_id

    def _resolve_outlet_config(self, kw):
        """Resolve POS config by optional pos_outlet_name/pos_config_id query params, or default IRD outlet."""
        outlet_name, config_id = self._extract_outlet_filter(kw)
        if outlet_name or config_id is not None:
            return request.env['food.order.payment'].sudo()._resolve_config_by_name_or_id(
                restaurant_name=outlet_name or None,
                config_id=config_id,
                strict=True,
            )
        return request.env['pos.order'].sudo()._get_ird_pos_config()

    def _serialize_pos_outlet(self, cfg, default_config=None):
        cfg_company = cfg.company_id or request.env.company
        cfg_currency = cfg_company.currency_id
        return {
            'id': cfg.id,
            'pos_config_id': cfg.id,
            'name': cfg.name,
            'pos_outlet_name': cfg.name,
            'company_id': cfg_company.id if cfg_company else False,
            'company_name': cfg_company.name if cfg_company else '',
            'currency_code': cfg_currency.name,
            'currency_symbol': cfg_currency.symbol,
            'is_default_ird': bool(default_config and cfg.id == default_config.id),
        }

    @http.route('/api/v1/ird/info', type='http', auth='public', methods=['GET'], csrf=False)
    def ird_info(self, **kw):
        try:
            outlet_name, config_id = self._extract_outlet_filter(kw)
            default_config = request.env['pos.order'].sudo()._get_ird_pos_config()
            if outlet_name or config_id is not None:
                config = self._resolve_outlet_config(kw)
                outlets = config
            else:
                config = default_config
                outlets = request.env['pos.config'].sudo().search([], order='id asc')
        except ValidationError as e:
            return json_response(error=str(e), status=400)

        company = config.company_id if config else request.env.company
        currency = company.currency_id

        data = {
            'hotel_name': company.name,
            'total_outlets': len(outlets),
            'pos_outlets': [self._serialize_pos_outlet(cfg, default_config=default_config) for cfg in outlets],
            'currency_code': currency.name,
            'currency_symbol': currency.symbol,
            'api_version': '1.0.0',
            'status': 'online',
        }
        return json_response(data=data, message="In-Room Dining API is online")

    # --------------------------------------------------------------------------
    # HELPERS: IN-ROOM DINING OUTLET DOMAIN & SERIALIZATION
    # --------------------------------------------------------------------------
    def _get_ird_product_domain(self, config):
        """Builds domain to match products allowed in the target POS outlet."""
        domain = [
            ('available_in_pos', '=', True),
            ('sale_ok', '=', True),
            ('active', '=', True),
            '|', ('default_code', '=', False), ('default_code', '!=', 'API_FOOD_ITEM'),
        ]
        # Exclude one-time bill products from custom_pos
        if 'is_one_time' in request.env['product.template']._fields:
            domain.append(('is_one_time', '=', False))

        if config and 'pos_config_ids' in request.env['product.template']._fields:
            # Outlet restriction from custom_pos (pos_config_ids)
            domain.append('|')
            domain.append(('pos_config_ids', '=', False))
            domain.append(('pos_config_ids', 'in', [config.id]))

        return domain

    def _is_local_host(self, host_or_url):
        val = (host_or_url or '').strip().lower()
        for prefix in ('http://', 'https://'):
            if val.startswith(prefix):
                val = val[len(prefix):]
        hostname = val.split('/', 1)[0].split(':', 1)[0]
        return not hostname or hostname in ('localhost', '127.0.0.1', '0.0.0.0')

    def _get_public_base_url(self):
        """Return live public base URL (setting -> proxy headers -> Host -> web.base.url)."""
        IrConfig = request.env['ir.config_parameter'].sudo()
        configured = (IrConfig.get_param('project_api.ird_public_base_url') or '').strip().rstrip('/')
        if configured:
            return configured

        headers = request.httprequest.headers
        fwd_host = (headers.get('X-Forwarded-Host') or '').split(',')[0].strip()
        host = fwd_host or (headers.get('Host') or '').split(',')[0].strip()
        fwd_proto = (headers.get('X-Forwarded-Proto') or '').split(',')[0].strip().lower()
        if not fwd_proto and (headers.get('X-Forwarded-Ssl') or '').strip().lower() == 'on':
            fwd_proto = 'https'

        if host and not self._is_local_host(host):
            scheme = fwd_proto if fwd_proto in ('http', 'https') else 'https'
            return f"{scheme}://{host}".rstrip('/')

        base_param = (IrConfig.get_param('web.base.url') or '').strip().rstrip('/')
        if base_param and not self._is_local_host(base_param):
            return base_param

        return request.httprequest.host_url.rstrip('/')

    def _serialize_product(self, tmpl, base_url, company, currency):
        variant = tmpl.product_variant_ids[:1]
        if not variant:
            return None

        taxes = tmpl.taxes_id.filtered(lambda t: not t.company_id or t.company_id == company)
        pos_cat = tmpl.pos_categ_ids[:1]

        # In Odoo 19, catalog price is list_price on template, and lst_price on product.product variant
        unit_price = float(getattr(variant, 'lst_price', None) or getattr(tmpl, 'list_price', 0.0) or 0.0)
        tax_res = taxes.compute_all(unit_price, currency, 1.0, product=variant)
        price_excl_gst = round(float(tax_res['total_excluded']), 2)
        price_incl_gst = round(float(tax_res['total_included']), 2)
        gst_amount = round(price_incl_gst - price_excl_gst, 2)
        gst_rate = round(sum(t.amount for t in taxes if t.amount_type == 'percent'), 2)

        tax_data = [{
            'id': t.id,
            'name': t.name,
            'amount': t.amount,
            'price_include': bool(getattr(t, 'price_include', False)),
        } for t in taxes]

        return {
            'id': variant.id,                     # product.product ID used for placing order
            'template_id': tmpl.id,
            'name': tmpl.name,
            'display_name': variant.display_name or tmpl.name,
            'price': round(unit_price, 2),
            'price_excl_gst': price_excl_gst,
            'price_incl_gst': price_incl_gst,
            'gst_rate': gst_rate,
            'gst_amount': gst_amount,
            'currency_code': currency.name,
            'currency_symbol': currency.symbol,
            'pos_category_id': pos_cat.id if pos_cat else None,
            'pos_category_name': pos_cat.name if pos_cat else 'General',
            'description': tmpl.description_sale or tmpl.description or '',
            'uom_name': tmpl.uom_id.name if tmpl.uom_id else 'Units',
            'image_url': f"{base_url}/api/v1/ird/image/product/{tmpl.id}/image_256",
            'image_large_url': f"{base_url}/api/v1/ird/image/product/{tmpl.id}/image_512",
            'taxes': tax_data,
            'is_available': True,
        }

    # --------------------------------------------------------------------------
    # 2. MENU CATEGORIES (ONLY CATEGORIES AVAILABLE IN TARGET POS OUTLET)
    # --------------------------------------------------------------------------
    @http.route('/api/v1/ird/categories', type='http', auth='public', methods=['GET'], csrf=False)
    def ird_categories(self, **kw):
        """
        Returns categories that have available products in the target POS outlet.
        """
        try:
            config = self._resolve_outlet_config(kw)
            domain = self._get_ird_product_domain(config)

            # Find products active in the target POS outlet
            ird_templates = request.env['product.template'].sudo().search(domain)
            active_cat_ids = set()
            for tmpl in ird_templates:
                for cat in tmpl.pos_categ_ids:
                    active_cat_ids.add(cat.id)

            base_url = self._get_public_base_url()
            cat_list = []

            if active_cat_ids:
                categories = request.env['pos.category'].sudo().search([
                    ('id', 'in', list(active_cat_ids))
                ], order='sequence asc, name asc')

                for cat in categories:
                    prod_count = len([t for t in ird_templates if cat.id in t.pos_categ_ids.ids])
                    cat_list.append({
                        'id': cat.id,
                        'name': cat.name,
                        'parent_id': cat.parent_id.id if cat.parent_id else None,
                        'parent_name': cat.parent_id.name if cat.parent_id else None,
                        'sequence': cat.sequence,
                        'image_url': f"{base_url}/api/v1/ird/image/category/{cat.id}/image_128" if cat.has_image else None,
                        'products_count': prod_count,
                    })

            return json_response(
                data=cat_list,
                message="In-Room Dining categories fetched successfully"
            )
        except ValidationError as e:
            return json_response(error=str(e), status=400)
        except Exception as e:
            _logger.exception("Error in ird_categories: %s", e)
            return json_response(error=f"Error fetching categories: {str(e)}", status=500)

    # --------------------------------------------------------------------------
    # 3. FULL MENU PAGE (CATEGORIES + PRODUCTS FOR TARGET POS OUTLET)
    # --------------------------------------------------------------------------
    @http.route('/api/v1/ird/menu', type='http', auth='public', methods=['GET'], csrf=False)
    def ird_full_menu(self, **kw):
        """
        Complete Menu Page API:
        Returns all categories with their products nested inside,
        plus a flat all_products list. Filtered to the target POS outlet.
        """
        try:
            config = self._resolve_outlet_config(kw)
            config_id = config.id if config else False
            company = config.company_id if config else request.env.company
            currency = company.currency_id
            base_url = self._get_public_base_url()

            domain = self._get_ird_product_domain(config)
            templates = request.env['product.template'].sudo().search(domain, order='sequence asc, name asc')

            all_products = []
            products_by_category = {}

            for tmpl in templates:
                p_data = self._serialize_product(tmpl, base_url, company, currency)
                if not p_data:
                    continue
                all_products.append(p_data)

                cat_id = p_data['pos_category_id'] or 0
                if cat_id not in products_by_category:
                    products_by_category[cat_id] = []
                products_by_category[cat_id].append(p_data)

            # Get categories that have products in the target POS outlet
            category_ids = [cid for cid in products_by_category.keys() if cid != 0]
            categories_data = []

            if category_ids:
                categories = request.env['pos.category'].sudo().search([
                    ('id', 'in', category_ids)
                ], order='sequence asc, name asc')

                for cat in categories:
                    cat_products = products_by_category.get(cat.id, [])
                    categories_data.append({
                        'id': cat.id,
                        'name': cat.name,
                        'parent_id': cat.parent_id.id if cat.parent_id else None,
                        'parent_name': cat.parent_id.name if cat.parent_id else None,
                        'sequence': cat.sequence,
                        'image_url': f"{base_url}/api/v1/ird/image/category/{cat.id}/image_128" if cat.has_image else None,
                        'products_count': len(cat_products),
                        'products': cat_products,
                    })

            # Items without explicit POS category
            uncategorized = products_by_category.get(0, [])
            if uncategorized:
                categories_data.append({
                    'id': None,
                    'name': 'Other / General',
                    'parent_id': None,
                    'parent_name': None,
                    'sequence': 9999,
                    'image_url': None,
                    'products_count': len(uncategorized),
                    'products': uncategorized,
                })

            return json_response(
                data={
                    'outlet': {
                        'hotel_name': company.name,
                        'pos_outlet_name': config.name if config else 'In Room Dining',
                        'pos_config_id': config_id,
                        'currency_code': currency.name,
                        'currency_symbol': currency.symbol,
                    },
                    'total_products': len(all_products),
                    'total_categories': len(categories_data),
                    'categories': categories_data,
                    'all_products': all_products,
                },
                message="Full In-Room Dining menu fetched successfully"
            )
        except ValidationError as e:
            return json_response(error=str(e), status=400)
        except Exception as e:
            _logger.exception("Error in ird_full_menu: %s", e)
            return json_response(error=f"Error fetching full menu: {str(e)}", status=500)

    # --------------------------------------------------------------------------
    # 4. MENU PRODUCTS (SEARCH / PAGINATED LIST)
    # --------------------------------------------------------------------------
    @http.route('/api/v1/ird/products', type='http', auth='public', methods=['GET'], csrf=False)
    def ird_products(self, **kw):
        """
        Lists products available in the target POS outlet with search & pagination options:
        - ?pos_outlet_name=In Room Dining (optional outlet filter)
        - ?search=keyword or ?name=keyword (filter by name)
        - ?limit=0 (return all products without limit)
        """
        try:
            config = self._resolve_outlet_config(kw)
            domain = self._get_ird_product_domain(config)

            # Search by name / keyword
            search_kw = kw.get('name') or kw.get('search')
            if search_kw and str(search_kw).strip():
                domain.append(('name', 'ilike', str(search_kw).strip()))

            limit_kw = kw.get('limit')
            if limit_kw in ['0', 'all', 'none', 'false']:
                limit = None
            elif limit_kw:
                try:
                    limit = min(max(int(limit_kw), 1), 1000)
                except ValueError:
                    limit = 100
            else:
                limit = 100

            offset = max(int(kw.get('offset', 0)), 0)

            templates = request.env['product.template'].sudo().search(domain, limit=limit, offset=offset, order='sequence asc, name asc')
            total_count = request.env['product.template'].sudo().search_count(domain)

            base_url = self._get_public_base_url()
            company = config.company_id if config else request.env.company
            currency = company.currency_id

            products_list = []
            for tmpl in templates:
                p_data = self._serialize_product(tmpl, base_url, company, currency)
                if p_data:
                    products_list.append(p_data)

            return json_response(
                data={
                    'pos_outlet_name': config.name if config else 'In Room Dining',
                    'total_count': total_count,
                    'count': len(products_list),
                    'limit': limit,
                    'offset': offset,
                    'products': products_list
                },
                message="Products fetched successfully"
            )
        except ValidationError as e:
            return json_response(error=str(e), status=400)
        except Exception as e:
            _logger.exception("Error in ird_products: %s", e)
            return json_response(error=f"Error fetching products: {str(e)}", status=500)

    # --------------------------------------------------------------------------
    # 5. PUBLIC PRODUCT & CATEGORY IMAGE ENDPOINTS
    # --------------------------------------------------------------------------
    def _serve_public_image(self, record, field_name):
        stream = request.env['ir.binary'].sudo()._get_image_stream_from(record, field_name)
        response = stream.get_response()
        for key, val in CORS_HEADERS.items():
            response.headers[key] = val
        return response

    @http.route([
        '/api/v1/ird/image/product/<int:tmpl_id>',
        '/api/v1/ird/image/product/<int:tmpl_id>/<string:field>',
    ], type='http', auth='public', methods=['GET'], csrf=False, readonly=True, save_session=False)
    def ird_product_image(self, tmpl_id, field='image_256', **kw):
        allowed_fields = ('image_128', 'image_256', 'image_512', 'image_1024', 'image_1920')
        if field not in allowed_fields:
            field = 'image_256'
        tmpl = request.env['product.template'].sudo().browse(tmpl_id)
        if not tmpl.exists() or not tmpl.available_in_pos or not tmpl.sale_ok or not tmpl.active:
            return request.not_found()
        return self._serve_public_image(tmpl, field)

    @http.route([
        '/api/v1/ird/image/category/<int:categ_id>',
        '/api/v1/ird/image/category/<int:categ_id>/<string:field>',
    ], type='http', auth='public', methods=['GET'], csrf=False, readonly=True, save_session=False)
    def ird_category_image(self, categ_id, field='image_128', **kw):
        allowed_fields = ('image_128', 'image_256', 'image_512')
        if field not in allowed_fields:
            field = 'image_128'
        cat = request.env['pos.category'].sudo().browse(categ_id)
        if not cat.exists():
            return request.not_found()
        return self._serve_public_image(cat, field)
