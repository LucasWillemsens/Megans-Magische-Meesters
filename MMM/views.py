from django.conf import settings
from django.db.models import Max
from django.http import HttpResponse, HttpResponseForbidden
from django.contrib.auth.views import redirect_to_login
from django.shortcuts import redirect
from django.template import loader
from django.urls import reverse

from .account_access import is_admin_account

from .battle_services import (
    SPECIAL_WAITING_MESSAGE,
    _ordered_lane_cards,
    chunk_hand_cards,
    context_board,
    cookie_staged_plays,
    ensure_game_initialized,
    game_outcome,
    parse_play_cookie_payload,
    perform_board_action,
    reset_games,
    run_bot_turn,
)
from .demo_flow import (
    TEAM_BOTS,
    anonymous_scenario,
    fresh_demo_deck,
    latest_demo_deck,
    resumable_begun_game,
    team_scenario,
    team_player,
)
from .demo_greetings import title_greeting
from .models import (
    BattleHistory,
    BattleParticipant,
    Card,
    CardOwnerHistory,
    CardType,
    Deck,
    Game,
    GameCard,
    Player,
)

TURN_PHASE_COOKIE = "turn_phase"
CARD_ZOOM_SESSION_KEY = "card_zoom"
SPECIALS_AUTOCHOOSE_SESSION_KEY = "specials_autochoose"
SOUNDS_ENABLED_SESSION_KEY = "sounds_enabled"
SHORTCUT_HOLD_SESSION_KEY = "shortcut_hold_ms"
SHORTCUT_HOLD_MIN_MS = 0
SHORTCUT_HOLD_MAX_MS = 2000
SHORTCUT_HOLD_STEP_MS = 100
SHORTCUT_HOLD_DEFAULT_MS = 1000
END_TURN_MOVES_BLOCKED_TITLE = "End turn is unavailable while your moves animate"
HAND_CARD_DECK_BLOCKED_TITLE = "This card is in the deck and cannot be played"
OWNED_CARD_SORT_KEYS = {"name", "type", "date"}
DEMO_PLAYER_SESSION_KEY = "demo_player_id"
TITLE_VISITED_SESSION_KEY = "title_visited"


def current_demo_player(request):
    demo_player_id = request.session.get(DEMO_PLAYER_SESSION_KEY)
    if demo_player_id is None:
        return None
    return Player.objects.filter(pk=demo_player_id).first()


def home(request):
    return redirect(reverse("MMM:titlePage"))


def titlePage(request):
    demo_identity = current_demo_player(request)
    visited = request.session.get(TITLE_VISITED_SESSION_KEY, False)
    context = {
        "greeting": title_greeting(visited, demo_identity and demo_identity.name),
        "playUrl": reverse("MMM:play"),
    }
    request.session[TITLE_VISITED_SESSION_KEY] = True
    return _render(request, "MMM/title.jinja2", context)


def play(request):
    if request.method != "POST":
        return redirect(reverse("MMM:titlePage"))
    demo_identity = current_demo_player(request)
    if demo_identity is None:
        annabel, game = anonymous_scenario()
        return redirect(reverse("MMM:viewBoard", args=(game.id, annabel.id)))
    resumed_game = resumable_begun_game(demo_identity)
    if resumed_game is not None:
        return redirect(reverse("MMM:viewBoard", args=(resumed_game.id, demo_identity.id)))
    game = team_scenario(demo_identity)
    return redirect(reverse("MMM:viewGameAsPlayer", args=(game.id, demo_identity.id)))


def deckPage(request):
    demo_identity = current_demo_player(request)
    activeDeck = latest_demo_deck(demo_identity) if demo_identity else None
    context = {
        "player": demo_identity,
        "activeDeck": activeDeck,
        "deckCards": activeDeck.cards.all() if activeDeck else [],
        "teamBotPairs": list(TEAM_BOTS.items()),
        "teamPickUrl": reverse("MMM:pickDeckTeam"),
        "renamePlayerUrl": reverse("MMM:renameDeckPlayer"),
    }
    return _render(request, "MMM/deck.jinja2", context)


def pickDeckTeam(request):
    if request.method != "POST":
        return redirect(reverse("MMM:deckPage"))
    demo_identity = team_player(request.POST.get("team", ""))
    fresh_demo_deck(demo_identity)
    request.session[DEMO_PLAYER_SESSION_KEY] = demo_identity.id
    game = team_scenario(demo_identity)
    return redirect(reverse("MMM:viewGameAsPlayer", args=(game.id, demo_identity.id)))


