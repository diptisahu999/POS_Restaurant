# -*- coding: utf-8 -*-
import json
import logging
from odoo import http
from odoo.http import request
from odoo.exceptions import ValidationError, UserError
from .api_base import json_response, cors_preflight_response, check_api_key, parse_request_body

_logger = logging.getLogger(__name__)


class FoodOrderPaymentController(http.Controller):

    # --------------------------------------------------------------------------
    # HELPERS
    # --------------------------------------------------------------------------
    def _get_first_present(self, payload, keys):
        """Return (found, value) for the first key present in payload."""
        for key in keys:
            if key in payload:
                return True, payload.get(key)
        return False, None

    def _parse_amount(self, raw_amount):
        if raw_amount is None or raw_amount == '':
            raise ValidationError("Invalid 'total_amount'. Provide a valid non-negative number.")
        try:
            amount = float(raw_amount)
        except (TypeError, ValueError):
            raise ValidationError("Invalid 'total_amount'. Must be a numeric value.")
        if amount < 0:
            raise ValidationError("Invalid 'total_amount'. Amount cannot be negative.")
        return amount

    def _serialize_food_input(self, raw_food):
        """Validate and serialize food input (list of item dicts, single dict, JSON string, or text)."""
        if raw_food is None:
            return '', []

        parsed = raw_food
        if isinstance(raw_food, str):
            stripped = raw_food.strip()
            if not stripped:
                return '', []
            if stripped.startswith(('[', '{')):
                try:
                    parsed = json.loads(stripped)
                except (ValueError, TypeError):
                    return stripped, []
            else:
                return stripped, []

        if isinstance(parsed, dict):
            parsed = [parsed]

        if isinstance(parsed, list):
            if not parsed:
                raise ValidationError("Field 'food' list cannot be empty.")
            normalized_items = []
            for idx, item in enumerate(parsed):
                if not isinstance(item, dict):
                    raise ValidationError(f"Food item at index {idx} must be an object with 'id' or 'name'.")
                if not item.get('name') and item.get('id') in (None, '') and item.get('template_id') in (None, ''):
                    raise ValidationError(f"Food item at index {idx} must include 'name' or 'id'.")
                if 'price' in item and item['price'] not in (None, ''):
                    try:
                        price_val = float(item['price'])
                    except (TypeError, ValueError):
                        raise ValidationError(f"Invalid 'price' for food item at index {idx}.")
                    if price_val < 0:
                        raise ValidationError(f"Food item price cannot be negative at index {idx}.")
                normalized_items.append(item)
            structured_dicts = [item for item in normalized_items if isinstance(item, dict)]
            return json.dumps(normalized_items, ensure_ascii=False), structured_dicts

        return str(raw_food).strip(), []

    def _extract_payment_vals(self, payload, is_create=False, existing_record=None):
        """Validate and normalize request payload into model field values."""
        vals = {}
        Payment = request.env['food.order.payment'].sudo()

        found_ext_order, ext_order_val = self._get_first_present(payload, ('order_id',))
        if found_ext_order:
            ext_order_str = (str(ext_order_val) if ext_order_val is not None else '').strip()
            if ext_order_str:
                if is_create:
                    dup = Payment.search([('order_id', '=', ext_order_str)], limit=1)
                    if dup:
                        raise UserError(f"DUPLICATE_ORDER_ID:Order ID '{ext_order_str}' already exists.")
                    vals['order_id'] = ext_order_str
                elif existing_record:
                    if existing_record.order_id and existing_record.order_id != ext_order_str:
                        raise ValidationError(
                            f"Order ID mismatch: record has order_id '{existing_record.order_id}', got '{ext_order_str}'."
                        )
                    if not existing_record.order_id:
                        dup = Payment.search([
                            ('order_id', '=', ext_order_str),
                            ('id', '!=', existing_record.id),
                        ], limit=1)
                        if dup:
                            raise UserError(f"DUPLICATE_ORDER_ID:Order ID '{ext_order_str}' already exists.")
                        vals['order_id'] = ext_order_str
            elif not is_create:
                raise ValidationError("Field 'order_id' cannot be empty.")

        found_rest, rest_val = self._get_first_present(payload, ('restaurant_name', 'resturant_name'))
        if found_rest:
            rest_str = (str(rest_val) if rest_val is not None else '').strip()
            if not rest_str:
                raise ValidationError("Field 'restaurant_name' cannot be empty.")
            vals['restaurant_name'] = rest_str
        elif is_create:
            raise ValidationError("Missing required field 'restaurant_name' (or 'resturant_name').")

        structured_food_items = []
        found_food, food_val = self._get_first_present(payload, ('food',))
        if found_food:
            food_str, structured_food_items = self._serialize_food_input(food_val)
            if not food_str:
                raise ValidationError("Field 'food' cannot be empty.")
            vals['food'] = food_str
        elif is_create:
            raise ValidationError("Missing required field 'food'.")

        found_cfg, cfg_val = self._get_first_present(payload, ('pos_config_id', 'config_id'))
        cfg_id_int = None
        if found_cfg and cfg_val not in (None, '', False):
            try:
                cfg_id_int = int(cfg_val)
            except (TypeError, ValueError):
                raise ValidationError("Invalid 'pos_config_id'. Must be numeric.")

        target_rest = vals.get('restaurant_name') or (existing_record.restaurant_name if existing_record else None)
        target_config = Payment._resolve_config_by_name_or_id(
            restaurant_name=target_rest,
            config_id=cfg_id_int,
            strict=bool(is_create or found_rest or found_cfg),
        )
        if is_create and target_config and target_config.company_id:
            vals['company_id'] = target_config.company_id.id

        food_to_validate = vals.get('food') if found_food else (existing_record.food if existing_record else None)
        if target_config and food_to_validate and (is_create or found_food or found_rest or found_cfg):
            Payment._validate_food_for_config(food_to_validate, target_config)

        found_amount, amount_val = self._get_first_present(payload, ('total_amount', 'total amount'))
        if found_amount:
            vals['total_amount'] = self._parse_amount(amount_val)
        elif structured_food_items:
            target_company = target_config.company_id if target_config and target_config.company_id else request.env.company
            computed_total = sum(
                Payment._compute_item_tax_details(
                    item,
                    currency=target_company.currency_id,
                    company=target_company,
                    config=target_config,
                )['total_with_gst']
                for item in structured_food_items
            )
            vals['total_amount'] = round(computed_total, 2)
        elif is_create:
            raise ValidationError("Missing required field 'total_amount'.")

        found_status, status_val = self._get_first_present(payload, ('payment_status',))
        if found_status:
            status_str = (str(status_val) if status_val is not None else '').strip()
            if status_str:
                vals['payment_status'] = status_str
            elif is_create:
                vals['payment_status'] = 'pending'
            else:
                raise ValidationError("Field 'payment_status' cannot be empty.")
        elif is_create:
            vals['payment_status'] = 'pending'

        for field_name in ('payment_mode', 'villa_name', 'customer_address'):
            if field_name in payload:
                val = payload.get(field_name)
                vals[field_name] = (str(val) if val is not None else '').strip()

        found_remark, remark_val = self._get_first_present(payload, ('remark', 'remarks', 'note'))
        if found_remark:
            vals['remark'] = (str(remark_val) if remark_val is not None else '').strip()

        found_pos_order, pos_order_val = self._get_first_present(payload, ('pos_order_id',))
        if found_pos_order:
            if pos_order_val in (None, False, ''):
                vals['pos_order_id'] = False
            else:
                try:
                    pos_order_id_int = int(pos_order_val)
                except (TypeError, ValueError):
                    raise ValidationError("Invalid 'pos_order_id'. Must be a numeric POS Order ID.")
                order = request.env['pos.order'].sudo().browse(pos_order_id_int)
                if not order.exists():
                    raise ValidationError(f"POS Order with ID {pos_order_id_int} not found.")
                vals['pos_order_id'] = order.id

        return vals

    def _find_payment_record(self, identifier):
        """Find food.order.payment record by unique order_id, payment reference, or numeric ID."""
        Payment = request.env['food.order.payment'].sudo()
        lookup = str(identifier).strip()
        rec = Payment.search([('order_id', '=', lookup)], limit=1)
        if rec:
            return rec
        rec = Payment.search([('name', '=', lookup)], limit=1)
        if rec:
            return rec
        if lookup.isdigit():
            rec = Payment.browse(int(lookup))
            return rec if rec.exists() else Payment.browse()
        return Payment.browse()

    # --------------------------------------------------------------------------
    # CORS PREFLIGHT (OPTIONS)
    # --------------------------------------------------------------------------
    @http.route([
        '/api/v1/food_order_payment',
        '/api/v1/food_order_payment/<path:subpath>',
        '/api/v1/ird/food_order_payment',
        '/api/v1/ird/food_order_payment/<path:subpath>',
    ], type='http', auth='public', methods=['OPTIONS'], csrf=False)
    def food_order_payment_options(self, subpath=None, **kw):
        return cors_preflight_response()

    # --------------------------------------------------------------------------
    # CREATE FOOD ORDER PAYMENT (POST)
    # --------------------------------------------------------------------------
    @http.route([
        '/api/v1/food_order_payment',
        '/api/v1/ird/food_order_payment',
    ], type='http', auth='public', methods=['POST'], csrf=False)
    def create_food_order_payment(self, **kw):
        if not check_api_key(request):
            return json_response(error="Unauthorized. Invalid or missing API key.", status=401)

        payload = parse_request_body(request)
        if not payload or not isinstance(payload, dict):
            return json_response(error="Empty or invalid JSON body.", status=400)

        try:
            vals = self._extract_payment_vals(payload, is_create=True)
            Payment = request.env['food.order.payment'].sudo()
            found_cfg, cfg_val = self._get_first_present(payload, ('pos_config_id', 'config_id'))
            if found_cfg and cfg_val not in (None, '', False):
                try:
                    Payment = Payment.with_context(ird_pos_config_id=int(cfg_val))
                except (TypeError, ValueError):
                    raise ValidationError("Invalid 'pos_config_id'. Must be numeric.")
            record = Payment.create(vals)
        except UserError as e:
            msg = str(e)
            if msg.startswith('DUPLICATE_ORDER_ID:'):
                return json_response(error=msg.split(':', 1)[1], status=409)
            return json_response(error=msg, status=400)
        except ValidationError as e:
            return json_response(error=str(e), status=400)
        except Exception as e:
            _logger.exception("Error creating food order payment: %s", e)
            return json_response(error=f"Internal server error: {str(e)}", status=500)

        return json_response(
            data=record.to_api_dict(),
            status=201,
            message="Food order payment created successfully"
        )

    # --------------------------------------------------------------------------
    # UPDATE FOOD ORDER PAYMENT (PUT)
    # --------------------------------------------------------------------------
    @http.route([
        '/api/v1/food_order_payment',
        '/api/v1/food_order_payment/<string:identifier>',
        '/api/v1/ird/food_order_payment',
        '/api/v1/ird/food_order_payment/<string:identifier>',
    ], type='http', auth='public', methods=['PUT'], csrf=False)
    def update_food_order_payment(self, identifier=None, **kw):
        if not check_api_key(request):
            return json_response(error="Unauthorized. Invalid or missing API key.", status=401)

        payload = parse_request_body(request)
        if not payload or not isinstance(payload, dict):
            return json_response(error="Empty or invalid JSON body.", status=400)

        request.env['food.order.payment'].sudo()._cleanup_expired_unpaid_orders()
        if identifier is not None:
            record = self._find_payment_record(identifier)
            lookup_label = identifier
        elif payload.get('order_id') not in (None, ''):
            lookup_label = str(payload.get('order_id')).strip()
            record = request.env['food.order.payment'].sudo().search([('order_id', '=', lookup_label)], limit=1)
        elif payload.get('id') not in (None, ''):
            lookup_label = str(payload.get('id')).strip()
            record = self._find_payment_record(lookup_label)
        elif payload.get('reference') not in (None, ''):
            lookup_label = str(payload.get('reference')).strip()
            record = self._find_payment_record(lookup_label)
        else:
            return json_response(
                error="Missing 'order_id' or record 'id' in URL path or request body.",
                status=400
            )

        if not record:
            return json_response(error=f"Food order payment '{lookup_label}' not found.", status=404)

        try:
            vals = self._extract_payment_vals(payload, is_create=False, existing_record=record)
            if not vals:
                return json_response(error="No valid fields provided to update.", status=400)
            record.write(vals)
        except UserError as e:
            msg = str(e)
            if msg.startswith('DUPLICATE_ORDER_ID:'):
                return json_response(error=msg.split(':', 1)[1], status=409)
            return json_response(error=msg, status=400)
        except ValidationError as e:
            return json_response(error=str(e), status=400)
        except Exception as e:
            _logger.exception("Error updating food order payment '%s': %s", lookup_label, e)
            return json_response(error=f"Internal server error: {str(e)}", status=500)

        return json_response(
            data=record.to_api_dict(),
            status=200,
            message="Food order payment updated successfully"
        )

    # --------------------------------------------------------------------------
    # LIST FOOD ORDER PAYMENTS (GET)
    # --------------------------------------------------------------------------
    @http.route([
        '/api/v1/food_order_payment',
        '/api/v1/ird/food_order_payment',
    ], type='http', auth='public', methods=['GET'], csrf=False)
    def list_food_order_payments(self, **kw):
        if not check_api_key(request):
            return json_response(error="Unauthorized. Invalid or missing API key.", status=401)

        try:
            domain = []
            if kw.get('order_id'):
                domain.append(('order_id', '=', str(kw['order_id']).strip()))
            if kw.get('payment_status'):
                domain.append(('payment_status', '=ilike', str(kw['payment_status']).strip()))
            if kw.get('payment_mode'):
                domain.append(('payment_mode', '=ilike', str(kw['payment_mode']).strip()))
            if kw.get('villa_name'):
                domain.append(('villa_name', 'ilike', str(kw['villa_name']).strip()))
            rest_filter = kw.get('restaurant_name') or kw.get('resturant_name')
            if rest_filter:
                domain.append(('restaurant_name', 'ilike', str(rest_filter).strip()))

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

            try:
                offset = max(int(kw.get('offset', 0)), 0)
            except ValueError:
                offset = 0

            Payment = request.env['food.order.payment'].sudo()
            Payment._cleanup_expired_unpaid_orders()
            records = Payment.search(domain, limit=limit, offset=offset, order='create_date desc, id desc')
            total_count = Payment.search_count(domain)

            return json_response(
                data={
                    'total_count': total_count,
                    'count': len(records),
                    'limit': limit,
                    'offset': offset,
                    'payments': [rec.to_api_dict() for rec in records],
                },
                message="Food order payments fetched successfully"
            )
        except Exception as e:
            _logger.exception("Error listing food order payments: %s", e)
            return json_response(error=f"Error fetching food order payments: {str(e)}", status=500)

    # --------------------------------------------------------------------------
    # GET SINGLE FOOD ORDER PAYMENT (GET)
    # --------------------------------------------------------------------------
    @http.route([
        '/api/v1/food_order_payment/<string:identifier>',
        '/api/v1/ird/food_order_payment/<string:identifier>',
    ], type='http', auth='public', methods=['GET'], csrf=False)
    def get_food_order_payment(self, identifier, **kw):
        if not check_api_key(request):
            return json_response(error="Unauthorized. Invalid or missing API key.", status=401)

        request.env['food.order.payment'].sudo()._cleanup_expired_unpaid_orders()
        record = self._find_payment_record(identifier)
        if not record:
            return json_response(error=f"Food order payment '{identifier}' not found.", status=404)

        return json_response(
            data=record.to_api_dict(),
            message="Food order payment retrieved successfully"
        )
