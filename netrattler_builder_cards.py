"""Single-match prop builder photos; observed leg quotes, never a synthetic SGM price."""
import io
from PIL import Image,ImageDraw,ImageFont


def builder_leg_label(leg):
    """Readable, unambiguous market and threshold from the normalized leg."""
    import math
    category = str(getattr(leg, 'category', '') or '').lower().strip()
    line = getattr(leg, 'line', None)
    names = {
        'shots': 'Shots (Schüsse gesamt)',
        'sot': 'Shots on Target (Schüsse aufs Tor)',
        'fouls': 'Fouls (Fouls begangen)',
        'fouls_won': 'Fouls Won (Fouls erhalten)',
        'tackles': 'Tackles',
        'tackles_committed': 'Tackles (Zweikämpfe)',
        'goalkeeper_saves': 'Paraden (Torwart)',
        'offsides': 'Abseits',
        'yellow_cards': 'Gelbe Karten',
        'score': 'Tore',
        'assist': 'Assists',
    }
    if category not in names:
        return str(getattr(leg, 'market', '') or category)
    try:
        value = float(line)
        if not math.isfinite(value) or value < 0:
            raise ValueError('invalid line')
        # Integer line represents an inclusive N+ selection in builder engine.
        threshold = int(value) if value.is_integer() else math.floor(value) + 1
        if threshold < 1:
            raise ValueError('invalid threshold')
    except (TypeError, ValueError, OverflowError):
        return names[category] + ' · Linie prüfen'
    return f'{threshold}+ {names[category]}'


def render_builder_card(pick):
    from netrattler_neon_design import render_builder_card as neon_render
    return neon_render(pick)

    import netrattler_stats_match_cards as cards
    import netrattler_builder_engine as engine
    from netrattler_corner_cards import kickoff_label
    multi = len({leg.match for leg in pick.legs}) != 1
    tiers=getattr(pick,'tiers',None) or []
    height=420+160*len(pick.legs)+110+40*len(tiers)
    from netrattler_card_theme import midnight_arena
    im=midnight_arena(1200,height);draw=ImageDraw.Draw(im)
    def font(n):
        try:return ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf',n)
        except OSError:
            try:return ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',n)
            except OSError:return ImageFont.load_default(size=n)
    def fit(text,n,width):
        text=str(text)
        while text and draw.textlength(text,font=font(n))>width:
            text=text[:-2].rstrip()+'…'
        return text

    def center(text,x,y,n=25,color='#ffffff'):
        f=font(n);text=str(text);draw.text((x-draw.textlength(text,font=f)/2,y),text,font=f,fill=color)
    center('NETRATTLER',600,20,68)
    center('PROP BUILDER · '+str(pick.style),600,110,30,'#ffd84a')
    home,away=cards._teams(pick.legs[0].match) if not multi else ('Mehrere Spiele','Cross-Match')
    for team,x in ((home,150),(away,1050)):
        cards._TEAM_LEAGUE.setdefault(cards._norm(team),pick.legs[0].league)
        draw.ellipse((x-80,175,x+80,335),fill='#eaf1fa')
        if not multi: cards._paste_badge(im,draw,team,(x-80,175,x+80,335),font(35))
    center('VS',600,225,48)
    center(home[:26],300,350,28);center(away[:26],900,350,28)
    day,clock=kickoff_label({'_kickoff':pick.legs[0].kickoff},pick.match_date)
    center(day+' · '+clock,600,385,21)
    photos={}
    for i,leg in enumerate(pick.legs):
        y=430+i*160
        draw.rounded_rectangle((30,y,1170,y+145),radius=15,fill='#0A1B32',outline='#42cfe8',width=2)
        key=(leg.player,leg.team)
        if key not in photos:
            photos[key]=cards._player_photo(leg.player,leg.team) if len(photos)<12 else b''
        placed=False
        if photos[key]:
            try:
                image=Image.open(io.BytesIO(photos[key])).convert('RGBA');image.thumbnail((115,125))
                im.paste(image,(48,y+10),image);placed=True
            except (OSError,ValueError):pass
        if not placed:
            draw.ellipse((50,y+22,150,y+122),fill='#173858')
            center(''.join(w[0] for w in leg.player.split()[:2]).upper(),100,y+47,33)
        draw.text((185,y+12),fit(leg.player,28,750),font=font(28),fill='#ffffff')
        draw.text((185,y+52),fit(builder_leg_label(leg),23,760),font=font(23),fill='#d4ecff')
        series=getattr(leg,'series',None)
        history=(f'L{len(series)}: '+','.join(str(v) for v in series)+f' ({sum(v>=leg.line for v in series)}/{len(series)})'+(f' · L5: {sum(v>=leg.line for v in series[:5])}/5' if len(series)>=5 else '')) if series else engine.history_text(leg)
        if multi: history=leg.match+' · '+history
        draw.text((185,y+91),fit(history or 'Historie nicht verfügbar',18,955),font=font(18),fill='#a6c4dc')
        from netrattler_season_profiles import summary as season_summary
        season_line=season_summary(leg.player,leg.team,leg.category,pick.match_date)
        if season_line:
            draw.text((185,y+119),fit(season_line,14,955),font=font(14),fill='#7899b5')
        if leg.odds and leg.odds>1: center('@ '+f'{leg.odds:.2f}',1050,y+20,31,'#2EE6C5')
    y=430+160*len(pick.legs)
    for level,prob in tiers:
        label=('Basis' if level==0 else f'Alle Linien +{level}') if getattr(pick,'tier_shift',False) else f'{level}+ bei allen Beinen'
        center(f'{label} · Modell {prob*100:.1f}% · fair {1/prob:.2f}',600,y,21,'#a6c4dc')
        y+=40
    if getattr(pick,'model_only',False):
        center('MODELL · keine bestätigte Buchmacherquote',600,y,24,'#ffd84a')
        center(f'Modell: {pick.joint*100:.0f}% · faire Modellquote: {pick.fair:.2f}',600,y+40,22)
    else:
        _prod=1.0
        for _l in pick.legs:
            _prod*=float(_l.odds or 1.0)
        center(f'Quote (Einzelquoten multipliziert): {_prod:.2f}',600,y,25,'#ffd84a')
        center(str(pick.variant)+' · '+f'{pick.stake:g} Units',600,y+40,22)
    out=io.BytesIO();im.save(out,format='PNG',optimize=True);return out.getvalue()


