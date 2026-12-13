"""Real credential endpoints. Local token mode remains separate."""
from typing import Annotated
from fastapi import Request, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from .auth import AuthError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials

class Body(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)

Email=Annotated[str,Field(min_length=3,max_length=254)]
Password=Annotated[str,Field(min_length=1,max_length=128)]
Name=Annotated[str,Field(min_length=1,max_length=80)]
Token=Annotated[str,Field(min_length=32,max_length=128)]

class EmailInput(Body):
    email: Email

class Register(EmailInput):
    first_name: Name
    last_name: Name
    password: Password
    confirm_password: Password

class Login(EmailInput):
    password: Password

class Code(Body):
    token: Token

class Reset(Code):
    password: Password
    confirm_password: Password

def register_auth(app,auth,bearer):
    @app.exception_handler(AuthError)
    async def auth_error(request: Request,exc: AuthError):
        return JSONResponse(status_code=exc.status,content={'error':{'code':str(exc)}},
            headers={'WWW-Authenticate':'Bearer'} if exc.status==401 else None)
    def peer(request):
        return request.client.host if request.client else 'unknown'
    def token(credentials):
        return credentials.credentials if credentials else ''
    Credential=Annotated[HTTPAuthorizationCredentials|None,Depends(bearer)]

    @app.post('/v1/auth/register',status_code=202)
    def register(body:Register,request:Request):
        auth.register(body.email,body.first_name,body.last_name,body.password,body.confirm_password,peer(request))
        return {'status':'accepted'}

    @app.post('/v1/auth/resend-verification',status_code=202)
    def resend(body:EmailInput,request:Request):
        auth.request_challenge(body.email,'verify',peer(request))
        return {'status':'accepted'}

    @app.post('/v1/auth/verify-email')
    def verify(body:Code,request:Request):
        auth.verify(body.token,peer(request))
        return {'status':'verified'}

    @app.post('/v1/auth/login')
    def login(body:Login,request:Request):
        return auth.login(body.email,body.password,peer(request))

    @app.post('/v1/auth/forgot-password',status_code=202)
    def forgot(body:EmailInput,request:Request):
        auth.request_challenge(body.email,'reset',peer(request))
        return {'status':'accepted'}

    @app.post('/v1/auth/reset-password')
    def reset(body:Reset,request:Request):
        auth.reset(body.token,body.password,body.confirm_password,peer(request))
        return {'status':'password_reset'}

    @app.get('/v1/auth/me')
    def me(credentials:Credential):
        return auth.resolve(token(credentials))

    @app.post('/v1/auth/logout')
    def logout(credentials:Credential):
        auth.logout(token(credentials))
        return {'status':'logged_out'}
