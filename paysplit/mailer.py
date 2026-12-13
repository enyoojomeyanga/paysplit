"""SMTP delivery with mandatory certificate-verified TLS."""
import os
import smtplib
import ssl
from email.message import EmailMessage

from .auth import email_address

class SMTPMailer:
    def __init__(self,host,port,username,password,sender,mode):
        if not host or not username or not password or mode not in ('ssl','starttls') or not 1<=port<=65535:
            raise ValueError('Complete SMTP configuration with TLS required')
        self.host,self.port,self.username,self.password=host,port,username,password
        self.sender,self.mode=email_address(sender),mode

    @classmethod
    def from_env(cls):
        return cls(os.environ['SMTP_HOST'],int(os.environ['SMTP_PORT']),
                   os.environ['SMTP_USERNAME'],os.environ['SMTP_PASSWORD'],
                   os.environ['SMTP_FROM'],os.environ['SMTP_TLS_MODE'])

    def send(self,email,purpose,token=None):
        messages={
            'verify':('Verify your PaySplit email','Enter this one-time verification code in PaySplit within 30 minutes:\n'),
            'reset':('Reset your PaySplit password','Enter this one-time password reset code in PaySplit within 15 minutes:\n'),
            'login':('New PaySplit sign-in','A new session was created. If this was not you, reset your password.'),
        }
        subject,body=messages[purpose]
        msg=EmailMessage()
        msg['From']=self.sender
        msg['To']=email_address(email)
        msg['Subject']=subject
        msg.set_content(body+(token or '')+'\n\nIf you did not request this, do not share any code.')
        self._deliver(msg)

    def send_notice(self,email,subject,body,message_id):
        msg=EmailMessage()
        msg['From']=self.sender
        msg['To']=email_address(email)
        msg['Subject']=subject
        msg['Message-ID']=message_id
        msg.set_content(body)
        self._deliver(msg)

    def _deliver(self,msg):
        context=ssl.create_default_context()
        if self.mode=='ssl':
            with smtplib.SMTP_SSL(self.host,self.port,timeout=10,context=context) as server:
                server.login(self.username,self.password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(self.host,self.port,timeout=10) as server:
                server.ehlo()
                server.starttls(context=context)
                server.ehlo()
                server.login(self.username,self.password)
                server.send_message(msg)