def renameDeckPlayer(request):
    if request.method != "POST":
        return redirect(reverse("MMM:deckPage"))
    demo_identity = current_demo_player(request)
    new_name = request.POST.get("name", "").strip()
    if demo_identity is not None and new_name:
        demo_identity.name = new_name
        demo_identity.save(update_fields=["name"])
    return redirect(reverse("MMM:deckPage"))


def card_zoom_enabled(request):
    return bool(request.session.get(CARD_ZOOM_SESSION_KEY, True))


def specials_autochoose(request):
    return bool(request.session.get(SPECIALS_AUTOCHOOSE_SESSION_KEY, True))


def shortcut_hold_ms(request):
    return request.session.get(SHORTCUT_HOLD_SESSION_KEY, SHORTCUT_HOLD_DEFAULT_MS)


def sounds_enabled(request):
    return bool(request.session.get(SOUNDS_ENABLED_SESSION_KEY, True))


def demoSettings(request):
    context = {
        "player": current_demo_player(request),
        "cardZoomEnabled": card_zoom_enabled(request),
        "toggleZoomUrl": reverse("MMM:toggleCardZoom"),
        "shortcutHoldMs": shortcut_hold_ms(request),
        "saveHoldUrl": reverse("MMM:setShortcutHold"),
        "specialsAutochoose": specials_autochoose(request),
        "toggleSpecialsUrl": reverse("MMM:toggleSpecialsAutochoose"),
        "soundsEnabled": sounds_enabled(request),
        "toggleSoundsUrl": reverse("MMM:toggleSounds"),
        "toggleUserReportsUrl": reverse("MMM:toggleUserReports"),
    }
    return _render(request, "MMM/settings.jinja2", context)


def toggleSounds(request):
    if request.method != "POST":
        return redirect(reverse("MMM:demoSettings"))
    request.session[SOUNDS_ENABLED_SESSION_KEY] = (
        request.POST.get("enable", "") == "true"
    )
    return redirect(reverse("MMM:demoSettings"))


def toggleCardZoom(request):
    if request.method != "POST":
        return redirect(reverse("MMM:demoSettings"))
    request.session[CARD_ZOOM_SESSION_KEY] = request.POST.get("enable", "") == "true"
    return redirect(reverse("MMM:demoSettings"))


def toggleSpecialsAutochoose(request):
    if request.method != "POST":
        return redirect(reverse("MMM:demoSettings"))
    request.session[SPECIALS_AUTOCHOOSE_SESSION_KEY] = (
        request.POST.get("enable", "") == "true"
    )
    return redirect(reverse("MMM:demoSettings"))


def setShortcutHold(request):
    if request.method != "POST":
        return redirect(reverse("MMM:demoSettings"))
    try:
        requested_ms = int(request.POST.get("hold_ms", ""))
    except ValueError:
        requested_ms = shortcut_hold_ms(request)
    clamped_ms = max(SHORTCUT_HOLD_MIN_MS, min(SHORTCUT_HOLD_MAX_MS, requested_ms))
    request.session[SHORTCUT_HOLD_SESSION_KEY] = clamped_ms - clamped_ms % SHORTCUT_HOLD_STEP_MS
    return redirect(reverse("MMM:demoSettings"))


def index(request):
    if not request.user.is_authenticated:
        return redirect_to_login(reverse("MMM:index"))
    if not is_admin_account(request.user):
        return HttpResponseForbidden(
            "The admin area is accessible only to the designated admin account."
        )
    context = {
        "latest_cards_list": Card.objects.order_by("title")[:5],
        "players": Player.objects.order_by("name"),
        "assestsDir": "MMM/",
        "dashboardEnabled": settings.DASHBOARD_ENABLED,
    }
    return _render(request, "MMM/index.jinja2", context)

