# -*- coding: utf-8 -*-
import logging
from odoo import http
from odoo.http import request
from odoo.exceptions import ValidationError, UserError
from .api_base import json_response, cors_preflight_response, check_api_key, parse_request_body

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
    @http.route('/api/v1/ird/info', type='http', auth='public', methods=['GET'], csrf=False)
    def ird_info(self, **kw):
        config = request.env['pos.order'].sudo()._get_ird_pos_config()
        company = config.company_id if config else request.env.company
        currency = company.currency_id

        data = {
            'hotel_name': company.name,
            'pos_outlet_name': config.name if config else 'In Room Dining',
            'pos_config_id': config.id if config else False,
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
        """Builds domain to strictly match products available in In-Room Dining POS."""
        domain = [
            ('available_in_pos', '=', True),
            ('sale_ok', '=', True),
            ('active', '=', True),
        ]
        # Exclude one-time bill products from custom_pos
        if 'is_one_time' in request.env['product.template']._fields:
            domain.append(('is_one_time', '=', False))

        if config:
            # Outlet restriction from custom_pos (pos_config_ids)
            if 'pos_config_ids' in request.env['product.template']._fields:
                domain.append('|')
                domain.append(('pos_config_ids', '=', False))
                domain.append(('pos_config_ids', 'in', [config.id]))

            # POS category restriction from point_of_sale (limit_categories)
            if config.limit_categories and config.iface_available_categ_ids:
                allowed_cat_ids = request.env['pos.category'].sudo().search([
                    ('id', 'child_of', config.iface_available_categ_ids.ids)
                ]).ids
                domain.append(('pos_categ_ids', 'in', allowed_cat_ids))

        return domain

    def _is_tmpl_available_in_ird(self, tmpl, config):
        """Checks if a specific product template is permitted in In-Room Dining POS."""
        if not tmpl or not tmpl.exists() or not tmpl.active or not tmpl.sale_ok or not tmpl.available_in_pos:
            return False
        if getattr(tmpl, 'is_one_time', False):
            return False
        if config and 'pos_config_ids' in tmpl._fields:
            if tmpl.pos_config_ids and config.id not in tmpl.pos_config_ids.ids:
                return False
        if config and config.limit_categories and config.iface_available_categ_ids:
            allowed_cat_ids = request.env['pos.category'].sudo().search([
                ('id', 'child_of', config.iface_available_categ_ids.ids)
            ]).ids
            if not any(cat.id in allowed_cat_ids for cat in tmpl.pos_categ_ids):
                return False
        return True

    def _serialize_product(self, tmpl, base_url, company, currency):
        variant = tmpl.product_variant_ids[:1]
        if not variant:
            return None

        taxes = tmpl.taxes_id.filtered(lambda t: not t.company_id or t.company_id == company)
        tax_data = [{'id': t.id, 'name': t.name, 'amount': t.amount} for t in taxes]
        pos_cat = tmpl.pos_categ_ids[:1]

        # In Odoo 19, catalog price is list_price on template, and lst_price on product.product variant
        unit_price = getattr(variant, 'lst_price', None) or getattr(tmpl, 'list_price', 0.0) or 0.0

        return {
            'id': variant.id,                     # product.product ID used for placing order
            'template_id': tmpl.id,
            'name': tmpl.name,
            'display_name': variant.display_name or tmpl.name,
            'price': round(float(unit_price), 2),
            'currency_code': currency.name,
            'currency_symbol': currency.symbol,
            'pos_category_id': pos_cat.id if pos_cat else None,
            'pos_category_name': pos_cat.name if pos_cat else 'General',
            'description': tmpl.description_sale or tmpl.description or '',
            'uom_name': tmpl.uom_id.name if tmpl.uom_id else 'Units',
            'image_url': f"{base_url}/web/image/product.template/{tmpl.id}/image_256",
            'image_large_url': f"{base_url}/web/image/product.template/{tmpl.id}/image_512",
            'taxes': tax_data,
            'is_available': True,
        }

    # --------------------------------------------------------------------------
    # 2. MENU CATEGORIES (ONLY CATEGORIES AVAILABLE IN IN-ROOM DINING POS)
    # --------------------------------------------------------------------------
    @http.route('/api/v1/ird/categories', type='http', auth='public', methods=['GET'], csrf=False)
    def ird_categories(self, **kw):
        """
        Returns only categories that are actively assigned to In-Room Dining
        and have available products in this POS outlet.
        """
        try:
            config = request.env['pos.order'].sudo()._get_ird_pos_config()
            domain = self._get_ird_product_domain(config)

            # Find products active in In-Room Dining
            ird_templates = request.env['product.template'].sudo().search(domain)
            active_cat_ids = set()
            for tmpl in ird_templates:
                for cat in tmpl.pos_categ_ids:
                    active_cat_ids.add(cat.id)

            # Intersect with limit_categories if configured on POS
            if config and config.limit_categories and config.iface_available_categ_ids:
                allowed_cat_ids = request.env['pos.category'].sudo().search([
                    ('id', 'child_of', config.iface_available_categ_ids.ids)
                ]).ids
                active_cat_ids = active_cat_ids.intersection(set(allowed_cat_ids))

            base_url = request.httprequest.host_url.rstrip('/')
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
                        'image_url': f"{base_url}/web/image/pos.category/{cat.id}/image_128" if cat.has_image else None,
                        'products_count': prod_count,
                    })

            return json_response(
                data=cat_list,
                message="In-Room Dining categories fetched successfully"
            )
        except Exception as e:
            _logger.exception("Error in ird_categories: %s", e)
            return json_response(error=f"Error fetching categories: {str(e)}", status=500)

    # --------------------------------------------------------------------------
    # 3. FULL MENU PAGE (CATEGORIES + PRODUCTS STRICTLY FOR IN-ROOM DINING)
    # --------------------------------------------------------------------------
    @http.route('/api/v1/ird/menu', type='http', auth='public', methods=['GET'], csrf=False)
    def ird_full_menu(self, **kw):
        """
        Complete Menu Page API:
        Returns all categories with their products nested inside,
        plus a flat all_products list. Strictly filtered to In-Room Dining outlet.
        """
        try:
            config = request.env['pos.order'].sudo()._get_ird_pos_config()
            config_id = config.id if config else False
            company = config.company_id if config else request.env.company
            currency = company.currency_id
            base_url = request.httprequest.host_url.rstrip('/')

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

            # Get categories that have products in In-Room Dining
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
                        'image_url': f"{base_url}/web/image/pos.category/{cat.id}/image_128" if cat.has_image else None,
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
        except Exception as e:
            _logger.exception("Error in ird_full_menu: %s", e)
            return json_response(error=f"Error fetching full menu: {str(e)}", status=500)

    # --------------------------------------------------------------------------
    # 4. MENU PRODUCTS (FILTERED / SEARCH / PAGINATED LIST)
    # --------------------------------------------------------------------------
    @http.route('/api/v1/ird/products', type='http', auth='public', methods=['GET'], csrf=False)
    def ird_products(self, **kw):
        """
        Lists products available in In-Room Dining with search & filter options:
        - ?category_id=X (filter by category)
        - ?search=keyword or ?name=keyword (filter by name)
        - ?limit=0 (return all products without limit)
        """
        try:
            config = request.env['pos.order'].sudo()._get_ird_pos_config()
            domain = self._get_ird_product_domain(config)

            # Category filter
            category_id = kw.get('category_id')
            if category_id:
                try:
                    domain.append(('pos_categ_ids', 'in', [int(category_id)]))
                except ValueError:
                    pass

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

            base_url = request.httprequest.host_url.rstrip('/')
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
        except Exception as e:
            _logger.exception("Error in ird_products: %s", e)
            return json_response(error=f"Error fetching products: {str(e)}", status=500)

    # --------------------------------------------------------------------------
    # 5. PRODUCT DETAIL BY NAME OR ID (IN-ROOM DINING VERIFIED)
    # --------------------------------------------------------------------------
    @http.route([
        '/api/v1/ird/products/detail',
        '/api/v1/ird/products/<string:identifier>',
    ], type='http', auth='public', methods=['GET'], csrf=False)
    def ird_product_detail(self, identifier=None, **kw):
        """
        Get complete product details by ID or Name:
        - /api/v1/ird/products/258 (Numeric ID)
        - /api/v1/ird/products/Americano (Name)
        - /api/v1/ird/products/detail?name=Americano or ?id=258
        
        Strictly verifies that the product is available in the In-Room Dining outlet.
        """
        try:
            lookup = (identifier or kw.get('name') or kw.get('id') or kw.get('identifier') or '').strip()
            if not lookup:
                return json_response(
                    error="Missing product identifier. Provide ID or Product Name in URL path or query params (?name=... / ?id=...).",
                    status=400
                )

            config = request.env['pos.order'].sudo()._get_ird_pos_config()
            base_url = request.httprequest.host_url.rstrip('/')
            company = config.company_id if config else request.env.company
            currency = company.currency_id

            tmpl = None

            if lookup.isdigit():
                # 1. Lookup by numeric ID (Try product.product first, then product.template)
                variant = request.env['product.product'].sudo().browse(int(lookup))
                if variant.exists():
                    tmpl = variant.product_tmpl_id
                else:
                    candidate_tmpl = request.env['product.template'].sudo().browse(int(lookup))
                    if candidate_tmpl.exists():
                        tmpl = candidate_tmpl
            else:
                # 2. Lookup by Name (Case-insensitive)
                # Try exact match first
                tmpl = request.env['product.template'].sudo().search([
                    ('name', '=ilike', lookup),
                    ('active', '=', True),
                ], limit=1)

                # Fallback to substring match if exact match not found
                if not tmpl:
                    tmpl = request.env['product.template'].sudo().search([
                        ('name', 'ilike', lookup),
                        ('active', '=', True),
                    ], limit=1)

            if not tmpl or not tmpl.exists():
                return json_response(error=f"Product '{lookup}' not found.", status=404)

            # Check if the product is available in the In-Room Dining POS outlet
            if not self._is_tmpl_available_in_ird(tmpl, config):
                outlet_name = config.name if config else 'In Room Dining'
                return json_response(
                    error=f"Product '{tmpl.name}' exists in catalog but is NOT available in the '{outlet_name}' outlet.",
                    status=403
                )

            data = self._serialize_product(tmpl, base_url, company, currency)
            return json_response(
                data=data,
                message=f"Product '{tmpl.name}' details fetched successfully"
            )
        except Exception as e:
            _logger.exception("Error in ird_product_detail: %s", e)
            return json_response(error=f"Error fetching product detail: {str(e)}", status=500)

    # --------------------------------------------------------------------------
    # 6. PLACE GUEST FOOD ORDER (ROOM / VILLA)
    # --------------------------------------------------------------------------
    @http.route('/api/v1/ird/orders', type='http', auth='public', methods=['POST'], csrf=False)
    def ird_create_order(self, **kw):
        if not check_api_key(request):
            return json_response(error="Unauthorized. Invalid or missing API key.", status=401)

        payload = parse_request_body(request)
        if not payload:
            return json_response(error="Empty or invalid JSON body.", status=400)

        # Validate room/villa number
        room_number = payload.get('room_number')
        if not room_number or not str(room_number).strip():
            return json_response(
                error="Missing required field 'room_number' (e.g. 'Room 304' or 'Villa 5').",
                status=400
            )

        # Validate items
        items = payload.get('items')
        if not items or not isinstance(items, list):
            return json_response(
                error="Missing or invalid 'items' list. Provide at least one item: [{'product_id': X, 'qty': 1}].",
                status=400
            )

        try:
            order = request.env['pos.order'].sudo().create_guest_order(payload)
        except (ValidationError, UserError) as e:
            return json_response(error=str(e), status=400)
        except Exception as e:
            _logger.exception("Error creating In-Room Dining order: %s", e)
            return json_response(error="Internal server error creating order. Please contact reception.", status=500)

        currency = order.currency_id
        kitchen_status = getattr(order, 'kitchen_state', 'pending') or 'pending'
        status_labels = {
            'pending': 'Waiting',
            'preparing': 'Preparing',
            'ready_to_serve': 'Ready to Serve',
            'done': 'Served',
        }

        res_data = {
            'order_id': order.id,
            'order_reference': order.name,
            'room_number': order.room_number,
            'guest_name': order.guest_name,
            'guest_phone': order.guest_phone,
            'amount_untaxed': round(order.amount_total - order.amount_tax, 2),
            'amount_tax': round(order.amount_tax, 2),
            'amount_total': round(order.amount_total, 2),
            'currency_code': currency.name,
            'currency_symbol': currency.symbol,
            'kitchen_status': kitchen_status,
            'kitchen_status_label': status_labels.get(kitchen_status, 'Waiting'),
            'created_at': order.create_date.strftime('%Y-%m-%d %H:%M:%S') if order.create_date else None,
            'items_count': len(order.lines),
        }

        return json_response(
            data=res_data,
            status=201,
            message=f"Order placed successfully for {order.room_number}. Sent to kitchen display."
        )

    # --------------------------------------------------------------------------
    # 7. GET ORDER STATUS & DETAILS
    # --------------------------------------------------------------------------
    @http.route('/api/v1/ird/orders/<string:order_identifier>', type='http', auth='public', methods=['GET'], csrf=False)
    def ird_get_order(self, order_identifier, **kw):
        domain = []
        if order_identifier.isdigit():
            domain = [('id', '=', int(order_identifier))]
        else:
            domain = ['|', ('name', '=', order_identifier), ('app_order_ref', '=', order_identifier)]

        order = request.env['pos.order'].sudo().search(domain, limit=1)
        if not order:
            return json_response(error=f"Order '{order_identifier}' not found.", status=404)

        currency = order.currency_id
        kitchen_status = getattr(order, 'kitchen_state', 'pending') or 'pending'
        status_labels = {
            'pending': 'Waiting',
            'preparing': 'Preparing',
            'ready_to_serve': 'Ready to Serve',
            'done': 'Served',
        }

        lines_data = []
        for line in order.lines:
            lines_data.append({
                'id': line.id,
                'product_id': line.product_id.id,
                'name': line.product_id.name,
                'qty': line.qty,
                'price_unit': line.price_unit,
                'price_subtotal': round(line.price_subtotal, 2),
                'note': getattr(line, 'guest_note', '') or line.customer_note or '',
            })

        data = {
            'order_id': order.id,
            'order_reference': order.name,
            'room_number': order.room_number,
            'guest_name': order.guest_name,
            'guest_phone': order.guest_phone,
            'notes': order.guest_notes or '',
            'amount_untaxed': round(order.amount_total - order.amount_tax, 2),
            'amount_tax': round(order.amount_tax, 2),
            'amount_total': round(order.amount_total, 2),
            'currency_code': currency.name,
            'currency_symbol': currency.symbol,
            'kitchen_status': kitchen_status,
            'kitchen_status_label': status_labels.get(kitchen_status, 'Waiting'),
            'bill_printed': getattr(order, 'bill_printed', False),
            'pos_state': order.state,
            'created_at': order.create_date.strftime('%Y-%m-%d %H:%M:%S') if order.create_date else None,
            'items': lines_data,
        }

        return json_response(data=data, message="Order retrieved successfully")

    # --------------------------------------------------------------------------
    # 8. LIST CONFIGURED ROOMS / VILLAS (CONVENIENCE)
    # --------------------------------------------------------------------------
    @http.route('/api/v1/ird/rooms', type='http', auth='public', methods=['GET'], csrf=False)
    def ird_rooms(self, **kw):
        rooms = []
        if 'restaurant.table' in request.env:
            tables = request.env['restaurant.table'].sudo().search([('active', '=', True)], order='table_number asc')
            for t in tables:
                rooms.append({
                    'id': t.id,
                    'number': t.table_number,
                    'display_name': f"Room {t.table_number}",
                    'floor_name': t.floor_id.name if t.floor_id else 'Main',
                    'seats': t.seats,
                })

        return json_response(
            data={
                'predefined_rooms': rooms,
                'allow_custom_room': True,
                'helper_text': 'Guests can choose from predefined rooms or type any Room or Villa number (e.g. Room 204, Villa 7).'
            },
            message="Rooms list fetched successfully"
        )
