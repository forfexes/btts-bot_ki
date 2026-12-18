"""Exact screenshot-structure selectors. No new prices, gates or routing."""
from collections import defaultdict
from datetime import datetime
from itertools import combinations
import math
import re

import netrattler_builder_engine as builder

ALLOWED={"fouls","fouls_won","tackles","shots","sot"}
FAMILIES=(("fouls","fouls_won"),("fouls","tackles"),("shots","sot"))


def _stamp(value):
    try:
        dt=datetime.fromisoformat(str(value).replace("Z","+00:00"))
        return dt if dt.utcoffset() is not None else None
    except (TypeError,ValueError):
        return None


def _threshold(p):
    """Use occurrence count, not provider raw-line representation, for upgrades."""
    market=str(p.market).strip()
    if re.search(r"(?i)\bunder\b|\bexact(?:ly)?\b",market):
        return None
    over=re.search(r"(?i)\bover\s*([0-9]+(?:\.[0-9]+)?)",market)
    plus=re.search(r"([0-9]+)\s*\+",market)
    if bool(over)==bool(plus):
        return None
    if plus:
        count=int(plus[1])
        return count if count>0 and p.line in (count,count-.5) else None
    line=float(over[1])
    if line%1!=.5 or p.line not in (line,math.floor(line)+1):
        return None  # integer Over can push; never alias it to the next X+.
    return math.floor(line)+1


def _eligible(p, modelled):
    times=(_stamp(p.quote_observed_at),_stamp(p.kickoff))
    if (p.category not in ALLOWED or not modelled(p) or p.odds_observed is not True
            or not all(str(getattr(p,k,"") or "").strip() for k in
                       ("source","fixture_id","home_id","away_id","player_id","player_team_id","quote_id"))
            or p.home_id==p.away_id or p.player_team_id not in {p.home_id,p.away_id}
            or not all(times) or times[0]>=times[1] or not math.isfinite(p.line)
            or not math.isfinite(p.odds) or p.line<0):
        return False
    return _threshold(p) is not None


def selections(props, day, modelled, strength):
    groups=defaultdict(list)
    for p in props:
        if _eligible(p,modelled):
            groups[p.source,p.fixture_id,p.home_id,p.away_id,_stamp(p.kickoff),p.match].append(p)
    out=[]
    for (_,_,home,away,_,_),rows in groups.items():
        players=defaultdict(dict)
        for p in sorted(rows,key=strength,reverse=True):
            players[p.player_team_id,p.player_id].setdefault(p.category,{}).setdefault(_threshold(p),p)
        receipts=set()

        def emit(style, variant, legs):
            signature=tuple(sorted(p.quote_id for p in legs))
            if len(set(signature))!=len(legs) or signature in receipts:
                return False
            pick=builder._make_builder(style,variant,legs,day)
            if not pick:
                return False
            receipts.add(signature)
            out.append(pick)
            return True

        def base(team,pid,category):
            lines=players[team,pid].get(category,{})
            return lines[min(lines)] if lines else None

        def alternates(legs):
            raises=[]
            for p in legs:
                lines=players[p.player_team_id,p.player_id][p.category]
                higher=[n for n in lines if n>_threshold(p)]
                raises.append(lines[min(higher)] if higher else None)
            # Same player, market, fixture and order: only the actual quoted threshold changes.
            for j,p in enumerate(raises):
                if p:
                    one=list(legs)
                    one[j]=p
                    emit("NATE ALT-LINE",f"Eine Linie höher · Bein {j+1}",one)
            if all(raises):
                emit("NATE ALT-TOGETHER","Alle Linien höher",raises)

        for categories in FAMILIES:
            left=[pid for (team,pid) in players if team==home and all(base(team,pid,c) for c in categories)]
            right=[pid for (team,pid) in players if team==away and all(base(team,pid,c) for c in categories)]
            candidate=[]
            for h in left:
                for a in right:
                    if h!=a:
                        candidate.append([base(team,pid,c) for team,pid in ((home,h),(away,a)) for c in categories])
            style="NATE FOUL DUEL" if categories==("fouls","fouls_won") else "NATE FIXED 2X2"
            label={("fouls","fouls_won"):"Foul-Duell · FC + FW je Spieler",
                   ("fouls","tackles"):"2×2 · Fouls + Tackles",
                   ("shots","sot"):"2×2 · Schüsse + Schüsse aufs Tor"}[categories]
            for chosen in sorted(candidate,key=lambda ls:sum(map(strength,ls)),reverse=True):
                if emit(style,label,chosen):
                    alternates(chosen)
                    break

        for cats in (("fouls","tackles"),("tackles","fouls")):
            candidates=[[base(home,a,cats[0]),base(away,b,cats[1])]
                        for team,a in players if team==home for t,b in players if t==away and a!=b]
            for chosen in sorted((x for x in candidates if all(x)),key=lambda ls:sum(map(strength,ls)),reverse=True):
                if emit("NATE FOUL TACKLES","Fouls + Tackles · Gegenspieler",chosen):
                    break

        for category,label in (("shots","Schuss-Trio"),("sot","SOT-Trio")):
            best=sorted([base(t,p,category) for t,p in players if base(t,p,category)],
                        key=strength,reverse=True)[:12]
            for trio in combinations(best,3):
                if len({p.player_id for p in trio})==3 and emit("NATE SHOT TRIPLET",label,list(trio)):
                    break
    return out
