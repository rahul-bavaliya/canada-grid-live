import asyncio
import json

from backend import feeds
from backend.trace import trace


def test_bchydro():
    row = dict(id=1, municipality="Hope", area="7500 block 3 HWY", cause="Wind storm", numCustomersOut=2,
               crewStatusDescription="Crew on-site", dateOff=1797892080000, crewEtr=1797913800000, showEtr=True,
               latitude=49.06, longitude=-120.76, polygon=[-120.769, 49.061, -120.768, 49.061, -120.768, 49.062])
    f = feeds.parse_bchydro([row])[0]
    assert f["geometry"]["coordinates"][0][0] == f["geometry"]["coordinates"][0][-1] == [-120.769, 49.061]
    assert f["properties"]["customers"] == 2 and f["properties"]["start"].startswith("2026-12-21T")


def test_hydroquebec():
    d = {"pannes": [[15, "2026-12-21 21:51:16", "2026-12-22 06:45:00", "P", "[-73.83, 45.63]", "L", "", "", "9034", ""]]}
    p = feeds.parse_hydroquebec(d)[0]["properties"]
    assert (p["customers"], p["status"], p["start"]) == (15, "Crew at work", "2026-12-21T21:51:16-05:00")


def test_manitoba_masked_count():
    fc = {"features": [{"geometry": {"type": "Polygon", "coordinates": []}, "properties":
          {"OBJECTID": 1, "NUM_CUST_NOPOWER": 1, "NUM_CUST_NOPOWERTXT": "Less than 5", "TIME_OF_OUTAGE": None}}]}
    assert feeds.parse_manitoba(fc)[0]["properties"]["customers_text"] == "Less than 5"


def test_saskpower_known_and_unknown_region():
    mk = lambda n: {"OutageId": 1, "Region": n, "Planned": "Planned", "Alerts": [{"Message": "Rescheduled"}]}
    a, b = feeds.parse_saskpower({"Outages": [mk("Meadow Lake"), mk("Somewhere New")]})
    assert a["geometry"]["coordinates"] == [-108.4347, 54.1242] and a["properties"]["planned"]
    assert b["geometry"] is None


def test_nspower():
    row = {"desc": {"cause": "High Winds and Snow", "cluster": False, "cust_a": {"masked": True, "val": 4},
                    "etr": "ETR-NULL", "start": "2026-12-21T02:56:27-0400"}, "geom": {"p": ["a|jyGl`wnJ"]}, "id": "1"}
    f = feeds.parse_nspower([row])[0]
    lon, lat = f["geometry"]["coordinates"]
    assert 43 < lat < 47.5 and -67 < lon < -59
    assert f["properties"]["customers_text"] == "Fewer than 5" and f["properties"]["etr"] is None


def test_one_dead_feed_does_not_hide_others():
    async def good(c): return [feeds.outage("a", 1, None, "point")]
    async def bad(c): raise OSError
    s = feeds.Store([feeds.Feed("a", "A", "X", good), feeds.Feed("b", "B", "Y", bad)])
    r = asyncio.run(s.snapshot(None))
    assert len(r["features"]) == 1 and [f["ok"] for f in r["feeds"]] == [True, False]


def way(i, nodes, coords, **tags):
    return {"type": "way", "id": i, "nodes": nodes, "tags": tags, "geometry": [{"lat": a, "lon": b} for a, b in coords]}


SUB = {"type": "way", "id": 9, "tags": {"power": "substation", "name": "Test Sub"},
       "bounds": dict(minlat=50.0098, maxlat=50.0102, minlon=-104.0002, maxlon=-103.9998)}


def test_trace_follows_line_to_substation():
    els = [way(1, [1, 2], [(50.0, -104.01), (50.0, -104.0)], power="minor_line", voltage="25000"),
           way(2, [2, 3], [(50.0, -104.0), (50.01, -104.0)], power="minor_line"),
           way(3, [7, 8], [(50.0005, -104.02), (50.0005, -103.9)], power="line", voltage="230000"), SUB]
    t = trace(50.0004, -104.005, els)
    assert t["quality"] == "traced" and t["substation"]["name"] == "Test Sub"
    assert t["line"]["voltage"] == "25000"          # not the closer 230 kV line
    assert 1350 < t["route_m"] < 1500 and 40 < t["drop_m"] < 48


def test_trace_degrades_honestly():
    lone = way(1, [1, 2], [(50.0, -104.01), (50.0, -104.0)], power="minor_line")
    assert trace(50.0004, -104.005, [lone, SUB])["quality"] == "line_only"
    assert trace(50.0004, -104.005, [SUB])["quality"] == "unmapped"
    assert trace(50.0004, -104.005, [])["substation"] is None
