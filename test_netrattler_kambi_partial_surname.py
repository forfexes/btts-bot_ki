"""Target-specific incomplete official surname veto; all transport mocked."""
from copy import deepcopy
import unittest
import test_netrattler_kambi_builder_receipt as fixture
from netrattler_kambi_builder_receipt import _surname_excludes_target


def target_row(player, native, outcome):
    return dict(fixture.ROW, player=player, **fixture.receipt(
        player=player, outcome={**fixture.OUTCOME,"id":outcome,
                                "participant":player,"eventParticipantId":native}))


def run_partial_case(*, extras=False, variant=None, target_away=False, more_missing=False, target_name="Sabah Kerjota", partial_surname="Petrov"):
    h=fixture.ExactOfficialAlias("test_exact_full_name_by_native_current_squad_id_resolves_and_memoizes")
    h.setUp()
    target_team=803 if target_away else 802
    other_team=802 if target_away else 803
    first, last = target_name.split(" ", 1)
    target_roster=[{"id":901,"name":f"{first[0]}. {last}"}]
    target_stats=[h.profile(901,first,last,target_team)]
    if extras:
        target_roster += [{"id":903,"name":"S. de Petrov"},{"id":904,"name":"S. Petrov Junior"}]
        target_stats += [h.profile(903,"Sabah","de Petrov",target_team),
                         h.profile(904,"Sabah","Petrov Junior",target_team)]
    other_roster=[{"id":902,"name":f"B. {partial_surname}"}]
    other=h.profile(902,"Boris",partial_surname,other_team)
    other["player"]["firstname"]=None
    other_stats=[other]
    if more_missing:
        other_roster.append({"id":905,"name":"R. Unknown"})
        additional=h.profile(905,"Rafael","Unknown",other_team)
        additional["player"]["firstname"]=None
        other_stats.append(additional)
    h.home,h.away=(other_roster,target_roster) if target_away else (target_roster,other_roster)
    def get(path,params,timeout):
        h.profile_calls.append((path,dict(params),timeout))
        if path=="/players/profiles":
            person={"id":int(params["player"]),"firstname":None,
                    "lastname":partial_surname if str(params["player"])=="902" else "Unknown"}
            body=h.envelope(path,params,[{"player":person}])
            if variant=="missing_firstname": person.pop("firstname")
            if variant=="missing_lastname": person.pop("lastname")
            if variant=="surname_conflict": person["lastname"]="Other"
            if variant=="malformed_surname": person["lastname"]={"value":"Petrov"}
            if variant=="wrong_id": person["id"]=999
            if variant=="wrong_echo": body["parameters"]["player"]="999"
            if variant=="provider_error": body["errors"]={"requests":"limit"}
            if variant=="duplicate": body["response"]*=2;body["results"]=2
            return body
        rows=target_stats if int(params["team"])==target_team else other_stats
        return h.envelope(path,params,deepcopy(rows),page=params["page"])
    rows=[h.candidate() if target_name == "Sabah Kerjota" else target_row(target_name,104,103) for _ in range(88)]
    if extras:
        rows += [target_row("Sabah de Petrov",999,105),target_row("Sabah Petrov Junior",998,106)]
    rows,stats=h.run_alias(get,rows=rows)
    trace=h.base_calls+[(path,params) for path,params,_ in h.profile_calls]
    return rows,stats,trace


