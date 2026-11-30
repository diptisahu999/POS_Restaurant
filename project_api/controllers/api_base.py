# -*- coding: utf-8 -*-
import json
import logging
from odoo.http import Response

_logger = logging.getLogger(__name__)

CORS_HEADERS = {
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Methods': 'GET, POST, OPTIONS, PUT, DELETE',
    'Access-Control-Allow-Headers': 'Content-Type, Authorization, X-API-Key, X-Requested-With, Accept',
    'Access-Control-Max-Age': '86400',
}


def json_response(data=None, error=None, status=200, message="OK"):
    """
    Standardized REST JSON Response helper with CORS support.
    """
    payload = {
        'status': 'success' if status < 400 else 'error',
        'code': status,
        'message': message,
    }
    if data is not None:
        payload['data'] = data
    if error is not None:
        payload['error'] = error

    headers = dict(CORS_HEADERS)
    headers['Content-Type'] = 'application/json; charset=utf-8'

    return Response(
        json.dumps(payload, default=str),
        status=status,
        headers=headers
    )


def cors_preflight_response():
    """Returns a 204 or 200 Response for OPTIONS preflight requests."""
    return Response(status=204, headers=CORS_HEADERS)


def check_api_key(request):
    """
    Verifies API key if configured in settings.
    If no key is configured in Odoo, it allows public guest access.
    """
    configured_key = request.env['ir.config_parameter'].sudo().get_param('project_api.ird_api_key')
    if not configured_key or not configured_key.strip():
        # Public guest mode enabled
        return True

    configured_key = configured_key.strip()

    # Check X-API-Key header
    provided_key = request.httprequest.headers.get('X-API-Key')
    if provided_key and provided_key.strip() == configured_key:
        return True

    # Check Authorization: Bearer <key> header
    auth_header = request.httprequest.headers.get('Authorization')
    if auth_header and auth_header.startswith('Bearer '):
        token = auth_header[7:].strip()
        if token == configured_key:
            return True

    return False


def parse_request_body(request):
    """Safely extracts JSON payload from request."""
    try:
        if request.httprequest.data:
            return json.loads(request.httprequest.data.decode('utf-8'))
        elif request.params:
            return request.params
    except Exception as e:
        _logger.warning("Failed to parse JSON body: %s", e)
    return {}
