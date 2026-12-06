import io
import json
import unittest
from universe import validate_url, rpc_response, describe

class Response:
    def __init__(self,raw,status=200,mime='application/json'):self.raw=raw;self.status=status;self.mime=mime
    def getheader(self,name,default=''):return self.mime if name=='Content-Type' else default
    def read(self,bound):return self.raw[:bound]

class ProbeTests(unittest.TestCase):
    def test_https_endpoint(self):self.assertEqual(validate_url('https://127.0.0.1:7443/mcp').port,7443)
    def test_no_plaintext_credentials_or_redirect_alias(self):
        for value in ['http'+'://127.0.0.1/mcp','https://name:pass@host/mcp','https://host/mcp#x','https://host/mcp?secret=x','https://host:0/mcp']:
            with self.assertRaises(ValueError):validate_url(value)
    def test_json_correlated_reply(self):
        self.assertEqual(rpc_response(Response(b'{"jsonrpc":"2.0","id":1,"result":{"ok":true}}'),1),{'ok':True})
    def test_sse_correlated_reply(self):
        self.assertEqual(rpc_response(Response(b'data: {"jsonrpc":"2.0","id":1,"result":{"ok":true}}\n\n',mime='text/event-stream'),1),{'ok':True})
    def test_wrong_id_error_or_http_failure(self):
        for response in [Response(b'{"jsonrpc":"2.0","id":2,"result":{}}'),Response(b'{"jsonrpc":"2.0","id":1,"error":{}}'),Response(b'{}',302)]:
            with self.assertRaises(ValueError):rpc_response(response,1)
    def test_oversized_response(self):
        with self.assertRaises(ValueError):rpc_response(Response(b' '*(1024*1024+1)),1)
    def test_descriptor_does_not_claim_full_source_delivery(self):
        d=describe();self.assertFalse(d['nativeBACnetVerified']);self.assertFalse(d['fsgimCoverageVerified']);self.assertEqual(d['observationPath'],'SIMULATED_ASSET_TO_BACNET_SC_TO_NORMALIZED_REALITYENGINE_SOURCE')

if __name__=='__main__':unittest.main()
