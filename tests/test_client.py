"""存取層：網站回應異常時要能辨認，而且診斷資訊不能洩漏內容。"""
import httpx
import pytest
from transferit._api import MegaAPIError

import client as C
import engine as E

GOOD = {"h": "FILE0000", "p": "ROOT", "t": 0, "s": 5, "ts": 1, "k": [1] * 8, "name": "機密檔名.zip"}
ROOT = {"h": "ROOT", "p": "", "t": 1, "s": None, "ts": 1, "k": [1] * 4, "name": "根"}


class Fake:
    def __init__(self, **k):
        self.__dict__.update({n: (lambda *a, _v=v, **kw: self.give(_v)) for n, v in k.items()})

    @staticmethod
    def give(v):
        if isinstance(v, Exception):
            raise v
        return v

    def close(self):
        pass


def test_files():
    sub = {**ROOT, "h": "DIR", "p": "ROOT", "name": "a/b"}
    files, token = C.Client(Fake(fetch_transfer=([ROOT, sub, {**GOOD, "p": "DIR"}], "tok"))).files("x")
    assert token == "tok" and files[0]["dirs"] == ["a/b"] and files[0]["name"] == "機密檔名.zip"


@pytest.mark.parametrize("result", [
    ([], None), ([{"id": 1}], None), ([ROOT, {**GOOD, "k": []}], None), ([ROOT, {**GOOD, "s": "5"}], None),
    MegaAPIError("fetch returned unexpected: 機密"), MegaAPIError(code=-99), KeyError("k"), ValueError("機密")])
def test_unexpected_answers_are_reported_as_site_change(result):
    c = C.Client(Fake(fetch_transfer=result))
    with pytest.raises(C.ChangedError, match="改版"):
        c.files("x")
    assert "讀取檔案清單" in c.journal.text() and "機密" not in c.journal.text()


@pytest.mark.parametrize("code,text", [(-8, "已過期"), (-9, "找不到"), (-14, "需要下載密碼")])
def test_known_errors_are_not_site_changes(code, text):
    with pytest.raises(C.SiteError, match=text) as e:
        C.Client(Fake(fetch_transfer=MegaAPIError(code=code))).files("x")
    assert not isinstance(e.value, C.ChangedError) and e.value.code == code


def test_network_errors_pass_through():
    with pytest.raises(httpx.ConnectError):
        C.Client(Fake(get_download_url=httpx.ConnectError("https://secret.example/abc"))).url("x", "h", None)


def test_shape_has_no_content():
    text = C.shape({"g": "https://secret", "檔名機密": 1, "list": [{"n": "機密"}]})
    assert "secret" not in text and "機密" not in text and "g:str" in text


def test_only_client_touches_private_modules():
    from pathlib import Path
    root = Path(C.__file__).parent
    assert [p.name for p in root.glob("*.py") if "transferit._" in p.read_text(encoding="utf-8")] == ["client.py"]
    assert E.Client is C.Client