def viewPlayer(request, player_id):
    player = Player.objects.get(pk=player_id)
    card_owner = CardOwnerHistory.objects.filter(cardOwner_id=player.id).first()
    requested_sort = request.GET.get("sort")
    active_sort = (
        requested_sort if requested_sort in OWNED_CARD_SORT_KEYS else "default"
    )
    owned_cards = _get_owned_cards(player, active_sort)

    histories = (
        BattleHistory.objects.filter(challenger=player)
        .prefetch_related(
            "participants__player",
            "lootPile",
            "game",
        )
        .order_by("-id")
    )
    challenges = [_enrich_challenge(history, player.id) for history in histories]

    context = {
        "player": player,
        "cardOwner": card_owner,
        "ownedCards": owned_cards,
        "activeSort": active_sort,
        "challenges": challenges,
        "assestsDir": "MMM/",
        "returnURL": reverse("MMM:home"),
        "error_message": "",
    }
    return _render(request, "MMM/viewPlayer.jinja2", context)


def _enrich_challenge(history, player_id):
    participants = list(history.participants.all())
    game = history.game.first()
    is_participant = any(p.player_id == player_id for p in participants)
    finished = False
    survivors = []
    if game is not None:
        finished, _, survivors = game_outcome(game)
        survivors = survivors or []

    return {
        "history": history,
        "participants": participants,
        "lootPileText": history.printLootPile(),
        "game": game,
        "isParticipant": is_participant,
        "started": min(
            (participant.joinedBattle for participant in participants), default=None
        ),
        "finished": finished,
        "survivors": survivors,
        "won": _challenge_result_for_player(
            participants, player_id, finished, survivors
        ),
        # Own games always link straight to the board (viewBoard redirects to the
        # result page when finished); non-participant/pending rows fall back to
        # the game page because viewBoard requires a matching participant row.
        "boardUrl": (
            reverse("MMM:viewBoard", args=(game.id, player_id))
            if game is not None and is_participant
            else None
        ),
        "gameUrl": (
            reverse("MMM:viewGameAsPlayer", args=(game.id, player_id))
            if game is not None
            else None
        ),
    }


def _challenge_result_for_player(participants, player_id, finished, survivors):
    if not finished:
        return None
    own_participant = next(
        (p for p in participants if p.player_id == player_id), None
    )
    if own_participant is None:
        return False
    if own_participant.fled:
        return "fled"
    survivor_ids = {survivor.id for survivor in survivors or []}
    return own_participant.id in survivor_ids


def _get_owned_cards(player, sort_key="default"):
    """Return the player's current cards with optional server-side sorting.

    The collection deliberately uses Player.getCollection() rather than the
    first CardOwnerHistory relation, so a card whose latest history belongs
    to another player cannot appear as currently owned. The default order is
    ascending card id, preserving the existing relation's insertion order for
    the current data. Date sorting uses the latest relevant aquiredAt for the
    player; equal timestamps use case-insensitive title and then id.
    """
    current_card_ids = [card.id for card in player.getCollection()]
    cards = list(Card.objects.filter(id__in=current_card_ids).order_by("id"))

    if sort_key == "name":
        return sorted(cards, key=_card_name_sort_key)
    if sort_key == "type":
        return sorted(
            cards,
            key=lambda card: (card.cardType, *(_card_name_sort_key(card))),
        )
    if sort_key == "date":
        acquisition_dates = _latest_acquisition_dates(player, cards)
        return sorted(
            cards,
            key=lambda card: (
                -acquisition_dates[card.id].timestamp(),
                *_card_name_sort_key(card),
            ),
        )
    return cards


def _card_name_sort_key(card):
    return card.title.casefold(), card.id


def _latest_acquisition_dates(player, cards):
    if not cards:
        return {}

    history_rows = (
        CardOwnerHistory.objects.filter(cardOwner_id=player.id, card__in=cards)
        .values("card__id")
        .annotate(latest_acquired_at=Max("aquiredAt"))
    )
    return {
        row["card__id"]: row["latest_acquired_at"]
        for row in history_rows
    }


def viewCard(request, card_id):
    card = Card.objects.get(pk=card_id)
    context = {
        "card": card,
        "cardType": [lane.name for lane in CardType][card.cardType],
        "symbols": [],
        "assestsDir": "MMM/",
        "returnURL": reverse("MMM:home"),
        "error_message": "",
    }
    return _render(request, "MMM/viewCard.jinja2", context)


def viewGame(request, game_id):
    game = Game.objects.get(pk=game_id)
    context = {
        "player_id": -1,
        "player": object(),
        "game": game,
        "challenger": game.history.challenger,
        "battlers": game.history.participants.all(),
        "assestsDir": "MMM/",
        "returnURL": reverse("MMM:home"),
        "error_message": "",
    }
    return _render(request, "MMM/viewGame.jinja2", context)


