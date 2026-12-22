import asyncio

from backend import official as o

BOX_HOUSE = (50.4458617, -104.5682109)
P = lambda i, pts, **a: {"attributes": {"OBJECTID": i, "STATUS": "Existing", **a}, "geometry": {"paths": [pts]}}
# Shapes and field values as served by SaskPower for this block.
PRIMARY = [P(1, [[-104.568149, 50.446015], [-104.568626, 50.446015]], NOMINAL_VOLTAGE="25 KV", FEEDER_NAME="PHS-576"),
           P(2, [[-104.567664, 50.446015], [-104.568149, 50.446015]], NOMINAL_VOLTAGE="25 KV", FEEDER_NAME="PHS-576"),
           P(3, [[-104.5, 50.4], [-104.6, 50.4]], NOMINAL_VOLTAGE="25 KV", FEEDER_NAME="X", ) | {"attributes": {"OBJECTID": 3, "STATUS": "Retired"}}]
SECONDARY = [P(10, [[-104.568149, 50.446033], [-104.568248, 50.445744]], NOMINAL_VOLTAGE="0 V", USAGE="Service"),
             P(11, [[-104.568505, 50.445744], [-104.568626, 50.446033]], NOMINAL_VOLTAGE="0 V", USAGE="Service"),
             P(12, [[-104.567664, 50.446033], [-104.568149, 50.446033]], NOMINAL_VOLTAGE="0 V", USAGE="Secondary")]


class Client:
    def __init__(self, fail=()):
        self.calls, self.fail = [], fail

    async def get(self, url, params, timeout):
        self.calls.append((url, params))
        rows = PRIMARY if "Primary" in url else SECONDARY if "Secondary" in url else []
        if any(f in url for f in self.fail):
            data = {"error": {"code": 500, "message": "down"}}
        else:
            k = params.get("resultOffset", 0)
            data = {"features": rows if k == 0 else []}

        class R:
            raise_for_status = staticmethod(lambda: None)
            json = staticmethod(lambda: data)
        return R


def test_voltage_and_retired():
    assert (o.kilovolts("25 KV"), o.kilovolts("0 V"), o.kilovolts("14.4 kV"), o.kilovolts(None)) == (25, None, 14.4, None)
    assert o.to_feature(o.SK_PRIMARY, PRIMARY[2]) is None


def test_tile_layers_by_zoom():
    n = 2 ** 14
    x, y = int((-104.568 + 180) / 360 * n), 5571
    b = o.tile_box(14, x, y)
    assert b[0] < -104.568 < b[2]
    c = Client()
    t = asyncio.run(o.fetch_tile(c, 14, x, y))
    assert {f["properties"]["kind"] for f in t["features"]} == {"primary", "secondary", "service"} and t["complete"]
    c = Client()
    asyncio.run(o.fetch_tile(c, 12, x >> 2, y >> 2))
    assert not any("Secondary" in u or "Pole" in u for u, _ in c.calls)
    assert not any("POLE_CONDITION" in p.get("outFields", "") for _, p in c.calls)


def test_failed_layer_is_reported_not_hidden():
    t = asyncio.run(o.fetch_tile(Client(fail=["Secondary"]), 14, int((-104.568 + 180) / 360 * 2 ** 14), 5571))
    assert t["failed"] == ["SaskPower"] and not t["complete"] and t["features"]


def test_house_uses_its_own_service_wire():
    r = asyncio.run(o.house_connection(Client(), *BOX_HOUSE, [{"name": "S", "coordinates": [-104.5677, 50.4461]}]))
    assert r["quality"] == "official" and r["drop_real"]
    assert r["drop"][0] == [-104.568248, 50.445744] and r["drop"][-1] == [-104.568149, 50.446033]
    assert r["line"] == {"name": "Feeder PHS-576", "operator": "SaskPower", "voltage": "25000"}
    assert len(r["feeder"]) == 2 and r["substation"]["name"] == "S"


def test_outside_coverage():
    assert asyncio.run(o.house_connection(Client(), 43.65, -79.38, [])) is None


def test_us_and_ontario_shapes():
    pge = next(s for s in o.SOURCES if s.id == "us-pge")
    row = {"attributes": {"FeederName": "OAKLAND 1101", "voltage_kv": 12}, "geometry": {"paths": [[[-122.1, 37.1], [-122.2, 37.2]]]}}
    a, b = o.to_feature(pge, row), o.to_feature(pge, row)
    assert a["properties"]["feeder"] == "OAKLAND 1101" and a["properties"]["voltage"] == 12 and a["properties"]["id"] == b["properties"]["id"]
    on = next(s for s in o.SOURCES if s.id == "on-oeb")
    f = o.to_feature(on, {"attributes": {"ldc_name": "Toronto Hydro", "feeder_ltl_voltage_3ph": 13.8, "configuration": "Underground"},
                          "geometry": {"rings": [[[-79, 43], [-79.1, 43], [-79.1, 43.1], [-79, 43]]]}})
    assert f["geometry"]["type"] == "Polygon" and f["properties"]["owner"] == "Toronto Hydro" and f["properties"]["build"] == "Underground"


def test_source_ids_unique_and_probes_inside_box():
    assert len({s.id for s in o.SOURCES}) == len(o.SOURCES)
    for s in o.SOURCES:
        if s.probe:
            assert s.box[0] < s.probe[0] < s.box[2] and s.box[1] < s.probe[1] < s.box[3], s.id
