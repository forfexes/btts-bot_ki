"""Standalone offline synthetic regression for native profile plan; no I/O beyond imports."""
from datetime import date,timedelta
import copy
import netrattler_native_profile_plan as module
import unittest
from unittest.mock import patch


class NativeProfilePlanTests(unittest.TestCase):
    def test_source_local_profile_cases(self):
        NS=vars(module)
        build=NS['build_source_local_profiles'];asof=date(2026,12,30)
        huge=10**10000
        assert not NS['_count'](huge) and not NS['_count'](-huge) and not NS['_count'](float('nan')) and not NS['_count'](True)
        assert not NS['_pid'](huge) and not NS['_pid'](True) and not NS['_pid']([])
        def fixture(p,n,day):
         f=('apif:' if p=='apif' else 'espn-')+str(n)
         c={'source':p,'match_id':f,'match_date':day.isoformat(),'league':'L','minutes':90,'shots':1,'shots_on':0,'fouls_committed':0}
         return [dict(c,player_id=1,player_name='Alpha',team='Home',opponent='Away',is_home=True),dict(c,player_id=2,player_name='Beta',team='Away',opponent='Home',is_home=False)]
        def receipt(p,n,day):return {'source':'apifootball' if p=='apif' else 'espn','event_id':str(n),'match_date':day.isoformat(),'league':'L','home_team':'Home','away_team':'Away','home_score':1,'away_score':0,'status':'FT' if p=='apif' else 'finished'}
        rows=[];results=[]
        for j in range(15):
         d=asof-timedelta(days=j+1)
         for p in ('apif','espn'):rows+=fixture(p,j+1,d);results.append(receipt(p,j+1,d))
        def prof(r=rows,s=results,complete=True):return build(r,s,as_of=asof,complete_snapshot=True,complete_results=complete)
        valid=prof();assert len(valid)==4 and all(x['native_date_final_count']==x['exact_display_context_final_count']==15 for x in valid)
        assert all(x['metric_measurements']['shots']['measured_count']==15 and x['metric_measurements']['tackles']['measured_count']==0 and not x['model_eligible'] and not x['settlement_eligible'] for x in valid)
        partial=copy.deepcopy(rows);partial[0]['shots']=None;partial[0]['fouls_committed']=None
        a=next(x for x in prof(partial,results[:-1]) if x['source']=='apif' and x['native_player_id']=='1');assert a['metric_measurements']['shots']['measured_count']==14 and a['metric_measurements']['shots']['values'][0] is None
        assert next(x for x in prof(partial,results[:-1]) if x['source']=='espn' and x['native_player_id']=='1')['native_date_final_count']==14
        assert all(x['native_date_final_count']==0 for x in prof(complete=False))
        for k,v,n in [('is_home',False,2),('minutes',0,3),('shots_on',2,3),('source',[],2),('player_id',huge,2),('minutes',huge,3)]:
         b=copy.deepcopy(rows);b[0][k]=v;assert len(prof(b))==n,(k,len(prof(b)))
        b=copy.deepcopy(rows);b.append(dict(b[0],shots=2));assert len(prof(b))==3
        b=copy.deepcopy(rows);b+=fixture('apif',999,asof-timedelta(days=1));assert len(prof(b))==2
        assert all(x['native_date_final_count']==14 for x in prof(s=results+[dict(results[0],home_score=2)]) if x['source']=='apif')
        for k,v in [('league','Other'),('home_team','Other')]:
         a=copy.deepcopy(results);a[0][k]=v;assert all(x['native_date_final_count']==15 and x['exact_display_context_final_count']==14 for x in prof(s=a) if x['source']=='apif')
        a=copy.deepcopy(results);a[0]['source']=[];assert all(x['native_date_final_count']==14 for x in prof(s=a) if x['source']=='apif')
        assert prof(rows+fixture('apif',1000,asof))==valid
        for kwargs in [{'as_of':date(1,1,1),'complete_snapshot':True},{'as_of':asof,'complete_snapshot':False}]:
         try:build(rows,results,**kwargs)
         except ValueError:pass
         else:raise AssertionError

        # Test aggregate boundary: no original objects changed or identities exposed.
        original=copy.deepcopy((rows,results))
        report=module.summarize_source_local_profiles(rows,results,as_of=asof,
                                                    complete_snapshot=True,complete_results=True)
        assert (rows,results)==original
        assert report["by_source"]["apif"]["profiles"]==2
        assert report["by_source"]["apif"]["observations"]==30
        assert report["by_source"]["apif"]["metrics"]["fouls_committed"]=={
            "profiles_measured_15":2,"measured_observations":30}
        assert report["by_source"]["espn"]["profiles_exact_display_context_final_15"]==2
        assert "Alpha" not in repr(report) and "apif:1" not in repr(report)
        missing=module.summarize_source_local_profiles(partial,results,as_of=asof,
                                                     complete_snapshot=True,complete_results=True)
        assert missing["by_source"]["apif"]["metrics"]["shots"]["measured_observations"]==29
        assert missing["by_source"]["apif"]["metrics"]["shots"]["profiles_measured_15"]==1
        with patch.object(module,"MAX_SOURCE_ROWS",5):
            with self.assertRaises(ValueError):
                prof()
        class UntrustedList(list):
            def __iter__(self):
                raise AssertionError("must not iterate a subclass")
        with self.assertRaises(ValueError):
            prof(UntrustedList(rows))
        with patch("socket.create_connection", side_effect=AssertionError("network")):
            assert prof()==valid


if __name__=="__main__":
    unittest.main()