def send_builder_card(token,chat,pick,log=print,*,cross_chat="",with_receipt=False):
    import os
    import netrattler_stats_match_cards as cards
    if os.getenv("NETRATTLER_ORIGINAL_ONLY", "0") == "1":
        from netrattler_candidate_dispatch import dispatch
        from netrattler_premium_live_bridge import builder_candidate_record
        from netrattler_visual_gate import validate_builder
        try:
            checked,reasons=validate_builder(pick)
            if reasons:
                log("BUILDER_CARD_DEFERRED: "+",".join(reasons))
                return None
            def asset_failure_log(family, row, label, exc):
                # Optional diagnostics must never become a send prerequisite.
                from netrattler_candidate_dispatch import log_multi_asset_failure
                log_multi_asset_failure(family, row, label, exc, log)
            record=builder_candidate_record(checked,crest_provider=cards._badge_bytes,
                                           player_provider=cards._player_photo,
                                           asset_failure_log=asset_failure_log)
            # Preserve only source-supplied XI and photo evidence. Unknown is not true.
            for out,leg in zip(record["legs"],checked.legs):
                out["confirmed_starter"]=getattr(leg,"confirmed_starter",None)
                out["player_photo_source"]=getattr(leg,"player_photo_source","")
                if not out["player_photo_source"]:
                    try:
                        asset_failure_log(record["category"], out, "player",
                                          ValueError("Missing verified photo provenance"))
                    except Exception:
                        pass  # Optional diagnostics must never change delivery.
            category = record["category"]
            target = cross_chat if with_receipt and category == "cross_mix" else chat
            if not target:
                log("BUILDER_CARD_DEFERRED: no explicit route for "+category)
                return None
            mid=dispatch(cards,token,target,category,record,log)
            if mid:
                # The image uses a calculated combination, not an accepted
                # bookmaker ticket. Keep this provenance on the original pick.
                pick.estimated_odds=True
                pick.formula_only=True
                if with_receipt:
                    # ExactTransport accepts only a positive ID from this exact chat.
                    return {"ok":True,"result":{"message_id":mid,"chat":{"id":target}}}
            return mid
        except (ValueError,RuntimeError,OSError,TypeError,KeyError) as exc:
            log("BUILDER_CARD_DEFERRED: "+str(exc)[:150])
            return None
    if with_receipt or not token or not chat:return None
    from netrattler_visual_gate import validate_builder
    checked, reasons = validate_builder(pick)
    if reasons:
        log("Builder-Karte Qualitätsstopp: " + ",".join(reasons))
        return None
    try:
        payload=render_builder_card(checked)
        from netrattler_visual_review import review_png
        inspection = review_png(payload, "builder", legs=len(checked.legs))
        if not inspection.passed:
            log("Builder-PNG VISUAL FAIL: " + ",".join(inspection.problems))
            return None
        mid=cards._send_photo(token,chat,'',payload,log)
        return mid if isinstance(mid,int) and not isinstance(mid,bool) and mid>0 else None
    except Exception as exc:
        log('Builder-Foto nicht verfügbar: '+type(exc).__name__)
        return None


def send_model_builder_card(pick, match_date, text, log=print):
    """Never send legacy MODEL-only selections or reserve a ghost Telegram tip.

    This compatibility entry point has no real same-game bookmaker ticket,
    approved clean original production master, or independent quote receipt.
    It remains callable by historical offline tests, but publishes nothing.
    New verified production tickets must use a dedicated owner-rendered path.
    """
    log("MODEL_ONLY_BUILDER_BLOCKED: owner_original_and_bookmaker_ticket_required")
    return None
