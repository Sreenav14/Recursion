import unittest
import json

from research.evaluation import noaa_monthly_co, noaa_monthly_co2


class NOAA_CO2Tests(unittest.TestCase):
    def observations(self):
        return ("# NOAA public observations\nyear,month,decimal date,average,deseasonalized\n" +
                "".join(f"{2010 + i // 12},{i % 12 + 1},0,{350 + i},999\n" for i in range(60))).encode()

    def test_objective_keeps_gases_separate(self):
        prefix = "Forecast monthly NOAA Mauna Loa "
        for gas in ("CO₂", "CO2", "carbon dioxide"):
            self.assertTrue(noaa_monthly_co2.supports_objective(prefix + gas))
            self.assertFalse(noaa_monthly_co.supports_objective(prefix + gas))
        self.assertFalse(noaa_monthly_co2.supports_objective(prefix + "carbon monoxide"))
        self.assertTrue(noaa_monthly_co.supports_objective(prefix + "carbon monoxide"))

    def test_chronological_features_do_not_expose_development_targets(self):
        bundle = json.loads(noaa_monthly_co2.prepare_bundle(self.observations()))
        self.assertEqual(bundle["source"]["reference"], noaa_monthly_co2.SOURCE)
        train, dev = (bundle["features"][key] for key in ("training", "development"))
        cases = bundle["development_cases"]
        self.assertEqual((len(train), len(dev)), (36, 12))
        self.assertLess(train[-1]["sample_id"], dev[0]["sample_id"])
        self.assertTrue(all("target" not in row for row in dev))
        self.assertEqual([row["sample_id"] for row in dev], [row["sample_id"] for row in cases])
        self.assertEqual(dev[0]["features"][-1], 386)
        self.assertEqual(cases[0]["target"], 398)

    def test_invalid_source_is_rejected(self):
        raw = self.observations()
        for payload in (raw.replace(b"average", b"value"), raw + b"2014,12,0,409,999\n",
                        raw.replace(b",398,", b",NaN,")):
            with self.subTest(payload=payload[-25:]), self.assertRaises(ValueError):
                noaa_monthly_co2.prepare_bundle(payload)