def viewGameAsPlayer(request, game_id, player_id):
    game = Game.objects.get(pk=game_id)
    current_battler = Player.objects.get(pk=player_id)
    request.session['player_id'] = player_id
    request.session.get('player_id')

    context = {
        "player_id": player_id,
        "player": current_battler,
        "game": game,
        "challenger": game.history.challenger,
        "battlers": game.history.participants.all(),
        "assestsDir": "MMM/",
        "submitUrl": reverse("MMM:confirmChallenge", args=(game.id, player_id)),
        "returnURL": reverse("MMM:home"),
        "error_message": "",
    }
    return _render(request, "MMM/viewGame.jinja2", context)

def createGame(request, player_id):
    if not CardOwnerHistory.objects.filter(cardOwner_id=player_id).exists():
        return redirect(reverse("MMM:viewPlayer", args=(player_id,)))

    new_game = Game.createHumanChallenge(player_id=player_id)
    new_game.save()
    context = {
        "cardOwner": CardOwnerHistory.objects.filter(cardOwner_id=player_id).first(),
        "newGameId": new_game.id,
        "decks": Deck.objects.filter(player_id=player_id),
        "players": Player.objects.exclude(id=player_id),
        "assestsDir": "MMM/",
        "submitUrl": reverse("MMM:initializeGame"),
        "returnURL": reverse("MMM:viewPlayer", args=(player_id,)),
        "error_message": "",
    }
    return _render(request, "MMM/createGame.jinja2", context)

def initializeGame(request):
    if request.method != "POST":
        return redirect(reverse("MMM:home"))

    new_game_id = int(request.POST["newGameIdValue"])
    challenger_id = int(request.POST["challenger"])
    challenge_id = int(request.POST["challengePlayer"])
    new_game_starting_deck = request.POST["startingDeck"]
    new_game_starting_card = int(request.POST["startingCard"])

    if new_game_starting_deck == "New":
        deck = Deck.create(player_id=challenger_id)
    else:
        deck = Deck.objects.get(pk=int(new_game_starting_deck))

    starting_card = Card.objects.get(pk=new_game_starting_card)
    if not deck.cards.filter(pk=new_game_starting_card).exists():
        deck.cards.add(starting_card)

    game = Game.objects.get(pk=new_game_id)
    human_participant = game.history.addHumanChallenger(challenger_id, new_game_starting_card, deck.id)

    if challenge_id == challenger_id:
        fallback_opponent = Player.objects.exclude(id=challenger_id).first()
        if fallback_opponent is None:
            raise Exception("no opponent available")
        challenge_id = fallback_opponent.id

    robot_participant = game.history.addRobotChallenger(challenge_id)
    if game.title == "new challenge":
        game.title = f"{human_participant.player.name} vs {robot_participant.player.name}"
        game.save(update_fields=["title"])

    return redirect(reverse("MMM:viewGameAsPlayer", args=(new_game_id, challenger_id)))


def confirmChallenge(request, game_id, player_id):
    if request.method != "POST":
        return redirect(reverse("MMM:viewGameAsPlayer", args=(game_id, player_id)))

    game = Game.objects.get(pk=game_id)
    ensure_game_initialized(game)
    return redirect(reverse("MMM:viewBoard", args=(game_id, player_id)))


