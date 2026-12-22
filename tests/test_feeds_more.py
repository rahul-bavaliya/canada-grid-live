from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from backend import feeds_more as m
from backend.feeds import FEEDS


def test_fortisalberta_times_are_utc():
    f = m.parse_fortisalberta({"features": [{"geometry": {"type": "Point", "coordinates": [-113.6, 53.6]}, "properties": {
        "CustomersAffected": 26, "IsPlanned": 1, "Status": "Restoration in Progress", "Reason": "Maintenance",
        "OutageStart": "2026-12-22T16:00:45", "EstimatedRestore": "2026-12-22T22:00:00", "Number": "20741629"}}]})[0]["properties"]
    assert f["planned"] and f["start"] == "2026-12-22T16:00:45+00:00" and f["id"] == "fortisalberta-20741629"


def test_oms_xml():
    x = "<R><OMSCASES><AVGLONG>-119.5</AVGLONG><AVGLAT>49.5</AVGLAT><CURCUST>12</CURCUST><PLANNED>0</PLANNED><OUTTIME>2026-12-22 08:05 AM</OUTTIME></OMSCASES></R>"
    p = m.parse_oms(x)[0]["properties"]
    assert p["customers"] == 12 and p["start"] == datetime(2026, 12, 22, 8, 5, tzinfo=ZoneInfo("America/Vancouver")).isoformat() and p["etr"] is None


def test_nbpower_groups_transformers():
    row = lambda i, x, n: {"geometry": {"coordinates": [x, 46.0]}, "properties": {"Incident_ID": i, "CustEff": n}}
    out = m.parse_nbpower([row("A", -66.0, 3), row("A", -66.2, 4), row("B", -65.0, 1)])
    assert [(o["properties"]["customers"], round(o["geometry"]["coordinates"][0], 1)) for o in out] == [(7, -66.1), (1, -65.0)]


def test_odin_sums_by_county_and_drops_stale_and_duplicates():
    now = datetime(2026, 12, 22, 17, tzinfo=timezone.utc)
    row = lambda name, n, ert="2026-12-22T22:00:00Z": {"name": name, "metersaffected": n, "communitydescriptor": "48201", "county": "Harris", "state": "Texas",
        "reportedstarttime": "2026-12-22T10:00:00+00:00", "estimatedrestorationtime": '{"ert": "%s"}' % ert, "cause": "Wire down", "centroid": {"lon": -95.4, "lat": 29.9}}
    out = m.parse_odin([row("CENTERPOINT ENERGY,1", 10), row("CENTERPOINT ENERGY,1", 5), row("CENTERPOINT ENERGY,1", 900, "2026-12-08T22:00:00Z"),
                        row("SOUTHERN CALIFORNIA EDISON CO,17609", 7), row("Duke Energy Florida,2", 7)], now)
    assert len(out) == 1
    p = out[0]["properties"]
    assert p["customers"] == 15 and p["utility"] == "Centerpoint Energy" and p["area"] == "Harris County, Texas" and p["damage"]


def test_kubra_items_and_tiles():
    it = {"desc": {"cause": {"EN-US": "Tree Contact"}, "cluster": False, "cust_a": {"val": 4, "masked": True}, "etr": "ETR-NULL"}, "geom": {"p": ["a|jyGl`wnJ"]}}
    p = m.parse_kubra([it], "x")[0]["properties"]
    assert p["cause"] == "Tree Contact" and p["customers_text"] == "Fewer than 5" and p["etr"] is None
    keys = m.tile_keys((-79.65, 43.58, -79.1, 43.86), 8)
    assert keys and all(len(k) == 8 and set(k) <= set("0123") for k in keys)


def test_feed_ids_unique():
    ids = [f.id for f in FEEDS + m.MORE_FEEDS]
    assert len(ids) == len(set(ids)) == 20


def test_enmax_drops_restored_and_reads_ids():
    row = {"longitude": -114.0, "latitude": 51.0, "customersAffected": 10, "outageStart": "2026-12-22T10:13:21"}
    got = m.parse_enmax([row | {"incidentID": "a", "areasAffected": "Rundle", "status": " ", "isPlanned": True, "state": "open"},
                            row | {"incidentID": "b", "status": "Power Restored", "state": "closed"}])
    assert [x["properties"]["id"] for x in got] == ["enmax-a"]
    assert got[0]["properties"]["planned"] and got[0]["properties"]["area"] == "Rundle" and got[0]["properties"]["status"] is None


def test_planned_later_and_stale_feeds():
    from backend.feeds import Feed, feed_row, outage, upcoming
    now = 1797960000
    iso = lambda s: datetime.fromtimestamp(now + s, timezone.utc).isoformat()
    f = Feed("x", "X", "Y", None, features=[outage("x", 1, None, "point", start=iso(86400), as_of=iso(-80000)),
                                          outage("x", 2, None, "point", start=iso(-60))])
    assert [upcoming(x, now) for x in f.features] == [True, False]
    row = feed_row(f, now)
    assert (row["count"], row["upcoming"], row["stale"]) == (1, 1, True)