class PartialSurnameGate(unittest.TestCase):
    def test_88_exact_targets_reuse_same_six_requests(self):
        rows,stats,trace=run_partial_case()
        self.assertEqual(stats["resolved"],88)
        self.assertEqual(stats["requests"],6)
        self.assertEqual([path for path,_ in trace],["/fixtures","/players/squads","/players/squads",
                                                       "/players","/players","/players/profiles"])
        self.assertTrue(all(r["player_id"]=="901" and r["player_team_id"]=="802"
                            and r["quote_id"]=="kambi:ub:101:102:103:104" for r in rows))
        self.assertEqual(stats["official_full_name_alias"],{"exact_full_name_resolved":88})

    def test_shared_surname_compound_and_generation_suffix_still_veto(self):
        rows,stats,trace=run_partial_case(extras=True)
        self.assertEqual(stats["resolved"],88)
        self.assertEqual(stats["requests"],6)
        self.assertTrue(all("quote_id" not in r for r in rows[-2:]))
        self.assertEqual(stats["official_full_name_alias"],
                         {"exact_full_name_resolved":88,"partial_surname_target_ambiguous":2})
        for surname,target in (("petrov","sabah petrov junior"),("petrov junior","sabah petrov"),
                               ("de petrov","sabah petrov"),("petrov","petrov"),("petrov","sabah-petrov")):
            self.assertFalse(_surname_excludes_target(surname,target))
        self.assertTrue(_surname_excludes_target("petrov","sabah kerjota"))

    def test_diacritic_casefold_and_transliteration_never_exclude(self):
        for surname,target in (("Giménez","Jose Gimenez"),("Gimenez","José Giménez"),
                               ("Müller","Thomas Mueller"),("Ødegaard","Martin Odegaard"),
                               ("Straße","Thomas Strasse"),("Strasse","Thomas Straße")):
            with self.subTest(surname=surname,target=target):
                rows,stats,trace=run_partial_case(target_name=target,partial_surname=surname)
                self.assertEqual(stats["resolved"],0)
                self.assertEqual(stats["requests"],6)
                self.assertTrue(all("quote_id" not in r for r in rows))
                self.assertFalse(_surname_excludes_target(surname.casefold(), target.casefold()))

    def test_partial_home_cannot_trigger_uncached_away_lookup(self):
        rows,stats,trace=run_partial_case(target_away=True)
        self.assertEqual(stats["requests"],5)
        self.assertEqual(stats["resolved"],0)
        self.assertEqual([p for p,_ in trace],["/fixtures","/players/squads","/players/squads","/players","/players/profiles"])
        self.assertTrue(all("quote_id" not in r for r in rows))

    def test_partial_first_cannot_trigger_second_uncached_profile_lookup(self):
        rows,stats,trace=run_partial_case(more_missing=True)
        self.assertEqual(stats["requests"],6)
        self.assertEqual(stats["resolved"],0)
        self.assertEqual([p["player"] for path,p in trace if path=="/players/profiles"],["902"])
        self.assertTrue(all("quote_id" not in r for r in rows))

    def test_malformed_conflicting_or_missing_official_partial_never_excludes(self):
        for variant in ("missing_firstname","missing_lastname","surname_conflict","malformed_surname",
                        "wrong_id","wrong_echo","provider_error","duplicate"):
            with self.subTest(variant=variant):
                rows,stats,trace=run_partial_case(variant=variant)
                self.assertEqual(stats["requests"],6)
                self.assertEqual(stats["resolved"],0)
                self.assertTrue(all("quote_id" not in r for r in rows))


    def test_cached_away_census_can_be_reused_after_later_home_partial(self):
        rows,stats,trace=run_cached_away_case()
        self.assertEqual(stats["resolved"],2)
        self.assertEqual(rows[1]["player_id"],"901")
        self.assertEqual(rows[1]["player_team_id"],"803")
        self.assertEqual([p["team"] for path,p in trace if path=="/players"],["803","804","802"])
        self.assertEqual([p["player"] for path,p in trace if path=="/players/profiles"],["902"])


def run_cached_away_case():
    h=fixture.ExactOfficialAlias("test_exact_full_name_by_native_current_squad_id_resolves_and_memoizes")
    h.setUp()
    event2={**fixture.EVENT,"id":201,"homeName":"Hearts","awayName":"Other FC","start":"2026-12-21T16:00:00Z"}
    offer2={**fixture.OFFER,"id":202,"eventId":201}
    outcome2={**fixture.OUTCOME,"id":203,"betOfferId":202,"eventParticipantId":204}
    other=dict(fixture.ROW,match="Hearts vs Other FC",**fixture.receipt(
        event=event2,offer=offer2,outcome=outcome2,detail={"events":[event2]}))
    fixture2={"fixture":{"id":811,"date":event2["start"],"status":{"short":"NS"}},
              "teams":{"home":{"id":803,"name":"Hearts"},"away":{"id":804,"name":"Other FC"}},
              "league":{"id":39,"season":2026}}
    teams={"802":h.home,"803":h.away,"804":[{"id":906,"name":"C. Example"}]}
    def get(path,params):
        h.base_calls.append((path,params))
        if path=="/fixtures":
            rows=[fixture2] if params["date"]=="2026-12-21" else [h.fixture]
        else:
            tid=params["team"]
            rows=[{"team":{"id":int(tid)},"players":teams[tid]}]
        return h.envelope(path,params,rows)
    def profiles(path,params,timeout):
        h.profile_calls.append((path,dict(params),timeout))
        if path=="/players/profiles":
            return h.envelope(path,params,[{"player":{"id":902,"firstname":None,"lastname":"Petrov"}}])
        tid=params["team"]
        if tid=="802":
            other=h.profile(902,"Boris","Petrov",802)
            other["player"]["firstname"]=None
            rows=[other]
        elif tid=="803":
            rows=[h.profile(901,"Sabah","Kerjota",803)]
        else:
            rows=[h.profile(906,"Charlie","Example",804)]
        return h.envelope(path,params,rows,page=params["page"])
    rows,stats=h.run_alias(profiles,rows=[other,h.candidate()],get=get)
    return rows,stats,h.base_calls+[(path,params) for path,params,_ in h.profile_calls]
