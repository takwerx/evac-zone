# SPDX-License-Identifier: AGPL-3.0-or-later
# Evac Zone -- an ATAK plugin
# Copyright (C) 2026 Andreas Johansson (TAKWERX)
#
# This program is free software: you can redistribute it and/or modify it under
# the terms of the GNU Affero General Public License as published by the Free
# Software Foundation, either version 3 of the License, or (at your option) any
# later version, with the additional permission in LICENSE-EXCEPTION.md.
#
# This program is distributed in the hope that it will be useful, but WITHOUT ANY
# WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE. See the GNU Affero General Public License for more details.
"""Checks on the built-in catalog (app/src/main/assets/catalog.json).

Run from the repo root:

    python3 -I -m unittest discover -s tests -v

Offline by default. With EVACZONE_LIVE=1 the Florida rows are also queried the
way the plugin queries them (Esri.query: outSR 4326, geometryPrecision 6,
maxAllowableOffset = the row's simplify), so a county that moves or renames its
service, or a row whose zones are too heavy for a phone, fails here first.
"""
import json
import os
import unittest
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CATALOG = os.path.join(ROOT, "app", "src", "main", "assets", "catalog.json")

# The most one source may download in a single query on a phone. The plugin reads
# the whole page into one string, then into a JSON tree; the Hillsborough 2026
# service at the old default (simplify 0.0001) is 15 MB and is what this stops.
MAX_PAGE_BYTES = 4 * 1024 * 1024

# What each Tampa Bay row must show, from the counties' own services.
FLORIDA = {
    "us-fl-hillsborough": {
        "county": "Hillsborough",
        "url": "https://services.arcgis.com/apTfC6SUmnNfnxuF/arcgis/rest/services/EvacuationZones2026/FeatureServer",
        "name_field": "ZONE",
        "zones": {"A", "B", "C", "D", "E"},
    },
    "us-fl-pinellas": {
        "county": "Pinellas",
        "url": "https://services.arcgis.com/f5HgUpxURgEzTccH/arcgis/rest/services/Evac_Levels_Dissolved/FeatureServer",
        "name_field": "EvacZone",
        "zones": {"A", "B", "C", "D", "E", "MOBILE HOME"},
    },
}


def load():
    with open(CATALOG, encoding="utf-8") as f:
        return json.load(f)


def sources():
    return {s["id"]: s for s in load()["sources"]}


class CatalogShape(unittest.TestCase):
    def test_format_and_ids(self):
        d = load()
        self.assertEqual(d["format"], 1)
        ids = [s["id"] for s in d["sources"]]
        self.assertEqual(len(ids), len(set(ids)), "duplicate source id")

    def test_every_url_is_https(self):
        # The plugin skips a plaintext row (Catalog.java); the catalog must not carry one.
        for s in load()["sources"]:
            self.assertTrue(s["url"].startswith("https://"), s["id"])
            for a in s.get("also", []):
                self.assertTrue(a["url"].startswith("https://"), s["id"])

    def test_county_rows_name_a_county_the_state_list_knows(self):
        d = load()
        for s in d["sources"]:
            if not s.get("co"):
                continue
            names = [c["n"] for c in d["counties"].get(s["st"], [])]
            self.assertIn(s["co"], names, s["id"])

    def test_bounds_sit_over_the_county(self):
        d = load()
        for s in d["sources"]:
            if not s.get("co") or not s.get("bounds"):
                continue
            box = [c["b"] for c in d["counties"][s["st"]] if c["n"] == s["co"]][0]
            south, west, north, east = s["bounds"]
            slack = 0.5
            self.assertGreaterEqual(south, box[0] - slack, s["id"])
            self.assertGreaterEqual(west, box[1] - slack, s["id"])
            self.assertLessEqual(north, box[2] + slack, s["id"])
            self.assertLessEqual(east, box[3] + slack, s["id"])


class TampaBay(unittest.TestCase):
    def test_rows_exist_and_point_at_the_county_services(self):
        have = sources()
        for sid, want in FLORIDA.items():
            self.assertIn(sid, have)
            s = have[sid]
            self.assertEqual(s["url"], want["url"], sid)
            self.assertEqual(s["co"], want["county"], sid)
            self.assertEqual(s["st"], "FL", sid)
            self.assertEqual(s["kind"], "static", sid)
            self.assertEqual(s["name_field"], want["name_field"], sid)
            self.assertEqual(s["geometry"], "polygon", sid)

    def test_hillsborough_is_not_the_staff_test_copy_or_the_2023_service(self):
        # The _2026Final copy belongs to a staff account and says "for testing web
        # performance"; the 2023 service is 834 hand-cut pieces. Neither is the row.
        url = sources()["us-fl-hillsborough"]["url"]
        self.assertNotIn("_2026Final", url)
        self.assertNotIn("2023", url)

    def test_big_zones_are_simplified_for_a_phone(self):
        # Both services are cut from parcels: a million points unsimplified.
        for sid in FLORIDA:
            s = sources()[sid]
            self.assertGreaterEqual(s.get("simplify", 0), 0.0002, sid)
            self.assertLessEqual(s["simplify"], 0.005, sid)  # zone edges stay within about 500 m

    def test_refresh_is_daily_for_a_map_without_status(self):
        for sid in FLORIDA:
            self.assertEqual(sources()[sid]["status_field"], "", sid)
            self.assertGreaterEqual(sources()[sid]["refresh_min"], 1440, sid)


def get_json(url, params):
    full = url + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(full, timeout=120) as r:
        return r.read()


@unittest.skipUnless(os.environ.get("EVACZONE_LIVE") == "1", "set EVACZONE_LIVE=1 to query the counties")
class TampaBayLive(unittest.TestCase):
    def test_zone_names_and_page_size_as_the_plugin_asks(self):
        for sid, want in FLORIDA.items():
            s = sources()[sid]
            base = s["url"] + "/%d/query" % s["layer"]
            raw = get_json(base, {
                "where": s["where"], "outFields": "*", "outSR": 4326, "geometryPrecision": 6, "f": "json",
                "resultRecordCount": 1000, "resultOffset": 0, "maxAllowableOffset": s["simplify"]})
            self.assertLessEqual(len(raw), MAX_PAGE_BYTES, "%s page is %d bytes" % (sid, len(raw)))
            page = json.loads(raw)
            self.assertNotIn("error", page, sid)
            feats = page["features"]
            self.assertEqual(len(feats), s["features"], sid)
            self.assertFalse(page.get("exceededTransferLimit", False), sid)
            names = {f["attributes"][want["name_field"]].upper() for f in feats}
            self.assertEqual(names, want["zones"], sid)
            for f in feats:
                self.assertTrue(f["geometry"]["rings"], sid)


if __name__ == "__main__":
    unittest.main()
