import pytest
from fastapi.testclient import TestClient

from overheat.api import create_app
from overheat.config import Settings
from overheat.data import SyntheticProvider
from overheat.directory import Directory


@pytest.fixture()
def client(model, tmp_path):
    csv = tmp_path / "t.csv"
    csv.write_text("symbol,name,exchange,sector,industry,market_cap\nNA,Nano Labs Ltd Class A Ordinary Shares,NASDAQ,Tech,x,1\n"
                   "ABR^D,Preferred,NYSE,Fin,x,1\nBRK/B,Berkshire Hathaway Class B,NYSE,Fin,x,1\nAAPL,Apple Inc. Common Stock,NASDAQ,Tech,x,1\n")
    return TestClient(create_app(Settings(rate_limit_per_minute=1000), SyntheticProvider(), model, Directory(csv)))


def test_health_and_model_info(client):
    assert client.get("/api/health").json()["model_loaded"] is True
    info = client.get("/api/model").json()
    assert info["meta"]["synthetic"] is True and len(info["bands"]) == 5 and len(info["cloud"]) > 100


def test_analyze_payload_contract(client):
    r = client.get("/api/analyze/bubl?years=2")
    assert r.status_code == 200
    j = r.json()
    n = len(j["series"]["dates"])
    assert all(len(j["series"][k]) == n for k in ("close", "ma50", "ma200", "rsi", "score"))
    assert j["score"]["band"]["id"] == "extreme" and 0 <= j["score"]["value"] <= 100
    assert {f["id"] for f in j["features"]} == {"rsi", "ma_ratio", "accel", "volatility", "max_drawdown"}
    assert len(j["trajectory"]) == 60 and j["data_source"] == "Synthetic demo data" and j["live_data"] is False
    assert j["calibration"]["band"]["band"] == "extreme"
    assert j["series"]["dates"][-1] == j["asof"]


def test_chart_window_matches_requested_years(client):
    one = client.get("/api/analyze/CALM?years=1").json()["series"]["dates"]
    three = client.get("/api/analyze/CALM?years=3").json()["series"]["dates"]
    assert 240 <= len(one) <= 270 and 740 <= len(three) <= 790
    assert client.get("/api/analyze/CALM?years=1").json()["score"]["value"] == client.get("/api/analyze/CALM?years=3").json()["score"]["value"]


def test_crash_is_not_called_overheated(client):
    j = client.get("/api/analyze/CRSH").json()
    assert j["score"]["capped"] and j["score"]["value"] <= 15
    assert "downward direction" in j["considerations"][0]


@pytest.mark.parametrize("path,status", [
    ("/api/analyze/bad$ticker", 422), ("/api/analyze/AAPL?years=9", 422), ("/api/analyze/AAPL?years=0", 422), ("/api/analyze/%3Cscript%3E", 422),
])
def test_bad_input_uses_one_error_shape(client, path, status):
    r = client.get(path)
    assert r.status_code == status and set(r.json()["error"]) == {"code", "message"}


def test_search_handles_NA_ticker_slash_symbols_and_skips_preferreds(client):
    assert client.get("/api/search?q=NA").json()["results"][0]["symbol"] == "NA"
    assert client.get("/api/search?q=berkshire").json()["results"][0]["symbol"] == "BRK-B"
    assert client.get("/api/search?q=ABR").json()["results"] == []
    assert client.get("/api/search?q=").json()["results"] == []


def test_search_ranks_name_prefix_above_name_contains(model, tmp_path):
    csv = tmp_path / "t.csv"
    csv.write_text("symbol,name,exchange,sector,industry,market_cap\nBNGO,Bionano Genomics Inc.,NASDAQ,x,x,1\nNBTX,Nanobiotix S.A.,NASDAQ,x,x,1\nNANO,Nano Dimension,NASDAQ,x,x,1\nZZ,Nano Labs,NASDAQ,x,x,1\n")
    symbols = [r["symbol"] for r in Directory(csv).search("nano")]
    assert symbols[0] == "NANO"                       # symbol prefix first
    assert set(symbols[1:3]) == {"NBTX", "ZZ"}        # then names that start with the query
    assert symbols[-1] == "BNGO"                      # names that merely contain it last


def test_rate_limit(model, tmp_path):
    c = TestClient(create_app(Settings(rate_limit_per_minute=3), SyntheticProvider(), model, Directory(tmp_path / "none.csv")))
    codes = [c.get("/api/analyze/CALM").status_code for _ in range(5)]
    assert codes[:3] == [200, 200, 200] and codes[3:] == [429, 429]
    assert c.get("/api/analyze/CALM").json()["error"]["code"] == "HTTP429"


def test_security_headers_and_spa_routes(client):
    r = client.get("/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert "script-src 'self'" in r.headers["content-security-policy"] and r.headers["x-content-type-options"] == "nosniff"
    assert client.get("/stock/NVDA").status_code == 200
    assert client.get("/api/health").headers["cache-control"] == "no-store"


def test_missing_model_degrades_cleanly(tmp_path):
    c = TestClient(create_app(Settings(model_path=tmp_path / "nope.joblib"), SyntheticProvider(), None, Directory(tmp_path / "none.csv")))
    assert c.get("/api/health").status_code == 503
    r = c.get("/api/analyze/AAPL")
    assert r.status_code == 503 and "train" in r.json()["error"]["message"].lower()


def test_synthetic_model_refused_for_live_data(model, tmp_path):
    class Live(SyntheticProvider):
        is_live = True
    c = TestClient(create_app(Settings(), Live(), model, Directory(tmp_path / "none.csv")))
    assert c.get("/api/health").status_code == 503
    assert "synthetic" in c.get("/api/analyze/AAPL").json()["error"]["message"].lower()
