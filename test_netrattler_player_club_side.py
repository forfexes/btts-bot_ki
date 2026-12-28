"""Offline player-card identity regression: label and native side cannot disagree."""
from datetime import datetime, timezone
from unittest.mock import patch
import unittest
from PIL import Image
import netrattler_candidate_production as production

BASE = dict(
    ticket_id="synthetic", fixture_id="1", quote_id="2", home_id="3", away_id="4",
    home="Example Town FC", away="Other City FC",
    selection="SYNTHETIC", bookmaker="synthetic-test-book",
    kickoff=datetime(2026,12,28,18,tzinfo=timezone.utc),
    quote_observed=True, price_estimated=False, player_id="5",
    player_name="Example Athlete", confirmed_starter=True,
    player_photo_source="synthetic-test-photo",
)
BASE.update(home_crest=Image.new("RGBA",(80,80),"red"),
            away_crest=Image.new("RGBA",(80,80),"blue"),
            player_photo=Image.new("RGBA",(80,80),"green"))

class PlayerClubSide(unittest.TestCase):
    def check_row(self, team, teamid, family="player_props"):
        row=dict(BASE, player_team=team, player_team_id=teamid)
        with patch.object(production,"require_release"), patch.object(production,"is_bookmaker_source",return_value=True), patch.object(production,"_book_price"), patch.object(production,"grades"), patch.object(production,"_asset_signature",side_effect=id):
            production.validate_release_and_data(family,row)

    def test_matching_sides_aliases_and_no_label(self):
        for team, teamid in (("Example Town FC","3"),("Example Town","3"),("Other City FC","4"),(None,"4"),("","4")):
            with self.subTest(team=team,id=teamid):
                self.check_row(team,teamid)

    def test_conflicting_sides_fail_before_renderer(self):
        for team, teamid in (("Example Town FC","4"),("Other City FC","3"),("Unrelated Team","3"),("   ","3"),(True,"3"),(123,"3")):
            for family in ("player_props","fouls_cards","goal"):
                with self.subTest(team=team,id=teamid,family=family):
                    with self.assertRaisesRegex(ValueError,"Player club label contradicts native fixture side"):
                        self.check_row(team,teamid,family)

    def test_multi_card_legs_use_same_identity_validation(self):
        for family in ("builder", "combo", "cross_mix"):
            first=dict(BASE,player_team="Example Town",player_team_id="3")
            second=dict(BASE,quote_id="9",player_team="Other City",player_team_id="4")
            if family=="cross_mix":
                second["fixture_id"]="10"
            with self.subTest(family=family), patch.object(production,"require_release"), patch.object(production,"is_bookmaker_source",return_value=True), patch.object(production,"_book_price"), patch.object(production,"grades"), patch.object(production,"_asset_signature",side_effect=id):
                record=dict(ticket_id="multi",formula_only=True,legs=[first,second])
                production.validate_release_and_data(family,record)
                second["player_team_id"]="3"
                with self.assertRaisesRegex(ValueError,"Player club label contradicts native fixture side"):
                    production.validate_release_and_data(family,record)

    def test_existing_duplicate_fixture_ids_and_aliases_remain_blocked(self):
        row=dict(BASE, player_team="Example Town", player_team_id="3")
        with patch.object(production,"require_release"), patch.object(production,"is_bookmaker_source",return_value=True), patch.object(production,"_book_price"), patch.object(production,"grades"), patch.object(production,"_asset_signature",side_effect=id):
            # Existing guard must reject contradictory fixture before player label handling.
            for mutation in (dict(away_id=BASE["home_id"]),dict(away="Example Town")):
                with self.subTest(mutation=mutation),self.assertRaisesRegex(ValueError,"Contradictory club identity"):
                    production.validate_release_and_data("player_props",dict(row,**mutation))
            row.pop("player_team")
            production.validate_release_and_data("player_props",row)

if __name__=="__main__":
    unittest.main()