def viewBoard(request, game_id, player_id, error_message="", clear_cookies=False, turn_phase=None, action_plays=None, timeline_steps=None):
    game = Game.objects.get(pk=game_id)
    current_participant = game.history.participants.get(player_id=player_id)
    gameCards = GameCard.objects.filter(game_id=game_id)

    if not gameCards.exists():
        return redirect(reverse("MMM:viewGameAsPlayer", args=(game_id, player_id)))

    board_url = reverse("MMM:viewBoard", args=(game.id, player_id))
    result_url = reverse("MMM:viewResult", args=(game.id, player_id))
        
    action_render = turn_phase is not None
    phase_from_cookie = turn_phase is None
    if phase_from_cookie:
        turn_phase = request.COOKIES.get(TURN_PHASE_COOKIE, "")

    bot_actions = []
    bot_timelines = []
    if phase_from_cookie and turn_phase == "enemy":
        finished, _, _ = game_outcome(game)
        if not finished and game.pendingSpecial is None:
            try:
                bot_actions, bot_timelines = run_bot_turn(
                    game, player_id, specials_autochoose(request)
                )
            except Exception as exc:
                bot_actions = []
                bot_timelines = []
                error_message = str(exc)
            game.roundNumber = max(game.roundNumber, 1) + 1
            game.save(update_fields=["roundNumber"])
            game.refresh_from_db(fields=["pendingSpecial"])
        plays_by_card = {}
        for bot_action in bot_actions:
            play = plays_by_card.setdefault(str(bot_action["cardId"]), dict(bot_action))
            play["laneValue"] = bot_action["laneValue"]
            play["flipFaceUp"] = bot_action["flipFaceUp"]
        action_plays = (action_plays or []) + list(plays_by_card.values())
        if bot_timelines:
            timeline_steps = (timeline_steps or []) + bot_timelines

    finished, _, _ = game_outcome(game)

    special_waiting = game.pendingSpecial is not None
    end_turn_blocked_reason = (
        END_TURN_MOVES_BLOCKED_TITLE
        if turn_phase == "playerMoves"
        else (SPECIAL_WAITING_MESSAGE if special_waiting and turn_phase != "enemy" else "")
    )
    draw_blocked_reason = SPECIAL_WAITING_MESSAGE if special_waiting else ""

    if not clear_cookies:
        clear_cookies = turn_phase == "enemy"

    sequence_render = action_render or clear_cookies or turn_phase == "enemy"
    if finished and not sequence_render:
        response = redirect(result_url)
        if TURN_PHASE_COOKIE in request.COOKIES:
            response.delete_cookie(TURN_PHASE_COOKIE, path=board_url)
        return response

    pre_shuffle_cards = _pre_shuffle_cards_by_participant(timeline_steps)
    own_board = context_board(gameCards, current_participant.id, pre_shuffle_cards.get(current_participant.id))
    enemy_boards = []
    for enemy_participant in game.history.participants.exclude(id=current_participant.id).select_related("player"):
        enemy_board = context_board(gameCards, enemy_participant.id, pre_shuffle_cards.get(enemy_participant.id))

        enemy_boards.append(
            {
                "participant": enemy_participant,
                "laneRows": enemy_board["laneRows"],
                "deckCount": enemy_board["deckCount"],
                "handCount": enemy_board["handCount"],
                "deckStack": enemy_board["deckStack"],
                "deckIndicators": enemy_board["deckIndicators"],
                "handCards": enemy_board["handCards"],
                "handFans": enemy_board["handFans"],
            }
        )

    context = {
        "player_id": player_id,
        "player": current_participant.player,
        "current_participant": current_participant,
        "game": game,
        "assestsDir": "MMM/",
        "error_message": error_message,
        "actionUrl": reverse("MMM:boardAction", args=(game.id, player_id)),
        "handCards": own_board["handCards"],
        "handFans": own_board["handFans"],
        "ownLaneRows": own_board["laneRows"],
        "ownDeckCount": own_board["deckCount"],
        "ownDeckStack": own_board["deckStack"],
        "ownDeckIndicators": own_board["deckIndicators"],
        "drawnCardsAmount": current_participant.drawnCardsAmount,
        "playedCardsAmount": current_participant.playedCardsAmount,
        "flippedCardsAmount": current_participant.flippedCardsAmount,
        "turnAllowances": current_participant.getTurnAllowances(),
        "enemyBoards": enemy_boards,
        "turnPhase": turn_phase,
        "pendingSpecial": game.pendingSpecial,
        "end_turn_blocked_reason": end_turn_blocked_reason,
        "draw_blocked_reason": draw_blocked_reason,
        "handCardDeckBlockedTitle": HAND_CARD_DECK_BLOCKED_TITLE,
        "nextUrl": result_url if finished and turn_phase != "playerMoves" else board_url,
        "actionPlays": action_plays or [],
        "timelineSteps": timeline_steps or [],
        "cardZoomEnabled": card_zoom_enabled(request),
        "shortcutHoldMs": shortcut_hold_ms(request),
        "soundsEnabled": sounds_enabled(request),
    }
    response = _render(request, "MMM/battle/viewBoard.jinja2", context, clear_cookies=clear_cookies)

    if phase_from_cookie:
        if turn_phase == "enemy":
            if finished:
                response.delete_cookie(TURN_PHASE_COOKIE, path=board_url)
            else:
                response.set_cookie(TURN_PHASE_COOKIE, "player", path=board_url)
        elif turn_phase == "player":
            response.delete_cookie(TURN_PHASE_COOKIE, path=board_url)
    return response

