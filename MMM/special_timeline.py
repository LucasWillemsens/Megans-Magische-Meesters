from MMM.models import GameCard

SPECIAL_TRIGGER = "special-trigger"
CARD_EFFECT = "card-effect"
PARTICIPANT_EFFECT = "participant-effect"
SHUFFLE_BACK = "shuffle-back"


def build_trigger_step(participant, banner, lane, order=0):
    return {
        "order": order,
        "kind": SPECIAL_TRIGGER,
        "banner": banner,
        "participantId": participant.id,
        "lane": lane,
        "affectedCards": [],
        "defeatedParticipantId": None,
        "fledParticipantId": None,
    }


def build_card_effect_step(participant, affected_cards, order=0):
    return {
        "order": order,
        "kind": CARD_EFFECT,
        "banner": "",
        "participantId": participant.id,
        "lane": max((c["destinationLane"] for c in affected_cards), default=None),
        "affectedCards": affected_cards,
        "defeatedParticipantId": None,
        "fledParticipantId": None,
    }


def build_participant_effect_step(participant, banner, defeated_id=None, fled_id=None, order=0):
    return {
        "order": order,
        "kind": PARTICIPANT_EFFECT,
        "banner": banner,
        "participantId": participant.id,
        "lane": None,
        "affectedCards": [],
        "defeatedParticipantId": defeated_id,
        "fledParticipantId": fled_id,
    }


def build_shuffle_step(participant, order=0):
    affected = []
    for card in participant.getShuffleEligibleCards():
        affected.append({
            "cardId": card.id,
            "sourceLane": card.state.lane,
            "sourceOrdinal": card.state.laneOrdinal,
            "destinationLane": -1,  # -1 means deck
            "destinationOrdinal": 0,
            "flipFaceUp": False,
            "trust": False,
        })
    return [{
        "order": order,
        "kind": SHUFFLE_BACK,
        "banner": "",
        "participantId": participant.id,
        "lane": None,
        "affectedCards": affected,
        "defeatedParticipantId": None,
        "fledParticipantId": None,
    }]


def build_int_timeline(participant, count, timeline, played_cards=None):
    if played_cards:
        hand_cards = list(GameCard.objects.filter(pk__in=[card["cardId"] for card in played_cards]).select_related("state", "card"))
        hand_ordinals = {card["cardId"]: card["sourceOrdinal"] for card in played_cards}
    else:
        hand_cards = list(GameCard.objects.filter(
            game_id=participant.getGame().id,
            user_id=participant.id,
            state__lane=0,
        ).select_related("state", "card"))
        hand_ordinals = {card.id: card.state.laneOrdinal for card in hand_cards}
    import random
    random.shuffle(hand_cards)
    chosen = hand_cards[:min(count, len(hand_cards))]

    banner = f"{participant.player.name} enacts master plan (max {count} cards)"
    timeline.append(build_trigger_step(participant, banner, lane=1))

    if chosen:
        affected = []
        for card in chosen:
            affected.append({
                "cardId": card.id,
                "sourceLane": 0,
                "sourceOrdinal": hand_ordinals[card.id],
                "destinationLane": card.state.lane,
                "destinationOrdinal": card.state.laneOrdinal,
                "flipFaceUp": False,
                "trust": False,
            })
        timeline.append(build_card_effect_step(participant, affected))


def build_spd_timeline(participant, speed, power, opponent, timeline):
    if opponent is None:
        return ""
    opponentInt, opponentSpd, opponentVis, opponentRes, opponentTactics, opponentPower, opponentInfluence = opponent.getStats()

    if opponentPower < power:
        banner = f"{participant.player.name} rushes down {opponent.player.name}"
        timeline.append(build_trigger_step(participant, banner, lane=2))
        return ""
    else:
        if opponentSpd < speed:
            banner = f"{participant.player.name} flees from {opponent.player.name} and steals a card"
            timeline.append(build_trigger_step(participant, banner, lane=2))
            timeline.append(build_participant_effect_step(
                participant, banner, fled_id=participant.id))
            return f"{participant.id} fled from {opponent.id}"
        else:
            banner = f"{participant.player.name} fails to flee from {opponent.player.name}"
            timeline.append(build_trigger_step(participant, banner, lane=2))
            return ""


def build_vis_timeline(participant, viciousness, opponent, timeline, outcome=None, trusted_res_card=None):
    if opponent is None:
        return ""
    opponentInt, opponentSpd, opponentVis, opponentRes, opponentTactics, opponentPower, opponentInfluence = opponent.getStats()

    if outcome is None:
        from MMM.battle_services import get_trustable_cards
        newTrustedResCards = get_trustable_cards(participant, [4])
        trusted_res_card = newTrustedResCards[0] if newTrustedResCards else None
        if trusted_res_card is None:
            outcome = "drain"
        elif opponentRes < viciousness:
            outcome = "win"
        else:
            outcome = "fail"

    if outcome == "drain":
        banner = f"{participant.player.name} drains the last of their resolve and is defeated"
        timeline.append(build_trigger_step(participant, banner, lane=3))
        timeline.append(build_participant_effect_step(
            participant, banner, defeated_id=participant.id))
        return banner
    elif outcome == "win":
        banner = f"{participant.player.name} attacks and defeats {opponent.player.name} ({viciousness} > {opponentRes})"
        timeline.append(build_trigger_step(participant, banner, lane=3))
        if trusted_res_card is not None:
            affected = [{
                "cardId": trusted_res_card.id,
                "sourceLane": trusted_res_card.state.lane,
                "sourceOrdinal": trusted_res_card.state.laneOrdinal,
                "destinationLane": trusted_res_card.state.lane,
                "destinationOrdinal": trusted_res_card.state.laneOrdinal,
                "flipFaceUp": False,
                "trust": True,
            }]
            timeline.append(build_card_effect_step(participant, affected))
        timeline.append(build_participant_effect_step(
            participant, banner, defeated_id=opponent.id))
        return banner
    else:
        banner = f"{participant.player.name} attacks {opponent.player.name} unsuccesfully ({viciousness} <= {opponentRes})"
        timeline.append(build_trigger_step(participant, banner, lane=3))
        if trusted_res_card is not None:
            affected = [{
                "cardId": trusted_res_card.id,
                "sourceLane": trusted_res_card.state.lane,
                "sourceOrdinal": trusted_res_card.state.laneOrdinal,
                "destinationLane": trusted_res_card.state.lane,
                "destinationOrdinal": trusted_res_card.state.laneOrdinal,
                "flipFaceUp": False,
                "trust": True,
            }]
            timeline.append(build_card_effect_step(participant, affected))
        return ""


def build_res_timeline(participant, count, timeline, card_ids=None):
    if card_ids:
        newCards = list(GameCard.objects.filter(pk__in=card_ids).select_related("state"))
    else:
        from MMM.battle_services import get_trustable_cards
        newCards = get_trustable_cards(participant)
    import random
    random.shuffle(newCards)
    chosen = newCards[:min(count, len(newCards))]

    banner = f"{participant.player.name} holds and trusts up to {count} cards"
    timeline.append(build_trigger_step(participant, banner, lane=4))

    if chosen:
        affected = []
        for card in chosen:
            affected.append({
                "cardId": card.id,
                "sourceLane": card.state.lane,
                "sourceOrdinal": card.state.laneOrdinal,
                "destinationLane": card.state.lane,
                "destinationOrdinal": card.state.laneOrdinal,
                "flipFaceUp": False,
                "trust": True,
            })
        timeline.append(build_card_effect_step(participant, affected))
