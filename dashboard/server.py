"""Local-only HTTP dashboard. No trading endpoints beyond the original paper CLI."""
import argparse, json, secrets, shutil, tempfile, urllib.parse, webbrowser, threading, sys, signal, os
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from dashboard.data import ROOT, UI, make_snapshot, candles, read_json, now_ist
from dashboard.jobs import MANAGER
STATIC=Path(__file__).resolve().parent/'static'
TOKEN=secrets.token_urlsafe(32)
class Handler(BaseHTTPRequestHandler):
    def log_message(self,format,*args):pass # Do not log URLs, bodies or credentials.
    def secure_host(self):
        return self.headers.get('Host','') in {f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}'}
    def send_bytes(self,content,status=200,ctype='application/json; charset=utf-8'):
        self.send_response(status);self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(len(content)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer');self.send_header('X-Frame-Options','DENY');self.send_header('Content-Security-Policy',"default-src 'self'; connect-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; img-src 'self' data:; frame-ancestors 'none'; object-src 'none'; base-uri 'none'");self.end_headers();self.wfile.write(content)
    def reply(self,obj,status=200):self.send_bytes(json.dumps(obj,allow_nan=False).encode(),status)
    def error(self,msg,status=400):self.reply({'error':msg},status)
    def do_GET(self):
        if not self.secure_host():return self.error('Local dashboard only.',403)
        url=urllib.parse.urlsplit(self.path)
        try:
            if url.path=='/':
                s=(STATIC/'index.html').read_text().replace('__UI_TOKEN__',TOKEN)
                return self.send_bytes(s.encode(),ctype='text/html; charset=utf-8')
            if url.path in ('/styles.css','/app.js'):
                p=STATIC/url.path[1:];return self.send_bytes(p.read_bytes(),ctype='text/css; charset=utf-8' if p.suffix=='.css' else 'text/javascript; charset=utf-8')
            if url.path=='/api/state':
                state=make_snapshot();state['job']=MANAGER.view()
                if state['job']['state']=='Idle':
                    last=read_json(UI/'last_job.json')
                    if last:state['job']=last
                return self.reply(state)
            if url.path=='/api/candles':
                symbol=urllib.parse.parse_qs(url.query).get('symbol',[''])[0]
                return self.reply(candles(symbol))
            return self.error('Not found.',404)
        except (ValueError,RuntimeError,KeyError) as e:return self.error(str(e))
        except (OSError,TypeError) as e:return self.error('Unable to read the existing system data. Refresh and check logs.',500)
    def do_POST(self):
        if not self.secure_host():return self.error('Local dashboard only.',403)
        origin=self.headers.get('Origin')
        if origin not in (None,f'http://127.0.0.1:{self.server.server_port}',f'http://localhost:{self.server.server_port}') or self.headers.get('X-UI-Token')!=TOKEN:
            return self.error('Local-session verification failed. Reload the page.',403)
        try:
            count=int(self.headers.get('Content-Length','0'))
            if self.path=='/api/import':
                if not 0<count<=40_000_000:return self.error('Select the original training ZIP (under 40 MB).')
                UI.mkdir(exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=UI,suffix='.zip') as f:
                    remaining=count
                    while remaining:
                        data=self.rfile.read(min(1_048_576,remaining))
                        if not data:raise ValueError('Incomplete upload.')
                        f.write(data);remaining-=len(data)
                    f.flush();return self.reply(MANAGER.import_snapshot(Path(f.name)))
            if count<0 or count>32_768:return self.error('Invalid request size.')
            body=json.loads(self.rfile.read(count) or b'{}')
            if self.path=='/api/job':
                return self.reply(MANAGER.start(body.get('kind'),body),202)
            if self.path=='/api/stop':return self.reply(MANAGER.stop())
            return self.error('Not found.',404)
        except (ValueError,RuntimeError,KeyError,TypeError) as e:return self.error(str(e))
        except Exception as e:return self.error('Action failed safely: '+type(e).__name__,500)
def main():
    p=argparse.ArgumentParser();p.add_argument('--port',type=int,default=8765);p.add_argument('--no-browser',action='store_true');a=p.parse_args()
    try:server=ThreadingHTTPServer(('127.0.0.1',a.port),Handler)
    except OSError as e:
        print(f"Cannot start MarketDesk on port {a.port}: {e}. Stop the older dashboard or run bash Launch_Dashboard.command --port 8766.",file=sys.stderr,flush=True)
        raise SystemExit(1)

    url=f'http://127.0.0.1:{server.server_port}'
    print('MarketDesk V2.1:',url,flush=True)
    if not a.no_browser:threading.Timer(.3,lambda:webbrowser.open(url)).start()
    def stop(sig,frame):
        MANAGER.stop();raise KeyboardInterrupt
    signal.signal(signal.SIGTERM,stop)
    try:server.serve_forever()
    except KeyboardInterrupt:MANAGER.stop()
    finally:server.server_close()
if __name__=='__main__':main()