def boardAction(request, game_id, player_id):
    if request.method != "POST":
        return redirect(reverse("MMM:viewBoard", args=(game_id, player_id)))

    game = Game.objects.get(pk=game_id)
    current_participant = game.history.participants.get(player_id=player_id)
    ensure_game_initialized(game)

    action = request.POST.get("action", "")
    focused_hand_card_raw = request.POST.get("focused_hand_card", "")
    if focused_hand_card_raw.isdigit():
        focused_hand_card = int(focused_hand_card_raw)
        if 1 <= focused_hand_card <= 6561:
            current_participant.focusedHandCard = focused_hand_card
            current_participant.save(update_fields=["focusedHandCard"])
    action_plays, timeline_steps, error_message = perform_board_action(
        game,
        current_participant,
        action,
        cookie_staged_plays(request.COOKIES, game),
        specials_autochoose=specials_autochoose(request),
    )

    request.session['plays'] = []
    end_turn_done = (action == "end_turn" and not error_message) or (action == "draw" and bool(timeline_steps))
    # Set playerMoves phase when specials trigger on draw, so the JS
    # plays the timeline animation (otherwise the empty phase skips it).
    needs_timeline_play = bool(timeline_steps)
    response = viewBoard(
        request,
        game_id,
        player_id,
        error_message=error_message,
        clear_cookies=True,
        turn_phase="playerMoves" if (end_turn_done or needs_timeline_play) else "",
        action_plays=action_plays,
        timeline_steps=timeline_steps,
    )
    if end_turn_done:
        response.set_cookie(
            TURN_PHASE_COOKIE, "enemy",
            path=reverse("MMM:viewBoard", args=(game.id, player_id)),
        )
    return response

def viewResult(request, game_id, player_id):
    game = Game.objects.get(pk=game_id)
    current_participant = game.history.participants.get(player_id=player_id)
    finished, win, last_participants = game_outcome(game)
    if not finished:
        return redirect(reverse("MMM:viewBoard", args=(game_id, player_id)))

    context = {
        "player": current_participant.player,
        "game": game,
        "lastParticipants": last_participants,
        "result": win and "winners" or "losers",
        "participants": game.history.participants.all(),
        "playAgainUrl": reverse("MMM:viewPlayer", args=(player_id,)),
    }
    return _render(request, "MMM/battle/viewResult.jinja2", context)

def resetGames(request):
    reset_games()
    return redirect(reverse("MMM:home"))

def _render(request, template_name, context, clear_cookies=False):
    template = loader.get_template(template_name)
    
    if clear_cookies:
        context = _addLoadingAnimations(context, request)
    response = HttpResponse(template.render(context, request))
    if "action" in request.path:
        requestPath = request.path[0: request.path.rfind("action")]
    else:
        requestPath = request.path

    if clear_cookies:
        for cookie in request.COOKIES:
            if cookie in ("sessionid", "csrftoken", TURN_PHASE_COOKIE):
                continue
            response.delete_cookie(cookie, path=requestPath)
    return response

def _addLoadingAnimations(context, request):
    plays = list(context.get("actionPlays", []))
    game = context.get("game")
    game_card_participants = {
        str(card_id): participant_id
        for card_id, participant_id in GameCard.objects.filter(game_id=game.id).values_list("id", "user_id")
    } if game else {}
    for cookie_name, cookie_value in request.COOKIES.items():
        if cookie_name not in game_card_participants or not cookie_value:
            continue
        payload = parse_play_cookie_payload(cookie_value)
        plays.append(
            {
                "cardId": cookie_name,
                "participantId": game_card_participants[cookie_name],
                "laneValue": payload["laneValue"],
                "sourceLane": payload["sourceLane"],
                "sourceOrdinal": payload["sourceOrdinal"],
                "flipFaceUp": payload["flipFaceUp"],
            }
        )
    context["handCards"] = _update_moved_hand_cards(context["handCards"], plays)
    context["handFans"] = chunk_hand_cards(context["handCards"])
    trust_sources = _timeline_trust_sources(context.get("timelineSteps"))
    context["ownLaneRows"] = _stage_trusted_cards_on_lanes(
        context["ownLaneRows"],
        trust_sources.get(context["current_participant"].id, {}),
    )
    context["ownLaneRows"] = _update_played_cards(context["ownLaneRows"], plays)
    for enemy_board in context.get("enemyBoards", []):
        enemy_trust_sources = trust_sources.get(enemy_board["participant"].id, {})
        if enemy_trust_sources:
            enemy_board["laneRows"] = _stage_trusted_cards_on_lanes(
                enemy_board["laneRows"], enemy_trust_sources
            )
        enemy_plays = [
            play
            for play in plays
            if play["participantId"] == enemy_board["participant"].id
        ]
        if enemy_plays:
            enemy_board["laneRows"] = _update_played_cards(enemy_board["laneRows"], enemy_plays)
            enemy_board["handCards"] = _update_moved_hand_cards(
                enemy_board["handCards"], enemy_plays
            )
    return context


