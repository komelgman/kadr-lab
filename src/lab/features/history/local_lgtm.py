"""Loopback access to one networkless LGTM, for the lifetime of that container."""
from http.client import parse_headers
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import os
import subprocess
import sys
import threading


HIDDEN = getattr(subprocess,"CREATE_NO_WINDOW",0)
CSP = ("default-src 'self' data: blob:; connect-src 'self'; script-src 'self' 'unsafe-inline' "
       "'unsafe-eval' blob:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; "
       "form-action 'self'; base-uri 'self'")
SLOTS = threading.BoundedSemaphore(12)


class Handler(BaseHTTPRequestHandler):
    timeout = 30

    def log_message(self,*args):
        pass

    def do_GET(self):
        host = f"127.0.0.1:{self.server.server_port}"
        otlp = self.server.server_port==14318
        origin = self.headers.get("Origin")
        if self.headers.get_all("Host")!=[host] or (origin is not None and (otlp or origin!="http://"+host)):
            return self.send_error(403)
        path = self.path
        if not path.startswith("/") or any(ord(c)<33 or ord(c)>126 for c in path):
            return self.send_error(400)
        if otlp:
            if path=="/kadr/ready" and self.command=="GET":
                return self.reply(200,b"kadr-local-v2",{})
            if path=="/kadr/otlp" and self.command=="GET":
                path="/v1/traces"
            elif path not in ("/v1/traces","/v1/logs","/v1/metrics"):
                return self.send_error(404)
            elif self.command!="POST":
                return self.send_error(405)
        if "Transfer-Encoding" in self.headers or len(self.headers.get_all("Content-Length",[]))>1:
            return self.send_error(400)
        payload = b""
        if self.command=="POST":
            if self.headers.get_content_type()!="application/json":
                return self.send_error(415)
            size = self.headers.get("Content-Length","")
            if not size.isdecimal() or len(size)>8 or int(size)>8*1024*1024:
                return self.send_error(413)
            payload = self.rfile.read(int(size))
            if len(payload)!=int(size):
                return self.send_error(400)
        # A fixed loopback URL, no curl config, proxies, redirects, globbing or shell.
        port = 4318 if otlp else 3000
        cmd = [*self.server.docker,"exec","-i",self.server.container,"/usr/bin/curl","-q","-gsi",
               "--noproxy","*","--max-time","25","-H","Host: "+host,"--url",f"http://127.0.0.1:{port}"+path]
        if self.command=="POST":
            cmd.extend(["-H","Content-Type: application/json","-H","Expect:","--data-binary","@-"])
        try:
            with SLOTS:
                result = subprocess.run(cmd,input=payload,capture_output=True,timeout=28,creationflags=HIDDEN,check=True)
            stream = BytesIO(result.stdout)
            status = int(stream.readline().split()[1])
            headers = parse_headers(stream)
        except (OSError,subprocess.SubprocessError,ValueError,IndexError):
            return self.send_error(502)
        self.reply(status,stream.read(),headers)

    do_POST = do_GET

    def reply(self,status,body,headers):
        self.send_response(status)
        for key in ("Content-Type","Cache-Control","Content-Encoding"):
            if key in headers:
                self.send_header(key,headers[key])
        location = headers.get("Location","")
        if location.startswith("/") and not location.startswith("//") and "\\" not in location:
            self.send_header("Location",location)
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Content-Security-Policy",CSP)
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("X-Frame-Options","DENY")
        self.end_headers()
        self.wfile.write(body)


class Server(ThreadingHTTPServer):
    allow_reuse_address = False
    request_queue_size = 32

    def __init__(self,port,container,docker):
        self.container,self.docker = container,docker
        super().__init__(("127.0.0.1",port),Handler)


if __name__=="__main__":
    container,*docker = sys.argv[1:]
    for key in ("DOCKER_CONTEXT","DOCKER_HOST"):
        os.environ.pop(key,None)
    with Server(13000,container,docker) as ui, Server(14318,container,docker) as receiver:
        for server in (ui,receiver):
            threading.Thread(target=server.serve_forever,daemon=True).start()
        subprocess.run([*docker,"wait",container],creationflags=HIDDEN)
