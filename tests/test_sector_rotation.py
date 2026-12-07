"""
Test Suite for Real-Time Sector Rotation & Institutional Flow Heatmap (sector_rotation.py)
"""

import unittest
import pandas as pd
import numpy as np
from sector_rotation import (
    get_sector_for_symbol,
    calculate_mansfield_rs,
    get_sector_tailwind_score,
    get_sector_rotation_heatmap,
    SECTOR_UNIVERSE
)


class TestSectorRotation(unittest.TestCase):

    def test_01_stock_to_sector_mapping(self):
        """Verify accurate stock to sector classification."""
        self.assertEqual(get_sector_for_symbol("TATASTEEL"), "NIFTY METAL")
        self.assertEqual(get_sector_for_symbol("TATASTEEL.NS"), "NIFTY METAL")
        self.assertEqual(get_sector_for_symbol("TCS"), "NIFTY IT")
        self.assertEqual(get_sector_for_symbol("MARUTI.NS"), "NIFTY AUTO")
        self.assertEqual(get_sector_for_symbol("HDFCBANK"), "NIFTY BANK")
        self.assertEqual(get_sector_for_symbol("SBIN"), "NIFTY PSU BANK")
        self.assertEqual(get_sector_for_symbol("SUNPHARMA"), "NIFTY PHARMA")
        self.assertEqual(get_sector_for_symbol("ITC"), "NIFTY FMCG")
        self.assertEqual(get_sector_for_symbol("DLF"), "NIFTY REALTY")
        self.assertEqual(get_sector_for_symbol("RELIANCE"), "NIFTY ENERGY")
        self.assertEqual(get_sector_for_symbol("LT"), "NIFTY INFRA")
        self.assertEqual(get_sector_for_symbol("MCX"), "NIFTY FIN SERVICE")
        self.assertEqual(get_sector_for_symbol("ZEEL"), "NIFTY MEDIA")

    def test_02_mansfield_rs_quadrants(self):
        """Verify mathematical calculation of Mansfield RS and 4-quadrant rotation."""
        dates = pd.date_range("2026-01-01", periods=35, freq="B")

        # Case A: Outperforming & Accelerating -> LEADING
        bench_a = pd.Series([100.0] * 35, index=dates)
        # Sector steadily climbs above base
        sector_vals = [100.0] * 20 + [102.0, 103.0, 104.0, 105.0, 106.0, 107.0, 108.0, 109.0, 110.0, 112.0, 114.0, 116.0, 118.0, 120.0, 122.0]
        sector_a = pd.Series(sector_vals, index=dates)

        mrs, dmrs, quad = calculate_mansfield_rs(sector_a, bench_a, period=20)
        self.assertGreater(mrs, 0)
        self.assertGreaterEqual(dmrs, 0)
        self.assertEqual(quad, "LEADING")

        # Case B: Underperforming & Deteriorating -> LAGGING
        sector_lag = [100.0] * 20 + [98.0, 97.0, 96.0, 95.0, 94.0, 93.0, 92.0, 91.0, 90.0, 88.0, 86.0, 84.0, 82.0, 80.0, 78.0]
        sector_b = pd.Series(sector_lag, index=dates)
        mrs_l, dmrs_l, quad_l = calculate_mansfield_rs(sector_b, bench_a, period=20)
        self.assertLess(mrs_l, 0)
        self.assertLessEqual(dmrs_l, 0)
        self.assertEqual(quad_l, "LAGGING")

    def test_03_sector_tailwind_confidence_adjustment(self):
        """Verify tailwind filter applies +15 for Leading, -20 for Lagging, +5 for Improving, -5 for Weakening."""
        mock_data = {
            "sectors": [
                {"name": "NIFTY METAL", "quadrant": "LEADING", "mansfield_rs": 2.5, "dmrs_velocity": 1.1},
                {"name": "NIFTY IT", "quadrant": "LAGGING", "mansfield_rs": -3.2, "dmrs_velocity": -1.5},
                {"name": "NIFTY AUTO", "quadrant": "IMPROVING", "mansfield_rs": -0.8, "dmrs_velocity": 0.9},
                {"name": "NIFTY FMCG", "quadrant": "WEAKENING", "mansfield_rs": 1.4, "dmrs_velocity": -0.6}
            ]
        }

        # Metal breakout: +15 boost
        metal_res = get_sector_tailwind_score("TATASTEEL", sector_data=mock_data)
        self.assertEqual(metal_res["confidence_adjustment"], 15)
        self.assertEqual(metal_res["quadrant"], "LEADING")
        self.assertIn("Strong Sector Tailwind", metal_res["reasoning"])

        # IT breakout: -20 penalty
        it_res = get_sector_tailwind_score("INFY", sector_data=mock_data)
        self.assertEqual(it_res["confidence_adjustment"], -20)
        self.assertEqual(it_res["quadrant"], "LAGGING")
        self.assertIn("Severe Sector Headwind", it_res["reasoning"])

        # Auto breakout: +5 boost
        auto_res = get_sector_tailwind_score("MARUTI", sector_data=mock_data)
        self.assertEqual(auto_res["confidence_adjustment"], 5)
        self.assertEqual(auto_res["quadrant"], "IMPROVING")

        # FMCG breakout: -5 penalty
        fmcg_res = get_sector_tailwind_score("ITC", sector_data=mock_data)
        self.assertEqual(fmcg_res["confidence_adjustment"], -5)
        self.assertEqual(fmcg_res["quadrant"], "WEAKENING")

    def test_04_sector_universe_completeness(self):
        """Verify all 12 NSE sectors are registered with valid symbols and metadata."""
        self.assertEqual(len(SECTOR_UNIVERSE), 12)
        required_keys = ["symbol", "fallback", "description", "icon"]
        for name, meta in SECTOR_UNIVERSE.items():
            for rk in required_keys:
                self.assertIn(rk, meta)
                self.assertTrue(len(meta[rk]) > 0)


if __name__ == "__main__":
    unittest.main()
