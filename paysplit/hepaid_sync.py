"""Explicit sandbox synchronization policy. No credentials are logged."""
import os

def sync_mode():
    mode=os.environ.get('HEPAID_SYNC_MODE','webhook')
    if mode not in ('webhook','reconciliation'):
        raise ValueError('Invalid HEPAID_SYNC_MODE')
    return mode

def integer_setting(name,default,minimum,maximum):
    raw=os.environ.get(name,str(default))
    if not raw.isascii() or not raw.isdecimal() or len(raw)>8:
        raise ValueError('Invalid '+name)
    value=int(raw)
    if not minimum<=value<=maximum:
        raise ValueError('Invalid '+name)
    return value

def polling_settings():
    return {
        'interval':integer_setting('HEPAID_POLL_INTERVAL_SECONDS',30,15,3600),
        'page_size':integer_setting('HEPAID_POLL_PAGE_SIZE',25,1,100),
        'request_limit':integer_setting('HEPAID_POLL_REQUEST_LIMIT',60,5,60),
        'timeout':integer_setting('HEPAID_REQUEST_TIMEOUT_SECONDS',30,1,30),
    }
