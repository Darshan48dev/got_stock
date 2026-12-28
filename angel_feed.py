"""Read-only Angel One SmartAPI REST client. No trading operations."""
from datetime import datetime
from getpass import getpass
from pathlib import Path
import os, time, json, uuid, socket
import urllib.request, urllib.error, ipaddress
from engine import Quote, IST
BASE="https://apiconnect.angelone.in"
MASTER="https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json"
def timestamp(v):
    if isinstance(v,(int,float)):return datetime.fromtimestamp(v/1000,IST)
    try:return datetime.strptime(v,"%d-%b-%Y %H:%M:%S").replace(tzinfo=IST)
    except (ValueError,TypeError):
        d=datetime.fromisoformat(v)
        return d.replace(tzinfo=IST) if d.tzinfo is None else d.astimezone(IST)

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

class AngelFeed:
    def __init__(self):
        key=os.getenv("ANGEL_API_KEY") or getpass("SmartAPI key (hidden): ")
        if not key:raise RuntimeError("No API key")
        self.opener=urllib.request.build_opener(NoRedirect())
        try: local=socket.gethostbyname(socket.gethostname())
        except socket.gaierror: local=input("Local IP address: ").strip()
        public=os.getenv("ANGEL_PUBLIC_IP") or input("Your current public IP (required by SmartAPI; registered IP if applicable): ").strip()
        try: ipaddress.ip_address(public);ipaddress.ip_address(local)
        except ValueError: raise RuntimeError("Valid local and public IPs required") from None
        self.headers={"X-PrivateKey":key,"X-UserType":"USER","X-SourceID":"WEB",
            "X-ClientLocalIP":local,"X-ClientPublicIP":public,
            "X-MACAddress":":".join(f"{uuid.getnode():012x}"[i:i+2] for i in range(0,12,2)),
            "Accept":"application/json","Content-Type":"application/json"}
        token=os.getenv("ANGEL_JWT")
        if not token:
            client=input("Angel One client code: ").strip()
            pin=getpass("PIN (hidden): ");totp=getpass("Current 6-digit TOTP (hidden): ")
            # Sent only to Angel One login host. No logging or secret persistence.
            body=self._post("/rest/auth/angelbroking/user/v1/loginByPassword",
                            {"clientcode":client,"password":pin,"totp":totp})
            token=body["data"]["jwtToken"]
        self.headers["Authorization"]="Bearer "+token.removeprefix("Bearer ")
        self.tokens={}
        self.last_request=0

    def _post(self,path,payload):
        try:
            req=urllib.request.Request(BASE+path,data=json.dumps(payload).encode(),headers=self.headers,method="POST")
            with self.opener.open(req,timeout=20) as r:
                d=json.load(r)
        except urllib.error.HTTPError as e:raise RuntimeError(f"SmartAPI HTTP {e.code}; check credentials, API access/IP or rate limits") from None
        except (OSError,ValueError):raise RuntimeError("SmartAPI connection or response failed") from None
        if d.get("status") is not True:raise RuntimeError(f"SmartAPI rejected request: {d.get('errorcode','unknown')}")
        return d

    def refresh_master(self,required):
        try:
            req=urllib.request.Request(MASTER,headers={"User-Agent":"Mozilla/5.0"})
            with self.opener.open(req,timeout=90) as r: rows=json.load(r)
        except (OSError,ValueError):raise RuntimeError("Could not load Angel One instrument master; no paper orders") from None
        m={}
        for row in rows:
            if str(row.get("exch_seg","")).upper() not in {"NSE","NSE_CM"}:continue
            s=str(row.get("symbol","")); token=str(row.get("token",""))
            if s.endswith("-EQ") and s[:-3] in required and token.isdigit():
                m.setdefault(s[:-3],set()).add(token)
        self.tokens={s:next(iter(ts)) for s,ts in m.items() if len(ts)==1}
        return sorted(set(required)-self.tokens.keys())

    def quotes(self,symbols):
        inv={self.tokens[s]:s for s in symbols if s in self.tokens}
        out={}
        ids=list(inv)
        for i in range(0,len(ids),50):
            time.sleep(max(0,1.05-(time.monotonic()-self.last_request)))
            self.last_request=time.monotonic()
            data=self._post("/rest/secure/angelbroking/market/v1/quote/",
                            {"mode":"FULL","exchangeTokens":{"NSE":ids[i:i+50]}})["data"]
            for r in data.get("fetched",[]):
                try:
                    s=inv[str(r["symbolToken"])]
                    if r["tradingSymbol"]!=s+"-EQ":continue
                    buy=r["depth"]["buy"][0];sell=r["depth"]["sell"][0]
                    out[s]=Quote(s,float(r["ltp"]),float(buy["price"]),float(sell["price"]),
                                 timestamp(r["exchFeedTime"]),timestamp(r["exchTradeTime"]),
                                 int(buy["quantity"]),int(sell["quantity"]))
                except (KeyError,ValueError,TypeError,IndexError):continue
        return out
