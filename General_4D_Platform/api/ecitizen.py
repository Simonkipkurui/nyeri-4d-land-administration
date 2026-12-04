"""eCitizen payment adapter.

The live eCitizen (Pesaflow) gateway is not reachable from the test environment, so the platform uses a sandbox
that follows the same pattern: the platform creates a bill, the citizen pays on the gateway, and the gateway calls
back with a signed notification that the platform verifies before it changes any record. Switching to the live
gateway means replacing `SandboxGateway` with a client that calls the real endpoints and keeping `verify_callback`."""
import hmac, hashlib, json, secrets, time, os

class SandboxGateway:
    name = 'ecitizen-sandbox'
    def __init__(self, secret=None):
        self.secret = (secret or os.environ.get('ECITIZEN_SANDBOX_SECRET') or 'sandbox-shared-secret').encode()
        self.bills = {}
    def create_bill(self, request_id, amount_kes, description, client_ref):
        ref = 'ECZ-SBX-' + secrets.token_hex(5).upper()
        self.bills[ref] = dict(bill_ref=ref, request_id=request_id, amount_kes=float(amount_kes), description=description, client_ref=client_ref, status='pending', created=time.time())
        return dict(bill_ref=ref, amount_kes=float(amount_kes), payment_url=f'/sandbox/ecitizen/pay/{ref}', status='pending')
    def sign(self, body: bytes): return hmac.new(self.secret, body, hashlib.sha256).hexdigest()
    def settle(self, bill_ref, request_id, amount_kes, outcome='settled'):
        """Simulate the citizen paying on the gateway; returns the callback body and signature the gateway would send."""
        body = json.dumps(dict(bill_ref=bill_ref, request_id=request_id, amount_kes=float(amount_kes), status=outcome,
                               provider_ref='SBX' + secrets.token_hex(4).upper(), paid_at=time.strftime('%Y-%m-%dT%H:%M:%S%z')), sort_keys=True).encode()
        return body, self.sign(body)
    def verify_callback(self, body: bytes, signature: str):
        return hmac.compare_digest(self.sign(body), signature or '')
