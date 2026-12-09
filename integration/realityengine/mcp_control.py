"""Bounded stateless MCP interface for the isolated synthetic Source/control loop.

The embedding CI service supplies its canonical profile-hardened TLS context.
Only a pinned mTLS peer can discover/call tools. A tool call is not authority:
actuation additionally requires the independently signed, single-use owner grant.
"""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import ssl
from btm_simulator import canonical

VERSION = '2025-11-25'
LIMIT = 16384
TOOLS = [
    {'name':'bacnet.capabilities','description':'Describe configured asset operations; grants no authority.',
     'inputSchema':{'type':'object','properties':{},'additionalProperties':False}},
    {'name': 'bacnet.observe', 'description': 'Collect qualified BACnet points into allocated native PE Sources.',
     'inputSchema': {'type': 'object', 'properties': {}, 'additionalProperties': False}},
    {'name': 'bacnet.dispatch', 'description': 'Apply one independently authorized scoped synthetic asset intent; completion stays pending.',
     'inputSchema': {'type': 'object', 'properties': {'grant': {'type': 'object'}, 'signature': {'type': 'string'}},
                     'required': ['grant', 'signature'], 'additionalProperties': False}},
    {'name': 'bacnet.readback', 'description': 'Collect fresh BACnet evidence and confirm the exact pending intent.',
     'inputSchema': {'type': 'object', 'properties': {'intentId': {'type': 'string'}},
                     'required': ['intentId'], 'additionalProperties': False}},
]


def server(control, context, peer_sha256):
    if (not isinstance(context, ssl.SSLContext) or context.verify_mode != ssl.CERT_REQUIRED
            or context.minimum_version != ssl.TLSVersion.TLSv1_3
            or context.maximum_version != ssl.TLSVersion.TLSv1_3):
        raise ValueError('Profile-hardened TLS1.3 mutual authentication required')

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # no credentials or provider data in access logs

        def reply(self, status, value=None):
            raw = b'' if value is None else canonical(value)
            self.send_response(status)
            if value is not None:
                self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def allowed(self):
            peer = hashlib.sha256(self.connection.getpeercert(binary_form=True)).hexdigest()
            return (self.path == '/mcp' and peer == peer_sha256
                    and self.headers.get('Origin') in (None, self.server.allowed_origin))

        def do_GET(self):
            self.reply(405 if self.allowed() else 403)

        def do_DELETE(self):
            self.reply(405 if self.allowed() else 403)  # stateless; no sessions retained

        def do_POST(self):
            peer = hashlib.sha256(self.connection.getpeercert(binary_form=True)).hexdigest()
            if not self.allowed():
                self.reply(403)
                return
            try:
                self.connection.settimeout(35)
                size = int(self.headers.get('Content-Length', '0'))
                if (not 0 < size <= LIMIT or self.headers.get('Transfer-Encoding')
                        or self.headers.get('Content-Type', '').split(';')[0] != 'application/json'
                        or not all(t in self.headers.get('Accept', '')
                                   for t in ('application/json', 'text/event-stream'))):
                    raise ValueError('Bounded JSON MCP request required')
                request = json.loads(self.rfile.read(size))
                if (not isinstance(request, dict) or request.get('jsonrpc') != '2.0'
                        or not isinstance(request.get('method'), str)):
                    raise ValueError('Invalid JSON-RPC request')
                method, params = request['method'], request.get('params', {})
                if method != 'initialize' and self.headers.get('MCP-Protocol-Version') != VERSION:
                    raise ValueError('Negotiated MCP version required')
                if method == 'notifications/initialized' and 'id' not in request:
                    self.reply(202)
                    return
                if type(request.get('id')) not in (str, int):
                    raise ValueError('Correlated JSON-RPC request required')
                result = None
                if method == 'initialize':
                    if params.get('protocolVersion') != VERSION:
                        raise ValueError('Unsupported MCP protocol version')
                    result = {'protocolVersion': VERSION, 'capabilities': {'tools': {}},
                              'serverInfo': {'name': 'synthetic-bacnet-btm', 'version': '0.0.4'}}
                elif method == 'tools/list':
                    if params:
                        raise ValueError('No tool pagination cursor supported')
                    result = {'tools':[t for t in TOOLS if t['name']!='bacnet.capabilities' or getattr(control,'policy',None) is not None]}
                elif method == 'tools/call':
                    try:
                        if set(params) != {'name', 'arguments'}:
                            raise ValueError('Exact tool parameters required')
                        name, arguments = params['name'], params['arguments']
                        if name == 'bacnet.capabilities' and arguments == {}:
                            value=control.describe_capabilities() if hasattr(control,'describe_capabilities') else {'profile':'STORAGE_LEGACY','domainAdmission':False}
                        elif name == 'bacnet.observe' and arguments == {}:
                            value = control.bridge.collect()
                        elif name == 'bacnet.dispatch':
                            value = control.dispatch(arguments, peer)
                        elif name == 'bacnet.readback' and set(arguments) == {'intentId'}:
                            if hasattr(control, 'prepare_readback'):
                                control.prepare_readback(arguments['intentId'])
                            control.bridge.collect()
                            value = control.confirm(arguments['intentId'])
                        else:
                            raise ValueError('Tool or argument scope rejected')
                        result = {'content': [{'type': 'text', 'text': json.dumps(value)}],
                                  'structuredContent': value, 'isError': False}
                    except Exception:
                        # Uncertain actuation remains durably PENDING. Never retry.
                        result = {'content': [{'type': 'text', 'text': 'Synthetic operation refused; inspect pending intent and reconcile.'}],
                                  'isError': True}
                if result is None:
                    self.reply(200, {'jsonrpc': '2.0', 'id': request['id'],
                                     'error': {'code': -32601, 'message': 'Method not supported'}})
                else:
                    self.reply(200, {'jsonrpc': '2.0', 'id': request['id'], 'result': result})
            except (ValueError, TypeError, KeyError):
                self.reply(400)

    httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    httpd.allowed_origin = 'https://127.0.0.1:' + str(httpd.server_port)
    httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
    return httpd
