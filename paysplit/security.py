"""Bound credential-mode mutation bodies before JSON parsing.

Webhook routes retain their own raw-byte limits and signature handling.
This is not a replacement for edge rate limiting or TLS.
"""
from starlette.responses import JSONResponse

LIMIT=65536
WEBHOOKS={'/v1/hepaid/webhooks','/v1/provider/webhooks'}
class BoundedJSON:
    def __init__(self,app): self.app=app
    async def __call__(self,scope,receive,send):
        path=scope.get('path','')
        if (scope['type']!='http' or not path.startswith('/v1/') or path in WEBHOOKS
            or scope.get('method') not in ('POST','PUT','PATCH','DELETE')):
            return await self.app(scope,receive,send)
        body=bytearray()
        while True:
            message=await receive()
            if message['type']=='http.disconnect': return
            chunk=message.get('body',b'')
            if len(chunk)>LIMIT-len(body):
                response=JSONResponse({'error':{'code':'PAYLOAD_TOO_LARGE'}},status_code=413,
                    headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})
                return await response(scope,receive,send)
            body.extend(chunk)
            if not message.get('more_body',False): break
        delivered=False
        async def replay():
            nonlocal delivered
            if not delivered:
                delivered=True
                return {'type':'http.request','body':bytes(body),'more_body':False}
            return await receive()
        await self.app(scope,replay,send)