def _mark_card_as_loading(card, play):
    if play["sourceLane"] is not None:
        card.state.lane = play["sourceLane"]
    if play["sourceOrdinal"] is not None:
        card.state.laneOrdinal = play["sourceOrdinal"]
    card.cssClass = "loading"


def _update_moved_hand_cards(hand_cards, plays):
    for play in plays:
        card_id = int(play["cardId"])
        for card in hand_cards:
            if card.id == card_id:
                _mark_card_as_loading(card, play)
    return hand_cards


def _pre_shuffle_cards_by_participant(timeline_steps):
    """Group the timeline's shuffle-back entries per participant; a card a
    card-effect step plays out of the hand keeps its hand slot for the
    render instead of its played lane, so it stays visible in the hand
    until its flight departs and lands in the lane; context_board renders
    the shuffled-back cards on their pre-shuffle lanes and hand slots —
    the drawn card of the deck-emptying draw included, staged in the hand
    for its deck->hand flight."""
    pre_shuffle_cards = {}
    played_hand_ordinals = {}
    for step in timeline_steps or []:
        if step["kind"] == "card-effect":
            for card in step["affectedCards"]:
                if card["sourceLane"] == 0 and card["destinationLane"] > 0:
                    played_hand_ordinals.setdefault(step["participantId"], {})[card["cardId"]] = card["sourceOrdinal"]
            continue
        if step["kind"] != "shuffle-back":
            continue
        hand_ordinals = played_hand_ordinals.get(step["participantId"], {})
        entries = pre_shuffle_cards.setdefault(step["participantId"], [])
        for card in step["affectedCards"]:
            if card["cardId"] in hand_ordinals:
                card = {**card, "sourceLane": 0, "sourceOrdinal": hand_ordinals[card["cardId"]]}
            entries.append(card)
    return pre_shuffle_cards


def _timeline_trust_sources(timeline_steps):
    """The timeline's trust card-effects per participant: which cards the
    special newly trusted and the lane slot each one still sits on."""
    trust_sources = {}
    for step in timeline_steps or []:
        if step["kind"] != "card-effect":
            continue
        for card in step["affectedCards"]:
            if card["trust"]:
                trust_sources.setdefault(step["participantId"], {})[card["cardId"]] = card
    return trust_sources


def _stage_trusted_cards_on_lanes(lane_rows, trust_sources):
    """Render the timeline's newly trusted cards as untrusted lane cards on
    their pre-trust slots, so the trust card-effect flight carries each one
    into its lane's trusted row when the timeline plays."""
    if not trust_sources:
        return lane_rows
    for row in lane_rows:
        staged_cards = [card for card in row["trustedCards"] if card.id in trust_sources]
        if not staged_cards:
            continue
        row["trustedCards"] = [
            card for card in row["trustedCards"] if card.id not in trust_sources
        ]
        for card in staged_cards:
            source = trust_sources[card.id]
            card.state.trusted = False
            card.state.lane = source["sourceLane"]
            card.state.laneOrdinal = source["sourceOrdinal"]
        row["cards"] = _ordered_lane_cards(row["cards"] + staged_cards)
    return lane_rows


def _update_played_cards(lane_rows, plays):
    for play in plays:
        card_id = int(play["cardId"])
        for row in lane_rows:
            for card in row["cards"]:
                if card.id == card_id:
                    _mark_card_as_loading(card, play)
    return lane_rows
