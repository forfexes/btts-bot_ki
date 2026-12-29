"""Chronological calibration/holdout contract; no external data or artifacts."""
import unittest
from unittest.mock import patch
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.calibration import CalibratedClassifierCV
import train_model as m

def samples(days=15, per_day=8):
    dates=np.repeat(pd.date_range("2026-01-01",periods=days,freq="D").values,per_day)
    y=np.arange(len(dates)) % 2
    X=np.column_stack([np.arange(len(dates)), y])
    return X,y,dates

class T(unittest.TestCase):
    def test_failed_evaluation_never_reaches_production_fit(self):
        _, y, dates = samples(days=20, per_day=10)
        match = pd.DataFrame({c: np.arange(len(y), dtype=float) for c in m.FEATURE_COLS})
        match["target"] = y
        prop = pd.DataFrame({c: np.arange(len(y), dtype=float)+1 for c in m.PLAYER_FEATURE_COLS})
        prop["shots"] = y
        prop["shots__reported"] = True
        for report in (None, (None, None, 40), (float("nan"), .7, 40), (.1, float("inf"), 40)):
            match["date"] = dates if report else dates[0]
            prop["match_date"] = match["date"]
            with self.subTest(report=report), patch.object(m, "_safe_fit_classifier") as fit, patch.object(
                    m, "_honest_holdout", **({"return_value": report} if report else {"wraps": m._honest_holdout})):
                for model, meta in (m.train_model(match, "target", "match"),
                                    m.train_player_prop_model(prop, "shots", .5, "prop")):
                    self.assertIsNone(model)
                    self.assertTrue(meta["skipped"])
                    self.assertNotIn("eval", meta)
                fit.assert_not_called()

    def test_expanding_calibration_day_disjoint_both_classes(self):
        X,y,dates=samples()
        cv=m._day_calibration_cv(y,dates,3)
        self.assertEqual(len(cv),3)
        for fit,cal in cv:
            self.assertLess(dates[fit].max(),dates[cal].min())
            self.assertFalse(set(fit)&set(cal))
            self.assertEqual(set(y[fit]),{0,1}); self.assertEqual(set(y[cal]),{0,1})
            self.assertFalse(set(dates[fit])&set(dates[cal]))
            for day in np.unique(dates[cal]):
                self.assertEqual(set(np.flatnonzero(dates==day)),set(cal[dates[cal]==day]))
        self.assertLess(cv[0][1].max(),cv[1][1].min())

    def test_holdout_boundary_moves_before_whole_date(self):
        X,y,dates=samples(days=7,per_day=12)
        split=m._day_holdout_split(dates,len(X))
        self.assertEqual(split,60)
        self.assertLess(dates[split-1],dates[split])
        self.assertEqual(len(X)-split,24)

    def test_holdout_timestamp_resolution_independent(self):
        X,y,dates=samples(days=7,per_day=12)
        for unit in ("s", "ms", "us", "ns"):
            with self.subTest(unit=unit):
                converted=pd.DatetimeIndex(dates).as_unit(unit)
                self.assertEqual(m._day_holdout_split(converted,len(X)),60)
                self.assertLess(converted[59],converted[60])

    def test_unknown_unsorted_one_day_no_cv_or_holdout(self):
        X,y,dates=samples()
        for bad in (None, dates[::-1], dates[:1], np.repeat(dates[0],len(dates)), np.repeat(np.datetime64("NaT"),len(dates))):
            self.assertEqual(m._day_calibration_cv(y,bad,2),[])
            self.assertIsNone(m._day_holdout_split(bad,len(X)))
            self.assertEqual(m._honest_holdout(LogisticRegression(),X,y,"unknown",fixture_dates=bad),(None,None,0))

    def test_one_sided_calibration_fallback_without_shuffle(self):
        X,y,dates=samples()
        y[:40]=0
        y[40:80]=1
        y[80:]=0
        self.assertEqual(m._day_calibration_cv(y,dates,2),[])
        model=m._safe_fit_classifier(LogisticRegression(max_iter=1000),X,y,"rare",fixture_dates=dates)
        self.assertIsInstance(model,LogisticRegression)
        self.assertEqual(model.predict_proba(X[:2]).shape,(2,2))

    def test_real_sklearn_calibration_and_holdout(self):
        X,y,dates=samples()
        model=m._safe_fit_classifier(LogisticRegression(max_iter=1000),X,y,"fit",fixture_dates=dates)
        self.assertIsInstance(model,CalibratedClassifierCV)
        self.assertEqual(model.predict_proba(X[:2]).shape,(2,2))
        brier,auc,n=m._honest_holdout(LogisticRegression(max_iter=1000),X,y,"fit",fixture_dates=dates)
        self.assertEqual(n,24);self.assertTrue(0 <= brier <= 1); self.assertTrue(0 <= auc <= 1)

    def test_holdout_clones_and_never_receives_eval_date(self):
        X,y,dates=samples(days=7,per_day=12)
        original=LogisticRegression()
        def fit(clone,xx,yy,name,**kw):
            self.assertIsNot(clone,original)
            self.assertEqual(len(xx),60)
            self.assertLess(kw["fixture_dates"].max(),pd.Timestamp(dates[60],tz="UTC"))
            return clone.fit(xx,yy)
        with patch.object(m,"_safe_fit_classifier",side_effect=fit) as called:
            brier,auc,n=m._honest_holdout(original,X,y,"test",fixture_dates=dates)
        self.assertEqual(n,24); self.assertIsNotNone(brier); called.assert_called_once()
        self.assertFalse(hasattr(original,"coef_"))

    def test_actual_match_and_player_training_pass_correct_dates_and_rates(self):
        _,y,dates=samples(days=17,per_day=8)
        # Isolate evaluation in this entrypoint regression; real sklearn fit is above.
        seen=[]
        def holdout(base,X,y,name,**kw):
            days=kw["fixture_dates"]; split=m._day_holdout_split(days,len(X))
            seen.append((len(X)-split,round(float(np.mean(y[split:])),3)))
            return .1,.8,len(X)-split
        def fit(base,X,y,name,**kw):
            self.assertIsNotNone(kw["fixture_dates"])
            return base
        match=pd.DataFrame({c:np.arange(len(y),dtype=float) for c in m.FEATURE_COLS})
        match["date"]=dates;match["target"]=y
        prop=pd.DataFrame({c:np.arange(len(y),dtype=float)+1 for c in m.PLAYER_FEATURE_COLS})
        prop["match_date"]=dates;prop["shots"]=y;prop["shots__reported"]=True
        with patch.object(m.xgb,"XGBClassifier",return_value=LogisticRegression()), patch.object(m,"_honest_holdout",side_effect=holdout),patch.object(m,"_safe_fit_classifier",side_effect=fit):
            _,meta=m.train_model(match,"target","match")
            _,pmeta=m.train_player_prop_model(prop,"shots",0.5,"player")
        for info,(n,rate) in zip((meta,pmeta),seen):
            self.assertEqual(info["holdout_samples"],n);self.assertEqual(info["positive_rate"],rate)
            self.assertEqual(info["holdout_partition"],"fixture_day")

if __name__=="__main__":
    unittest.main()
