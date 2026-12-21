"""Place an outbound call with Twilio and stream its audio to our websocket (Media Streams)."""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable
from xml.sax.saxutils import quoteattr


def stream_twiml(ws_url: str, params: dict[str, str]) -> str:
    inner = "".join(f"<Parameter name={quoteattr(k)} value={quoteattr(v)}/>" for k, v in params.items())
    return f"<Response><Connect><Stream url={quoteattr(ws_url)}>{inner}</Stream></Connect></Response>"


def create_call(account_sid: str, auth_token: str, from_number: str, to_number: str, ws_url: str,
                params: dict[str, str], time_limit_s: int,
                opener: Callable = urllib.request.urlopen) -> str:
    """Returns the Twilio call SID. TimeLimit makes Twilio hang up even if our side hangs."""
    if not ws_url.startswith("wss://"):
        raise ValueError("PUBLIC_WS_URL must be a wss:// address that Twilio can reach.")
    form = urllib.parse.urlencode({
        "To": to_number,
        "From": from_number,
        "Twiml": stream_twiml(ws_url, params),
        "TimeLimit": str(time_limit_s),
    }).encode()
    auth = base64.b64encode(f"{account_sid}:{auth_token}".encode()).decode()
    req = urllib.request.Request(
        f"https://api.twilio.com/2010-04-01/Accounts/{urllib.parse.quote(account_sid)}/Calls.json",
        data=form, headers={"Authorization": f"Basic {auth}"}, method="POST")
    try:
        with opener(req, timeout=30) as resp:
            body = json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Twilio refused the call ({exc.code}): {exc.read().decode(errors='replace')[:300]}") from exc
    return body["sid"]
