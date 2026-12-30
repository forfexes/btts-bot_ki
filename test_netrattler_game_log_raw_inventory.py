"""Offline exact raw inventory pagination regression."""
import unittest
from unittest.mock import patch, Mock
import netrattler_game_log_sync as g


def row(fixture, pid):
    return {"match_id":fixture,"player_id":pid}


def response(rows, cr, status=206):
    return Mock(status_code=status,ok=200<=status<300,json=lambda:rows,
                headers={"Content-Range":cr} if cr is not None else {})


class RawInventoryTests(unittest.TestCase):
    def test_server_cap_500_does_not_skip_500_rows_or_extra_sentinel(self):
        # Fixture group crosses page boundary; match text need not compare in
        # Python lexical order because actual DB collation owns the text order.
        expected=[row("apif:998",i) for i in range(1,751)]+[row("apif:1001",i) for i in range(1,751)]
        offsets=[]
        limits=[]
        exact_counts=[]
        def get(url,headers,timeout,params):
            off=int(params["offset"])
            offsets.append(off)
            self.assertEqual(params["order"],"match_id.asc,player_id.asc")
            exact_counts.append(headers.get("Prefer"))
            limit=int(params["limit"])
            limits.append(limit)
            part=expected[off:off+min(500,limit)]
            self.assertTrue(part,"exact count must avoid empty sentinel GET")
            total="1500" if headers.get("Prefer")=="count=exact" else "*"
            return response(part,f"{off}-{off+len(part)-1}/{total}")
        with patch.object(g.requests,"get",side_effect=get):
            self.assertEqual(g.fetch_all(),expected)
        self.assertEqual(offsets,[0,500,1000])
        self.assertEqual(limits,[1000,999,500])
        self.assertEqual(exact_counts,["count=exact",None,"count=exact"])

    def test_zero_and_full_single_page(self):
        for rows,cr in [([], "*/0"),([row("f",7)],"0-0/1")]:
            with self.subTest(cr=cr),patch.object(g.requests,"get",return_value=response(rows,cr,200)) as get:
                self.assertEqual(g.fetch_all(),rows)
                get.assert_called_once()

    def test_variable_cap_and_exact_pk_numeric_order_across_pages(self):
        pages=[response([row("f",1),row("f","2")],"0-1/4"),
               response([row("f",3)],"2-2/4"),response([row("g",0)],"3-3/4")]
        with patch.object(g.requests,"get",side_effect=pages) as get:
            actual=g.fetch_all()
        self.assertEqual([r["player_id"] for r in actual],[1,"2",3,0])
        self.assertEqual([c.kwargs["params"]["offset"] for c in get.call_args_list],["0","2","3"])

    def test_cap_increase_still_requires_final_exact_count(self):
        expected=[row("f",i) for i in range(1500)]
        calls=[]
        def get(url,headers,timeout,params):
            off,limit=int(params["offset"]),int(params["limit"])
            exact=headers.get("Prefer")=="count=exact"
            calls.append((off,limit,exact))
            cap=500 if not off else 1000
            part=expected[off:off+min(cap,limit)]
            total="1500" if exact else "*"
            return response(part,f"{off}-{off+len(part)-1}/{total}")
        with patch.object(g.requests,"get",side_effect=get):
            self.assertEqual(g.fetch_all(),expected)
        self.assertEqual(calls,[(0,1000,True),(500,999,False),(1499,1,True)])

    def test_final_cap_shrink_exact_count_revalidated(self):
        expected=[row("f",i) for i in range(1000)]
        calls=[]
        def get(url,headers,timeout,params):
            off,limit=int(params["offset"]),int(params["limit"])
            exact=headers.get("Prefer")=="count=exact"
            calls.append((off,exact))
            part=expected[off:off+min(limit,500 if off==0 else 100)]
            return response(part,f"{off}-{off+len(part)-1}/"+("1000" if exact else "*"))
        with patch.object(g.requests,"get",side_effect=get):
            self.assertEqual(g.fetch_all(),expected)
        self.assertEqual(calls,[(0,True),(500,True),(600,False),(700,False),(800,False),(900,True)])

    def test_refuses_incomplete_range_total_or_primary_keys(self):
        first=response([row("f",1),row("f",2)],"0-1/4")
        cases=[
            [response([row("f",1)],None)],
            [response([row("f",1)],"0-0/*")],
            [response([row("f",1)],"1-1/2")],
            [response([row("f",1)],"0-1/2")],
            [response([row("f",1)],"0-0/0")],
            [response({}, "0-0/1")],
            [response([], "*/4")],
            [response([row("f",i) for i in range(1001)],"0-1000/1001")],
            [first,response([row("f",3)],"2-2/5")],
            [first,response([row("f",3),row("f",4)],"2-3/*")],
            [first,response([],"*/4")],
            [first,response([row("f",3)],"3-3/4")],
            [first,response([row("f","2"),row("f",3)],"2-3/4")],
            [first,response([row("f",0),row("g",1)],"2-3/4")],
            [first,response([row("g",1),row("f",3)],"2-3/4")],
            [response([row("f",True)],"0-0/1")],
            [response([row("f","１２３")],"0-0/1")],
            [response([row("f",2**63)],"0-0/1")],
            [response([row(None,1)],"0-0/1")],
            [response([row("f",1)],"0-0/1",302)],
        ]
        for pages in cases:
            with self.subTest(pages=len(pages)),patch.object(g.requests,"get",side_effect=pages):
                with self.assertRaises(g.RawInventoryError):
                    g.fetch_all()

    def test_malformed_json_http_failure_and_reopened_match(self):
        bad_json=Mock(status_code=200,headers={"Content-Range":"0-0/1"},json=Mock(side_effect=ValueError("bad")))
        for pages in ([bad_json],[response([],None,500)],
                      [response([row("f",1),row("g",1)],"0-1/3"),response([row("f",2)],"2-2/3")]):
            with self.subTest(pages=len(pages)),patch.object(g.requests,"get",side_effect=pages):
                with self.assertRaises(g.RawInventoryError):
                    g.fetch_all()

    def test_main_refuses_bulk_when_second_page_incomplete(self):
        first=response([row("f",1)],"0-0/2")
        with patch.multiple(g,SB="https://offline.invalid",SK="mock"), \
             patch.object(g.requests,"get",side_effect=[first,response([],"*/2")]), \
             patch.object(g,"build_canonical") as build,patch.object(g,"sync_update") as write, \
             patch.object(g,"fetch_existing_keys") as existing:
            self.assertEqual(g.main(),1)
            build.assert_not_called();write.assert_not_called();existing.assert_not_called()

    def test_402_retains_pause_no_writes(self):
        first=response([row("f",1)],"0-0/2")
        with patch.multiple(g,SB="https://offline.invalid",SK="mock"), \
             patch.object(g.requests,"get",side_effect=[first,response([],"*/2",402)]), \
             patch.object(g,"sync_update") as write:
            self.assertEqual(g.main(),75)
            write.assert_not_called()


if __name__=="__main__":
    unittest.main()
