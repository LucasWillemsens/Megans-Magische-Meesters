import importlib
import base64
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from html.parser import HTMLParser
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from types import SimpleNamespace
from datetime import datetime, timedelta, timezone as clock_timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest import mock

import mysite.settings

from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import CommandError, call_command
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.conf import settings
from django.utils import timezone
from django.urls import reverse
from django.contrib.staticfiles import finders

from . import views
from . import battle_services
from . import dashboard_data
from . import opencode_server
from . import api_docs
from .band_views import NEWS_ITEMS
from .demo_flow import (
    DEMO_DECK_CARD_COUNT,
    create_demo_scenario,
    demo_player,
)
from .demo_greetings import (
    GENERIC_GREETINGS,
    LOGGED_IN_NAME_GREETINGS,
    NEW_VISITOR_GREETING,
    applicable_title_greetings,
    title_greeting,
)
from .models import (
    BattleHistory,
    BattleParticipant,
    Card,
    CardOwnerHistory,
    CardState,
    Deck,
    Game,
    GameCard,
    Player,
)

ADMIN_ACCOUNT_EMAIL = "paintedpillars@gmail.com"


def _verified_account(username, email):
    """Create the rows a completed Google sign-in leaves behind: an auth
    user with the address the provider verified, and that verified email
    address itself."""
    user = get_user_model().objects.create_user(username=username, email=email)
    EmailAddress.objects.create(user=user, email=email, verified=True, primary=True)
    return user

FAKE_ELEMENT_NAVIGATION_CORE = r'''const matchPart = (el, part) => {
    if (!el || !el.tagName) return false;
    const tagMatch = part.match(/^[a-zA-Z][\w-]*/);
    if (tagMatch && el.tagName.toLowerCase() !== tagMatch[0].toLowerCase()) return false;
    const idMatch = part.match(/#([\w-]+)/);
    if (idMatch && (el.id || '') !== idMatch[1]) return false;
    for (const cls of part.match(/\.([\w-]+)/g) || []) {
        if (!el.classList || !el.classList.contains(cls.slice(1))) return false;
    }
    const attrRe = /\[([\w-]+)(?:="([^"]*)")?\]/g;
    let match;
    while ((match = attrRe.exec(part))) {
        const value = el.getAttribute ? el.getAttribute(match[1]) : null;
        if (match[2] === undefined) {
            if (value === null) return false;
        } else if (String(value) !== match[2]) return false;
    }
    const notRe = /:not\(\.([\w-]+)\)/g;
    while ((match = notRe.exec(part))) {
        if (el.classList && el.classList.contains(match[1])) return false;
    }
    if (part.replace(/:not\([^)]*\)/g, '').includes(':')) return false;
    return true;
};

const matchChainFrom = (el, tokens) => {
    const last = tokens[tokens.length - 1];
    if (!matchPart(el, last.part)) return false;
    if (tokens.length === 1) return true;
    const rest = tokens.slice(0, -1);
    if (last.combinator === '>') {
        return Boolean(el.parentNode) && matchChainFrom(el.parentNode, rest);
    }
    let node = el.parentNode;
    while (node) {
        if (matchChainFrom(node, rest)) return true;
        node = node.parentNode;
    }
    return false;
};

const tokenizeChain = (chain) => {
    const tokens = [];
    const re = /(\s*>\s*|\s+)?([^>\s]+)/g;
    let match;
    while ((match = re.exec(chain)) !== null) {
        let combinator = null;
        if (match[1] && match[1].includes('>')) combinator = '>';
        else if (match[1] && match[1].trim() !== '') combinator = ' ';
        tokens.push({ part: match[2], combinator });
    }
    if (tokens.length > 0 && tokens[0].part === ':scope') {
        const [head, ...rest] = tokens;
        rest[0].combinator = '>';
        return rest;
    }
    return tokens;
};

const descendantsInOrder = (root) => {
    const result = [];
    const stack = [...root.children];
    while (stack.length) {
        const node = stack.shift();
        result.push(node);
        stack.unshift(...node.children);
    }
    return result;
};

class FakeElement {
    constructor(tag, className = '') {
        this.tagName = String(tag).toUpperCase();
        this.classes = new Set(String(className).split(/\s+/).filter(Boolean));
        this.attributes = new Map();
        this.dataset = {};
        this.children = [];
        this.parentNode = null;
        this.removed = false;
        this.id = '';
        this.title = '';
        this.eventHandlers = {};
        this.classList = {
            add: (...names) => names.forEach((name) => this.classes.add(name)),
            remove: (...names) => names.forEach((name) => this.classes.delete(name)),
            contains: (name) => this.classes.has(name),
            toggle: (name) => {
                if (this.classes.has(name)) this.classes.delete(name);
                else this.classes.add(name);
            },
        };
        this.style = {
            setProperty: () => {},
            getPropertyValue: () => '',
            getPropertyPriority: () => '',
            removeProperty: () => {},
        };
        this.getBoundingClientRect = () => ({ left: 0, top: 0, width: 10, height: 10 });
    }

    matches(selector) {
        return String(selector).split(',').some((part) => part.trim() &&
            matchChainFrom(this, tokenizeChain(part.trim())));
    }

    closest(selector) {
        let node = this;
        while (node) {
            if (node.matches(selector)) return node;
            node = node.parentNode;
        }
        return null;
    }

    querySelector(selector) {
        return this.querySelectorAll(selector)[0] ?? null;
    }

    querySelectorAll(selector) {
        const alternatives = String(selector).split(',').map(
            (part) => tokenizeChain(part.trim()),
        );
        return descendantsInOrder(this).filter((candidate) =>
            alternatives.some((tokens) => matchChainFrom(candidate, tokens)));
    }

    appendChild(child) {
        this.children.push(child);
        child.parentNode = this;
        return child;
    }

    insertBefore(newNode, reference) {
        let index = reference ? this.children.indexOf(reference) : this.children.length;
        if (index === -1) index = this.children.length;
        this.children.splice(index, 0, newNode);
        newNode.parentNode = this;
        return newNode;
    }

    get firstChild() {
        return this.children[0] ?? null;
    }

    contains(other) {
        let node = other;
        while (node) {
            if (node === this) return true;
            node = node.parentNode;
        }
        return false;
    }

    remove() {
        if (this.parentNode) {
            const index = this.parentNode.children.indexOf(this);
            if (index !== -1) this.parentNode.children.splice(index, 1);
        }
        this.parentNode = null;
        this.removed = true;
    }

    setAttribute(name, value) {
        this.attributes.set(name, String(value));
        if (name === 'id') this.id = String(value);
        if (/^[a-zA-Z][\w-]*$/.test(name)) this[name] = String(value);
        if (name === 'hidden') this.hidden = true;
    }

    getAttribute(name) {
        return this.attributes.has(name) ? this.attributes.get(name) : null;
    }

    removeAttribute(name) {
        this.attributes.delete(name);
    }

    hasAttribute(name) {
        return this.attributes.has(name);
    }

    addEventListener(name, handler) {
        (this.eventHandlers[name] ??= []).push(handler);
    }

    removeEventListener(name, handler) {
        this.eventHandlers[name] = (this.eventHandlers[name] ?? []).filter((h) => h !== handler);
    }

    replaceChildren(...replacements) {
        this.children.length = 0;
        for (const child of replacements) this.appendChild(child);
    }

    cloneNode(deep) {
        const clone = new FakeElement(this.tagName, [...this.classes].join(' '));
        this.attributes.forEach((value, name) => clone.setAttribute(name, value));
        if (this.id) clone.id = this.id;
        Object.assign(clone.dataset, this.dataset);
        if (deep) this.children.forEach((child) => clone.appendChild(child.cloneNode(true)));
        return clone;
    }
}
'''


FAKE_ELEMENT_DATASET_CORE = r'''
const matchPart = (el, part) => {
    if (!el || !el.tagName) return false;
    const tagMatch = part.match(/^[a-zA-Z][\w-]*/);
    if (tagMatch && el.tagName.toLowerCase() !== tagMatch[0].toLowerCase()) return false;
    const idMatch = part.match(/#([\w-]+)/);
    if (idMatch && (el.id || '') !== idMatch[1]) return false;
    for (const cls of part.match(/\.([\w-]+)/g) || []) {
        if (!el.classList || !el.classList.contains(cls.slice(1))) return false;
    }
    const attrRe = /\[([\w-]+)(?:="([^"]*)")?\]/g;
    let match;
    while ((match = attrRe.exec(part))) {
        const value = el.getAttribute ? el.getAttribute(match[1]) : null;
        if (match[2] === undefined) {
            if (value === null) return false;
        } else if (String(value) !== match[2]) return false;
    }
    const notRe = /:not\(\.([\w-]+)\)/g;
    while ((match = notRe.exec(part))) {
        if (el.classList && el.classList.contains(match[1])) return false;
    }
    if (part.replace(/:not\([^)]*\)/g, '').includes(':')) return false;
    return true;
};

const matchChainFrom = (el, tokens) => {
    const last = tokens[tokens.length - 1];
    if (!matchPart(el, last.part)) return false;
    if (tokens.length === 1) return true;
    const rest = tokens.slice(0, -1);
    if (last.combinator === '>') {
        return Boolean(el.parentNode) && matchChainFrom(el.parentNode, rest);
    }
    let node = el.parentNode;
    while (node) {
        if (matchChainFrom(node, rest)) return true;
        node = node.parentNode;
    }
    return false;
};

const tokenizeChain = (chain) => {
    const tokens = [];
    const re = /(\s*>\s*|\s+)?([^>\s]+)/g;
    let match;
    while ((match = re.exec(chain)) !== null) {
        let combinator = null;
        if (match[1] && match[1].includes('>')) combinator = '>';
        else if (match[1] && match[1].trim() !== '') combinator = ' ';
        tokens.push({ part: match[2], combinator });
    }
    if (tokens.length > 0 && tokens[0].part === ':scope') {
        const [head, ...rest] = tokens;
        rest[0].combinator = '>';
        return rest;
    }
    return tokens;
};

const descendantsInOrder = (root) => {
    const result = [];
    const stack = [...root.children];
    while (stack.length) {
        const node = stack.shift();
        result.push(node);
        stack.unshift(...node.children);
    }
    return result;
};

class FakeElement {
    constructor(tag, className = '') {
        this.tagName = String(tag).toUpperCase();
        this.classes = new Set(String(className).split(/\s+/).filter(Boolean));
        this.attributes = new Map();
        this.dataset = new Proxy({}, {
            set: (target, key, value) => {
                target[key] = value;
                this.setAttribute('data-' + String(key).replace(/[A-Z]/g, (c) => '-' + c.toLowerCase()), value);
                return true;
            },
            deleteProperty: (target, key) => {
                delete target[key];
                this.removeAttribute('data-' + String(key).replace(/[A-Z]/g, (c) => '-' + c.toLowerCase()));
                return true;
            },
        });
        this.children = [];
        this.parentNode = null;
        this.removed = false;
        this.id = '';
        this.title = '';
        this.eventHandlers = {};
        this.classList = {
            add: (...names) => names.forEach((name) => this.classes.add(name)),
            remove: (...names) => names.forEach((name) => this.classes.delete(name)),
            contains: (name) => this.classes.has(name),
            toggle: (name) => {
                if (this.classes.has(name)) this.classes.delete(name);
                else this.classes.add(name);
            },
        };
        this.style = {
            setProperty: () => {},
            getPropertyValue: () => '',
            getPropertyPriority: () => '',
            removeProperty: () => {},
        };
        this.getBoundingClientRect = () => ({ left: 0, top: 0, width: 10, height: 10 });
    }

    matches(selector) {
        return String(selector).split(',').some((part) => part.trim() &&
            matchChainFrom(this, tokenizeChain(part.trim())));
    }

    closest(selector) {
        let node = this;
        while (node) {
            if (node.matches(selector)) return node;
            node = node.parentNode;
        }
        return null;
    }

    querySelector(selector) {
        return this.querySelectorAll(selector)[0] ?? null;
    }

    querySelectorAll(selector) {
        const alternatives = String(selector).split(',').map(
            (part) => tokenizeChain(part.trim()),
        );
        return descendantsInOrder(this).filter((candidate) =>
            alternatives.some((tokens) => matchChainFrom(candidate, tokens)));
    }

    appendChild(child) {
        this.children.push(child);
        child.parentNode = this;
        return child;
    }

    insertBefore(newNode, reference) {
        let index = reference ? this.children.indexOf(reference) : this.children.length;
        if (index === -1) index = this.children.length;
        this.children.splice(index, 0, newNode);
        newNode.parentNode = this;
        return newNode;
    }

    get firstChild() {
        return this.children[0] ?? null;
    }

    contains(other) {
        let node = other;
        while (node) {
            if (node === this) return true;
            node = node.parentNode;
        }
        return false;
    }

    remove() {
        if (this.parentNode) {
            const index = this.parentNode.children.indexOf(this);
            if (index !== -1) this.parentNode.children.splice(index, 1);
        }
        this.parentNode = null;
        this.removed = true;
    }

    setAttribute(name, value) {
        this.attributes.set(name, String(value));
        if (name === 'id') this.id = String(value);
        if (/^[a-zA-Z][\w-]*$/.test(name)) this[name] = String(value);
        if (name === 'hidden') this.hidden = true;
    }

    getAttribute(name) {
        return this.attributes.has(name) ? this.attributes.get(name) : null;
    }

    removeAttribute(name) {
        this.attributes.delete(name);
    }

    hasAttribute(name) {
        return this.attributes.has(name);
    }

    addEventListener(name, handler) {
        (this.eventHandlers[name] ??= []).push(handler);
    }

    removeEventListener(name, handler) {
        this.eventHandlers[name] = (this.eventHandlers[name] ?? []).filter((h) => h !== handler);
    }

    cloneNode(deep) {
        const clone = new FakeElement(this.tagName, [...this.classes].join(' '));
        this.attributes.forEach((value, name) => clone.setAttribute(name, value));
        if (this.id) clone.id = this.id;
        Object.assign(clone.dataset, this.dataset);
        if (deep) this.children.forEach((child) => clone.appendChild(child.cloneNode(true)));
        return clone;
    }
}
'''


CSS_CASCADE_ENGINE_JS = r'''
const cssRules = [];
const collectCssRules = (cssText, sheetOrder) => {
    const bareText = cssText.replace(/\/\*[\s\S]*?\*\//g, '');
    const rulePattern = /([^{}]+)\{([^{}]*)\}/g;
    let match;
    while ((match = rulePattern.exec(bareText)) !== null) {
        for (const rawSelector of match[1].split(',')) {
            const selector = rawSelector.trim();
            if (!/^[.#a-zA-Z]/.test(selector)) continue;
            cssRules.push({ selector, body: match[2], order: sheetOrder, ruleIndex: cssRules.length });
        }
    }
};

const parseCompound = (part) => {
    if (part.includes('::') || part.includes('&')) return null;
    const nots = [];
    const attrs = [];
    let nthChild = null;
    const stripped = part
        .replace(/\[([\w-]+)(?:="([^"]*)")?\]/g, (_, name, value) => {
            attrs.push({ name, value });
            return '';
        })
        .replace(/:not\(\.([\w-]+)\)/g, (_, cls) => { nots.push(cls); return ''; })
        .replace(/:nth-child\((\d+)\)/g, (_, index) => { nthChild = Number(index); return ''; });
    const focusWithin = /:focus-within/.test(stripped);
    const active = /:active/.test(stripped);
    const cleaned = stripped.replace(/:focus-within/g, '').replace(/:active/g, '');
    if (cleaned.includes(':')) return null;
    const tagMatch = cleaned.match(/^[a-zA-Z][\w-]*/);
    const idMatch = cleaned.match(/#([\w-]+)/);
    return {
        tag: tagMatch ? tagMatch[0].toLowerCase() : null,
        classes: (cleaned.match(/\.([\w-]+)/g) || []).map((cls) => cls.slice(1)),
        id: idMatch ? idMatch[1] : null,
        nots,
        attrs,
        nthChild,
        focusWithin,
        active,
    };
};

const tokenizeCssChain = (chain) => {
    const tokens = [];
    const pattern = /(\s*>\s*|\s+)?([^>\s]+)/g;
    let match;
    while ((match = pattern.exec(chain)) !== null) {
        let combinator = null;
        if (match[1] && match[1].includes('>')) combinator = '>';
        else if (match[1] && match[1].trim() !== '') combinator = ' ';
        tokens.push({ part: match[2], combinator });
    }
    return tokens;
};

const specificityOf = (tokens) => {
    let ids = 0;
    let classes = 0;
    let elements = 0;
    for (const token of tokens) {
        const compound = parseCompound(token.part);
        if (!compound) return null;
        if (compound.id) ids += 1;
        classes += compound.classes.length + compound.nots.length + compound.attrs.length;
        if (compound.nthChild !== null) classes += 1;
        if (compound.focusWithin) classes += 1;
        if (compound.active) classes += 1;
        if (compound.tag) elements += 1;
    }
    return [ids, classes, elements];
};

const focusWithinMatches = (el, states) => {
    if (states.focusElement) {
        let node = states.focusElement;
        while (node) {
            if (node === el) return true;
            node = node.parentNode;
        }
        return false;
    }
    return Boolean(states.focusWithin);
};

const matchesCssChain = (el, tokens, states) => {
    const last = tokens[tokens.length - 1];
    const compound = parseCompound(last.part);
    if (!compound) return false;
    if (compound.tag && el.tagName.toLowerCase() !== compound.tag) return false;
    if (compound.id && el.id !== compound.id) return false;
    for (const cls of compound.classes) if (!el.classes.has(cls)) return false;
    for (const cls of compound.nots) if (el.classes.has(cls)) return false;
    for (const attr of compound.attrs) {
        const value = typeof el.getAttribute === 'function' ? el.getAttribute(attr.name) : null;
        if (attr.value === undefined) {
            if (value === null) return false;
        } else if (String(value) !== attr.value) return false;
    }
    if (compound.nthChild !== null) {
        const siblings = el.parentNode ? el.parentNode.children : [];
        if (siblings.indexOf(el) + 1 !== compound.nthChild) return false;
    }
    if (compound.focusWithin && !focusWithinMatches(el, states)) return false;
    if (compound.active && !states.active) return false;
    if (tokens.length === 1) return true;
    const rest = tokens.slice(0, -1);
    if (last.combinator === '>') {
        return Boolean(el.parentNode) && matchesCssChain(el.parentNode, rest, states);
    }
    let node = el.parentNode;
    while (node) {
        if (matchesCssChain(node, rest, states)) return true;
        node = node.parentNode;
    }
    return false;
};

const declarationsOf = (ruleBody) => {
    const declarations = [];
    for (const raw of ruleBody.split(';')) {
        const colon = raw.indexOf(':');
        if (colon === -1) continue;
        const property = raw.slice(0, colon).trim();
        let value = raw.slice(colon + 1).trim();
        if (!/^[a-zA-Z-]+$/.test(property) || !value) continue;
        let important = false;
        if (value.endsWith('!important')) {
            important = true;
            value = value.slice(0, -'!important'.length).trim();
        }
        declarations.push({ property: property.toLowerCase(), value, important });
    }
    return declarations;
};

const cascadeBeats = (candidate, winner) => {
    if (candidate.important !== winner.important) return candidate.important;
    for (let i = 0; i < 3; i += 1) {
        if (candidate.specificity[i] !== winner.specificity[i]) {
            return candidate.specificity[i] > winner.specificity[i];
        }
    }
    if (candidate.order !== winner.order) return candidate.order > winner.order;
    return candidate.ruleIndex > winner.ruleIndex;
};

const effectiveProperty = (el, states, property) => {
    let winner = null;
    for (const rule of cssRules) {
        const tokens = tokenizeCssChain(rule.selector);
        if (tokens.length === 0) continue;
        const specificity = specificityOf(tokens);
        if (!specificity || !matchesCssChain(el, tokens, states)) continue;
        const declaration = declarationsOf(rule.body).find((d) => d.property === property);
        if (!declaration) continue;
        const candidate = {
            important: declaration.important,
            specificity,
            order: rule.order,
            ruleIndex: rule.ruleIndex,
            value: declaration.value,
        };
        if (!winner || cascadeBeats(candidate, winner)) winner = candidate;
    }
    return winner ? winner.value : null;
};
'''


class BattleBoardFixture(TestCase):
    """Two-participant game fixture shared by browser and API tests."""

    def _create_owned_card(self, owner_history, title, card_type):
        card = Card.objects.create(title=title, artSource="", cardType=card_type)
        card.ownerHistory.add(owner_history)
        return card

    def _initialize_with_hand_card(self, participant, card, ordinal=99):
        participant.startWithDeckInRandomOrder(initializeStartingCard=True)
        game_card = GameCard.objects.get(
            game_id=self.game.id,
            user_id=participant.id,
            card_id=card.id,
        )
        game_card.state.draw()
        game_card.state.updateOrdinal(ordinal)
        game_card.state.save()
        return game_card

    def _replace_deck_with_count(self, participant, count):
        GameCard.objects.filter(
            game_id=self.game.id,
            user_id=participant.id,
        ).delete()
        for index in range(count):
            card = Card.objects.create(
                title=f"{participant.player.name}-deck-{count}-{index}",
                artSource="",
                cardType=index % 4,
            )
            game_card = GameCard.create(card.id, self.game.id, participant.id)
            game_card.save()
            game_card.state.inDeck = True
            game_card.state.lane = -(index + 1)
            game_card.state.laneOrdinal = 0
            game_card.state.faceDown = True
            game_card.state.trusted = False
            game_card.state.save()
        if count == 0:
            card = Card.objects.create(
                title=f"{participant.player.name}-empty-deck-board-card",
                artSource="",
                cardType=0,
            )
            game_card = GameCard.create(card.id, self.game.id, participant.id)
            game_card.save()
            game_card.state.inDeck = False
            game_card.state.lane = 1
            game_card.state.laneOrdinal = 1
            game_card.state.faceDown = False
            game_card.state.trusted = True
            game_card.state.save()

    def _replace_hand_with_count(self, participant, count):
        GameCard.objects.filter(
            game_id=self.game.id,
            user_id=participant.id,
        ).delete()
        for index in range(count):
            card = Card.objects.create(
                title=f"{participant.player.name}-hand-{count}-{index}",
                artSource="",
                cardType=index % 4,
            )
            game_card = GameCard.create(card.id, self.game.id, participant.id)
            game_card.save()
            game_card.state.draw()
            game_card.state.updateOrdinal(index + 1)
            game_card.state.save()

    def setUp(self):
        self.human = Player.objects.create(name="Human")
        self.bot = Player.objects.create(name="Bot")

        human_owner = CardOwnerHistory.objects.create(cardOwner=self.human)
        bot_owner = CardOwnerHistory.objects.create(cardOwner=self.bot)

        self.human_cards = [
            self._create_owned_card(human_owner, f"Human-{index}", index % 4) for index in range(4)
        ]
        self.bot_cards = [
            self._create_owned_card(bot_owner, f"Bot-{index}", index % 4) for index in range(4)
        ]

        self.human_deck = Deck.create(
            self.human.id,
            deckTitle="Human deck",
            newDescription="test deck",
            newDeckCards=self.human_cards,
        )
        self.bot_deck = Deck.create(
            self.bot.id,
            deckTitle="Bot deck",
            newDescription="test deck",
            newDeckCards=self.bot_cards,
        )

        history = BattleHistory.objects.create(challenger=self.human)
        self.game = Game.objects.create(title="Test game", history=history, roundNumber=0)
        self.human_participant = history.addHumanChallenger(
            challengerPlayer_id=self.human.id,
            startingCard_id=self.human_cards[0].id,
            deck_id=self.human_deck.id,
        )
        self.bot_participant = history.addRobotChallenger(
            challengerPlayer_id=self.bot.id,
            startingCard_id=self.bot_cards[0].id,
            deck_id=self.bot_deck.id,
        )


class BattleFlowTests(BattleBoardFixture):
    def test_turn_allowances_match_fresh_board(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)

        allowances = self.human_participant.getTurnAllowances()
        self.assertEqual(allowances["draws_left"], 2)
        self.assertEqual(allowances["flips_left"], 1)
        self.assertEqual(allowances["plays_left"], 3)
        self.assertEqual(allowances["int_count"], 1)
        self.assertEqual(allowances["spd_count"], 0)
        self.assertEqual(allowances["tactics"], 1)
        self.assertEqual(allowances["drawn"], 0)
        self.assertEqual(allowances["played"], 0)
        self.assertEqual(allowances["flipped"], 0)
        for key in ("draw", "play", "flip"):
            self.assertIn(key, allowances["blocked_titles"])

    def test_draw_parity(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        draw_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)

        draws_left = self.human_participant.getTurnAllowances()["draws_left"]
        self.assertEqual(draws_left, 2)

        for i in range(draws_left):
            response = self.client.post(draw_url, {"action": "draw"})
            self.assertNotContains(response, "Action error")

        # At this point drawnCardsAmount == 2, draws_left should be 0
        self.human_participant.refresh_from_db()
        self.assertEqual(self.human_participant.getTurnAllowances()["draws_left"], 0)

        # The (draws_left+1)th POST must fail with the enforcement error
        response = self.client.post(draw_url, {"action": "draw"})
        self.assertContains(response, "Action error")
        self.assertContains(response, "cannot draw more cards")

    def test_space_draw_roundtrip_restores_draw_button_focusability(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        draw_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)

        response = self.client.get(board_url)
        self.assertContains(
            response, '<button type="submit" class="card back draw" title="Draw card">'
        )
        self.assertContains(response, '<script type="module" src="/static/cardDragDrop.js"></script>')
        self.assertContains(
            response, '<script type="module" src="/static/loadingAnimations.js"></script>'
        )

        response = self.client.post(draw_url, {"action": "draw"})
        self.assertNotContains(response, "Action error")
        loading_tag = re.search(
            r'<li class="cardContainer loading"[^>]*>', response.content.decode()
        )
        self.assertIsNotNone(loading_tag)
        self.assertIn('data-source-lane="-', loading_tag.group(0))
        self.assertEqual([name for name in response.cookies if name.isdigit()], [])
        self.assertNotIn("turn_phase", response.cookies)

        # the focus restore target must survive the space-draw reload itself
        response = self.client.get(board_url)
        self.assertContains(
            response, '<button type="submit" class="card back draw" title="Draw card">'
        )
        self.assertNotContains(response, 'data-phase=')

        response = self.client.post(draw_url, {"action": "draw"})
        self.assertNotContains(response, "Action error")
        response = self.client.get(board_url)
        content = response.content.decode()
        self.assertRegex(content, r'class="card back draw blocked" disabled title="Draw limit reached')
        self.assertRegex(content, r'class="deck blocked(?:\s|")')

    def test_space_draw_roundtrip_renders_no_draw_button_when_deck_is_depleted(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        draw_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        self._replace_deck_with_count(self.human_participant, 0)

        response = self.client.post(draw_url, {"action": "draw"})
        self.assertContains(response, "No cards left in")
        self.assertNotContains(response, "cardContainer loading")

        response = self.client.get(board_url)
        self.assertContains(response, '<div class="card back emptyDeck">')
        self.assertNotContains(response, 'class="card back draw"')
        self.assertNotContains(response, 'data-phase=')

    def test_board_renders_turn_limits_data(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        response = self.client.get(board_url)
        content = response.content.decode()

        self.assertIn('id="turnLimits"', content)
        self.assertIn('data-draws-left="2"', content)
        self.assertIn('data-plays-left="3"', content)
        self.assertIn('data-flips-left="1"', content)
        self.assertIn("0d", content)
        self.assertIn("0p", content)
        self.assertIn("0f", content)

    def test_hand_fans_preserve_order_and_repeat_every_nine_cards(self):
        self.client.post(reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id]))
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        for hand_count, expected_fan_sizes in (
            (9, [9]),
            (10, [9, 1]),
            (18, [9, 9]),
            (19, [9, 9, 1]),
        ):
            self._replace_hand_with_count(self.human_participant, hand_count)
            response = self.client.get(board_url)
            content = response.content.decode()
            fan_matches = re.findall(
                r'<ul class="hand hand-fan" data-fan-index="(\d+)">(.*?)</ul>',
                content,
                re.DOTALL,
            )

            self.assertEqual(
                [int(index) for index, _ in fan_matches],
                list(range(len(expected_fan_sizes))),
            )
            self.assertEqual(
                [fan_html.count('class="cardContainer') for _, fan_html in fan_matches],
                expected_fan_sizes,
            )
            self.assertEqual(
                [
                    card.state.laneOrdinal
                    for card in GameCard.objects.filter(
                        game_id=self.game.id,
                        user_id=self.human_participant.id,
                        state__lane=0,
                    ).order_by("state__laneOrdinal")
                ],
                list(range(1, hand_count + 1)),
            )

    def test_empty_hand_has_one_fan_placeholder(self):
        self.client.post(reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id]))
        self._replace_hand_with_count(self.human_participant, 0)
        response = self.client.get(reverse("MMM:viewBoard", args=[self.game.id, self.human.id]))
        content = response.content.decode()
        fan_matches = re.findall(
            r'<ul class="hand hand-fan" data-fan-index="(\d+)">(.*?)</ul>',
            content,
            re.DOTALL,
        )

        self.assertEqual(len(fan_matches), 1)
        self.assertEqual(fan_matches[0][0], "0")
        self.assertIn("emptyHand", fan_matches[0][1])
        self.assertEqual(content.count("emptyHand"), 1)

    def test_hand_fan_cards_keep_action_and_source_attributes(self):
        self.client.post(reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id]))
        self._replace_hand_with_count(self.human_participant, 14)
        response = self.client.get(reverse("MMM:viewBoard", args=[self.game.id, self.human.id]))
        content = response.content.decode()
        hand_fans = re.findall(
            r'<ul class="hand hand-fan" data-fan-index="\d+">(.*?)</ul>',
            content,
            re.DOTALL,
        )
        hand_html = "".join(hand_fans)
        hand_card_ids = re.findall(
            r'<li class="cardContainer [^>]+data-card-id="([^"]+)"[^>]*>',
            hand_html,
        )

        self.assertEqual(len(hand_card_ids), 14)
        self.assertEqual(len(set(hand_card_ids)), 14)
        for card in GameCard.objects.filter(
            game_id=self.game.id, user_id=self.human_participant.id, state__lane=0
        ):
            self.assertIn(str(card.id), hand_card_ids)
        self.assertEqual(hand_html.count('name="card_id"'), 14)
        hidden_card_id_values = re.findall(r'name="card_id" value="([^"]+)"', hand_html)
        self.assertEqual(set(hidden_card_id_values), set(hand_card_ids))
        self.assertEqual(hand_html.count('data-source-lane="0"'), 14)
        self.assertEqual(hand_html.count('data-source-ordinal="'), 14)
        self.assertEqual(hand_html.count('draggable="true"'), 14)
        self.assertEqual(hand_html.count('tabindex="0"'), 14)

        self.assertNotIn("cardActionForm", hand_html)
        self.assertNotIn("cardActionButton", hand_html)

    def test_play_budget_blocks_cards_in_every_hand_fan(self):
        self.client.post(reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id]))
        self._replace_hand_with_count(self.human_participant, 14)
        self.human_participant.playedCardsAmount = 3
        self.human_participant.save(update_fields=["playedCardsAmount"])

        response = self.client.get(reverse("MMM:viewBoard", args=[self.game.id, self.human.id]))
        fan_matches = re.findall(
            r'<ul class="hand hand-fan" data-fan-index="\d+">(.*?)</ul>',
            response.content.decode(),
            re.DOTALL,
        )

        self.assertEqual([fan.count("cardContainer") for fan in fan_matches], [9, 5])
        for fan in fan_matches:
            self.assertEqual(fan.count("blocked"), fan.count("cardContainer"))
            self.assertEqual(fan.count('aria-disabled="true"'), fan.count("cardContainer"))
            self.assertEqual(
                len(re.findall(r'<li class="cardContainer[^>]*draggable="false"', fan)),
                fan.count("cardContainer"),
            )
            self.assertNotIn("tabindex", fan)

    def test_artless_cards_render_with_css_playing_card_markup(self):
        from mysite.jinja2 import (
            playing_card_default_name,
            playing_card_rank_class,
            playing_card_rank_display,
            playing_card_suit_class,
        )

        helper_card = SimpleNamespace(id=9, cardType=1)
        self.assertEqual(playing_card_rank_class(helper_card), "rank-j")
        self.assertEqual(playing_card_rank_display(helper_card), "J")
        self.assertEqual(playing_card_suit_class(helper_card), "spades")
        self.assertEqual(playing_card_default_name(helper_card), "Jack of Spades")

        card = self.human_cards[0]
        response = self.client.get(reverse("MMM:viewCard", args=[card.id]))
        content = response.content.decode()
        self.assertIn("/static/MMM/1flubeltje.jpg", content)
        self.assertNotIn("playing-card-spotlight card staticCard", content)

        card.artSource = "static"
        card.save(update_fields=["artSource"])
        response = self.client.get(reverse("MMM:viewCard", args=[card.id]))
        content = response.content.decode()
        rank_class = playing_card_rank_class(card)
        suit_class = playing_card_suit_class(card)
        self.assertIn(
            f'class="spotlight playing-card-spotlight card staticCard {rank_class} {suit_class}"',
            content,
        )
        self.assertIn(
            f'<span class="rank">{playing_card_rank_display(card)}</span>',
            content,
        )
        self.assertNotIn("1flubeltje.jpg", content)

    def test_generated_deck_cards_use_css_markup_in_collection(self):
        from io import StringIO
        from django.core.management import call_command
        from mysite.jinja2 import playing_card_rank_class, playing_card_suit_class

        lucas = Player.objects.create(name="Lucas")
        owner_history = CardOwnerHistory.objects.create(cardOwner=lucas)
        legacy_card = Card.objects.create(
            title="Two of Clubs", artSource="", cardType=0
        )
        legacy_card.ownerHistory.add(owner_history)

        call_command("add_deck_cards", stdout=StringIO())
        call_command("add_deck_cards", stdout=StringIO())
        legacy_card.refresh_from_db()
        self.assertEqual(legacy_card.artSource, "static")
        self.assertEqual(
            Card.objects.filter(ownerHistory=owner_history).count(),
            52,
        )
        generated_card = Card.objects.filter(
            ownerHistory__cardOwner=lucas,
        ).order_by("id").first()

        response = self.client.get(reverse("MMM:viewPlayer", args=[lucas.id]))
        content = response.content.decode()
        self.assertIn(
            f'class="card smallCard staticCard {playing_card_rank_class(generated_card)} '
            f'{playing_card_suit_class(generated_card)}"',
            content,
        )
        self.assertIn(f'href="{reverse("MMM:viewCard", args=[generated_card.id])}"', content)
        self.assertNotIn("/static/1flubeltje.jpg", content)
        self.assertNotIn("class=\"cardTitle\">Two of Clubs", content)
        self.assertIn("Intelligence", content)

    def test_confirm_is_idempotent(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        self.client.post(confirm_url)

        human_game_cards = GameCard.objects.filter(game_id=self.game.id, user_id=self.human_participant.id)
        self.assertEqual(human_game_cards.count(), self.human_deck.cards.count())
        self.assertEqual(human_game_cards.values("card_id").distinct().count(), human_game_cards.count())

    def test_drawing_cards_never_duplicates(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        draw_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)

        drawable_cards = GameCard.objects.filter(
            game_id=self.game.id,
            user_id=self.human_participant.id,
            state__inDeck=True,
        ).count()
        for _ in range(drawable_cards + 2):
            self.client.post(draw_url, {"action": "draw"})

        hand_cards = list(
            GameCard.objects.filter(game_id=self.game.id, user_id=self.human_participant.id, state__lane=0)
            .values_list("card_id", flat=True)
        )

        self.assertLessEqual(len(hand_cards), drawable_cards)
        self.assertEqual(len(hand_cards), len(set(hand_cards)))

    def test_play_cookie_payload_contains_source_state(self):
        payload = battle_services.parse_play_cookie_payload(
            '{"laneValue": 2, "sourceLane": 0, "sourceOrdinal": 3, "flipFaceUp": true}'
        )

        self.assertEqual(payload["laneValue"], 2)
        self.assertEqual(payload["sourceLane"], 0)
        self.assertEqual(payload["sourceOrdinal"], 3)
        self.assertTrue(payload["flipFaceUp"])

    def test_starting_card_has_positive_ordinal_and_occupies_trusted_lane(self):
        self.human_participant.startWithDeckInRandomOrder(initializeStartingCard=True)

        starting_card = GameCard.objects.get(
            game_id=self.game.id,
            user_id=self.human_participant.id,
            card_id=self.human_cards[0].id,
        )

        self.assertEqual(starting_card.state.lane, 1)
        self.assertEqual(starting_card.state.laneOrdinal, 1)
        self.assertTrue(starting_card.state.trusted)

    def test_play_card_uses_trusted_destination_max_not_hand_or_source_ordinal(self):
        hand_card = self._initialize_with_hand_card(
            self.human_participant,
            self.human_cards[1],
        )

        played_card = self.human_participant.playCard(
            hand_card.id,
            lane=1,
            sourceLane=0,
            sourceOrdinal=99,
        )

        self.assertEqual(played_card.state.laneOrdinal, 2)
        self.assertEqual(
            GameCard.objects.get(pk=played_card.id).state.laneOrdinal,
            2,
        )
        intelligence_lane = next(
            lane
            for lane in battle_services.context_board(
                GameCard.objects.filter(game_id=self.game.id),
                self.human_participant.id,
            )["laneRows"]
            if lane["name"] == "Intelligence"
        )
        self.assertEqual(
            intelligence_lane["trustedCards"][0].state.laneOrdinal,
            1,
        )
        self.assertEqual(intelligence_lane["cards"][0].state.laneOrdinal, 2)

    def test_play_card_uses_one_for_empty_lane_not_hand_or_source_ordinal(self):
        hand_card = self._initialize_with_hand_card(
            self.human_participant,
            self.human_cards[1],
        )

        played_card = self.human_participant.playCard(
            hand_card.id,
            lane=3,
            sourceLane=0,
            sourceOrdinal=99,
        )

        self.assertEqual(played_card.state.laneOrdinal, 1)

    def test_context_board_orders_lane_cards_by_ordinal_for_stacking(self):
        first_card = self._initialize_with_hand_card(
            self.human_participant,
            self.human_cards[1],
        )
        self.human_participant.playCard(first_card.id, lane=1)

        second_card = GameCard.objects.get(
            game_id=self.game.id,
            user_id=self.human_participant.id,
            card_id=self.human_cards[2].id,
        )
        second_card.state.draw()
        second_card.state.updateOrdinal(100)
        second_card.state.save()
        self.human_participant.playCard(second_card.id, lane=1)

        board = battle_services.context_board(
            GameCard.objects.filter(game_id=self.game.id).order_by("-state__laneOrdinal"),
            self.human_participant.id,
        )
        intelligence_lane = board["laneRows"][0]

        self.assertEqual(
            [card.state.laneOrdinal for card in intelligence_lane["trustedCards"]],
            [1],
        )
        self.assertEqual(
            [card.state.laneOrdinal for card in intelligence_lane["cards"]],
            [2, 3],
        )

    def test_cookie_play_uses_destination_lane_ordinal(self):
        hand_card = self._initialize_with_hand_card(
            self.human_participant,
            self.human_cards[1],
        )

        battle_services.consume_staged_plays(
            self.game,
            {
                str(hand_card.id): {
                    "laneValue": 4,
                    "sourceLane": 0,
                    "sourceOrdinal": 99,
                    "flipFaceUp": False,
                }
            },
            self.human_participant,
        )

        hand_card.refresh_from_db()
        self.assertEqual(hand_card.state.lane, 4)
        self.assertEqual(hand_card.state.laneOrdinal, 1)

    def test_bot_play_uses_destination_lane_max(self):
        hand_card = self._initialize_with_hand_card(
            self.bot_participant,
            self.bot_cards[1],
        )
        existing_card = GameCard.objects.get(
            game_id=self.game.id,
            user_id=self.bot_participant.id,
            card_id=self.bot_cards[2].id,
        )
        existing_card.state.draw()
        existing_card.state.play(2)
        existing_card.state.reveal()
        existing_card.state.updateOrdinal(3)
        existing_card.state.save()

        bot_actions, _ = battle_services.run_bot_turn(self.game, self.human.id)

        self.assertEqual(len(bot_actions), 1)
        self.assertEqual(bot_actions[0]["sourceOrdinal"], 99)
        hand_card.refresh_from_db()
        self.assertEqual(hand_card.state.lane, 2)
        self.assertEqual(hand_card.state.laneOrdinal, 4)

    def test_special_play_uses_destination_lane_ordinal(self):
        hand_card = self._initialize_with_hand_card(
            self.human_participant,
            self.human_cards[1],
        )

        timeline = []
        battle_services.run_int_special(self.human_participant, 1, timeline)

        hand_card.refresh_from_db()
        self.assertEqual(hand_card.state.lane, 2)
        self.assertEqual(hand_card.state.laneOrdinal, 1)
        effect_cards = [
            card
            for step in timeline
            if step["kind"] == "card-effect"
            for card in step["affectedCards"]
        ]
        self.assertEqual(effect_cards[0]["destinationOrdinal"], 1)

    def test_end_turn_defers_bot_turn_to_enemy_phase_get(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        end_turn_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)

        def bot_state():
            return {
                "lane": GameCard.objects.filter(
                    game_id=self.game.id, user_id=self.bot_participant.id, state__lane__gt=0
                ).count(),
                "hand": GameCard.objects.filter(
                    game_id=self.game.id, user_id=self.bot_participant.id, state__lane=0
                ).count(),
                "deck": GameCard.objects.filter(
                    game_id=self.game.id, user_id=self.bot_participant.id, state__inDeck=True
                ).count(),
            }

        # the end_turn POST mutates no bot state and sets no bot cookies
        before = bot_state()
        response = self.client.post(end_turn_url, {"action": "end_turn"})

        self.game.refresh_from_db()
        self.assertEqual(bot_state(), before)
        self.assertEqual(self.game.roundNumber, 1)
        self.assertFalse([name for name in response.cookies if name.isdigit()])

        self.client.get(board_url)
        self.game.refresh_from_db()
        after = bot_state()
        self.assertGreater(after["lane"], before["lane"])
        self.assertEqual(self.game.roundNumber, 2)

        self.client.get(board_url)
        self.client.get(board_url)
        self.game.refresh_from_db()
        self.assertEqual(bot_state(), after)
        self.assertEqual(self.game.roundNumber, 2)

    def test_end_turn_sets_no_bot_action_cookies(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        end_turn_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        response = self.client.post(end_turn_url, {"action": "end_turn"})

        self.assertFalse([name for name in response.cookies if name.isdigit()])
        self.assertEqual(response.cookies["turn_phase"].value, "enemy")

    def test_enemy_phase_get_runs_bots_and_marks_moves_loading(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        end_turn_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        self.client.post(end_turn_url, {"action": "end_turn"})
        
        response = self.client.get(board_url)
        self.assertContains(response, 'data-phase="enemy"')
        self.assertContains(response, 'cardContainer loading')
        
        loading_tag = re.search(
            r'<li class="cardContainer loading"[^>]*>', response.content.decode()
        )
        self.assertIsNotNone(loading_tag)
        self.assertIn('data-source-lane="-', loading_tag.group(0))
        self.assertIn('data-source-ordinal="0"', loading_tag.group(0))

        self.client.cookies = SimpleCookie()
        response = self.client.get(board_url)
        self.assertNotContains(response, "cardContainer loading")

    def test_enemy_phase_static_play_carries_deck_source_and_card_face(self):
        """A bot's drawn-and-played static card flies deck->lane with its face.

        The enemy-phase GET merges the bot's draw and play of the same card
        into one move: the played card is marked loading in its destination
        enemy lane with the deck position as its source, carrying the full
        static card face (rank, suit, card type) that the landed card shows.
        The flight clone built from that markup must render under the board's
        .playingCards CSS scope so the flying card looks exactly like a card a
        player plays face-up to a lane.
        """
        for card in self.human_cards + self.bot_cards:
            card.artSource = "static"
            card.save(update_fields=["artSource"])

        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        end_turn_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        self.client.post(end_turn_url, {"action": "end_turn"})
        response = self.client.get(board_url)

        loading_card = re.search(
            r'<li class="cardContainer loading".*?</li>',
            response.content.decode(),
            re.DOTALL,
        )
        self.assertIsNotNone(loading_card)
        loading_markup = loading_card.group(0)
        self.assertIn('data-source-lane="-', loading_markup)
        self.assertIn('data-source-ordinal="0"', loading_markup)
        self.assertIn("staticCard", loading_markup)
        self.assertIn('<span class="rank">', loading_markup)
        self.assertIn('<span class="suit">', loading_markup)
        self.assertIn('class="smallCardInfo"', loading_markup)
        self.assertNotIn("fit-picture", loading_markup)

    def test_enemy_phase_dims_player_hand_and_board_from_phase_start(self):
        """Ending a turn darkens the player's hand while the enemy phase runs.

        The enemy phase starts on the first board GET after the end-turn POST:
        that render carries data-phase="enemy" while the bot's moves animate,
        so the dimming is driven by the enemy-phase marker itself, never by a
        bot-finished condition. The deckHand row is nested inside the board
        table, not a direct child of .playerScreen, so any dimming must reach
        it as a descendant.
        """
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        end_turn_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)
        self.client.post(end_turn_url, {"action": "end_turn"})

        response = self.client.get(board_url)
        self.assertContains(response, 'data-phase="enemy"')
        content = response.content.decode()
        direct_child = re.search(
            r'<div class="playerScreen[^"]*"[^>]*>\s*<div class="deckHand', content
        )
        self.assertIsNone(
            direct_child,
            "the rendered deckHand is not a direct .playerScreen child; any dimming "
            "must reach it as a descendant",
        )
        nested_deck_hand = re.search(
            r'<ul class="basic-mat table">.*?<div class="deckHand[^"]*"', content,
            re.DOTALL,
        )
        self.assertIsNotNone(nested_deck_hand)
        self.assertContains(response, '<li class="playerBoard ')

    def test_enemy_phase_end_turn_button_reads_skip_and_reloads_board_once(self):
        """The end-turn control becomes Skip while the enemy turn animates.

        User story: the player ends their turn, the bot's moves start
        animating, and the end-turn control now reads "Skip" with a matching
        title. Activating it reloads the board after the bot turn that
        already ran, without submitting end_turn again — the enemy-phase GET
        owns the one bot run, and the skip's plain board GET rides the
        existing turn-phase cookie flow, so no duplicate bot turn can
        start. During normal play the control keeps its "End turn" label
        and native submit.
        """
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        end_turn_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        player_content = self.client.get(board_url).content.decode()
        self.assertIn('title="End turn"', player_content)
        self.assertIn('<span class="suit">End turn</span>', player_content)
        self.assertRegex(player_content, r'<button[^>]*class="end-turn"[^>]*autofocus')

        self.client.post(end_turn_url, {"action": "end_turn"})
        response = self.client.get(board_url)
        enemy_content = response.content.decode()
        self.assertIn('data-phase="enemy"', enemy_content)
        self.assertIn('title="Skip"', enemy_content)
        self.assertIn('<span class="suit">Skip</span>', enemy_content)
        self.assertNotIn('title="End turn"', enemy_content)
        self.assertEqual(response.cookies["turn_phase"].value, "player")

        def bot_lane_count():
            return GameCard.objects.filter(
                game_id=self.game.id,
                user_id=self.bot_participant.id,
                state__lane__gt=0,
            ).count()

        bot_lane_after_enemy = bot_lane_count()
        self.assertGreater(bot_lane_after_enemy, 0)

        skip_content = self.client.get(board_url).content.decode()
        self.assertIn('data-phase="player"', skip_content)
        self.assertIn('title="End turn"', skip_content)
        self.assertEqual(bot_lane_count(), bot_lane_after_enemy)
        self.game.refresh_from_db()
        self.assertEqual(self.game.roundNumber, 2)

    def test_enemy_phase_end_turn_click_skips_animation_without_resubmit(self):
        """Clicking Skip during the enemy animation cancels it and reloads once.

        User story: the bot's moves are animating and the player clicks the
        end-turn control that now reads Skip. The click must be intercepted
        so no second end_turn POST submits, cancel the scheduled animation
        work, and reload exactly once to the board/next URL through the
        guarded reload the keyboard skip already uses. The playerMoves and
        plain player phases keep the control's native submit untouched.
        """
        loading_js = _read_static_asset('loadingAnimations.js')

        harness = FAKE_ELEMENT_NAVIGATION_CORE + r"""
const makePage = (phase, nextUrl) => {
    const body = new FakeElement('body');
    const playerScreen = new FakeElement('div', 'playerScreen playingCards rotateHand');
    body.appendChild(playerScreen);
    const enemyBoards = new FakeElement('ul', 'enemyBoards basic-mat table');
    playerScreen.appendChild(enemyBoards);
    const enemyBoard = new FakeElement('li', 'enemyBoard');
    enemyBoards.appendChild(enemyBoard);
    enemyBoard.appendChild(new FakeElement('h2'));
    const basicMat = new FakeElement('ul', 'basic-mat table');
    playerScreen.appendChild(basicMat);
    basicMat.appendChild(new FakeElement('li', 'playerBoard'));
    const deckHand = new FakeElement('div', 'deckHand handContainer');
    basicMat.appendChild(deckHand);
    const handScroll = new FakeElement('div', 'hand-scroll');
    deckHand.appendChild(handScroll);
    handScroll.appendChild(new FakeElement('ul', 'hand hand-fan'));
    const endTurnForm = new FakeElement('form', 'cardActionForm');
    handScroll.appendChild(endTurnForm);
    const endTurnButton = new FakeElement('button', 'end-turn');
    endTurnForm.appendChild(endTurnButton);
    if (phase !== null) {
        const turnPhase = new FakeElement('div');
        turnPhase.setAttribute('id', 'turnPhase');
        turnPhase.dataset.phase = phase;
        playerScreen.appendChild(turnPhase);
    }
    const boardNext = new FakeElement('div');
    boardNext.setAttribute('id', 'boardNext');
    boardNext.dataset.nextUrl = nextUrl;
    playerScreen.appendChild(boardNext);
    return { body, endTurnButton };
};

const makeWindowRecord = () => {
    const timeouts = [];
    let timeoutCounter = 0;
    const hrefAssignments = [];
    let hrefValue = '';
    const windowRecord = {
        location: { pathname: '/game/7/board/8/' },
        setTimeout(fn, ms) {
            timeoutCounter += 1;
            timeouts.push({ id: timeoutCounter, fn, ms, cleared: false });
            return timeoutCounter;
        },
        clearTimeout(id) {
            const task = timeouts.find((entry) => entry.id === id);
            if (task) task.cleared = true;
        },
        scrollTo() {},
        addEventListener() {},
    };
    Object.defineProperty(windowRecord.location, 'href', {
        get() { return hrefValue; },
        set(value) { hrefAssignments.push(value); hrefValue = value; },
    });
    return { windowRecord, timeouts, hrefAssignments };
};

const makeDocument = (root) => ({
    querySelector(selector) { return root.querySelector(selector); },
    querySelectorAll(selector) { return root.querySelectorAll(selector); },
    getElementsByClassName(name) { return root.querySelectorAll('.' + name); },
    getElementById(id) { return root.querySelector('#' + id); },
    createElement(tag) { return new FakeElement(tag); },
    addEventListener() {},
    removeEventListener() {},
    readyState: 'complete',
    body: root,
});

global.performance = { now: () => 0 };
global.sessionStorage = { getItem: () => null, removeItem: () => {} };
global.requestAnimationFrame = () => 0;

const bootWindowRecord = makeWindowRecord();
global.window = bootWindowRecord.windowRecord;
global.document = makeDocument(makePage(null, '/game/7/board/8/').body);

const LoadingAnimations = eval(__LOADING_JS__ + '\nloadingAnimationsSystem');

const runPhasePage = (phase, nextUrl) => {
    const page = makePage(phase, nextUrl);
    const windowRecord = makeWindowRecord();
    global.document = makeDocument(page.body);
    global.window = windowRecord.windowRecord;
    const system = new LoadingAnimations();
    return { page, system, windowRecord };
};

const assert = (label, condition) => {
    if (!condition) throw new Error('FAILED: ' + label);
    console.log('ok: ' + label);
};

const clickEndTurn = (button) => {
    let prevented = false;
    for (const handler of button.eventHandlers.click ?? []) {
        handler({ preventDefault() { prevented = true; } });
    }
    return prevented;
};

const enemy = runPhasePage('enemy', '/game/7/result/8/');
assert('the enemy phase dims the board from the start',
    enemy.page.body.querySelector('.playerScreen').classList.contains('enemyTurnFocus'));
assert('the enemy-phase end-turn button carries a click handler',
    (enemy.page.endTurnButton.eventHandlers.click ?? []).length === 1);
assert('the enemy animation schedules reload work before any skip',
    enemy.windowRecord.timeouts.some((entry) => !entry.cleared));
const skipPrevented = clickEndTurn(enemy.page.endTurnButton);
assert('the enemy-phase click is intercepted so no end_turn POST submits', skipPrevented);
assert('the skip cancels every scheduled animation task',
    enemy.windowRecord.timeouts.length > 0 &&
    enemy.windowRecord.timeouts.every((entry) => entry.cleared));
assert('the skip reloads exactly once to the next URL',
    enemy.windowRecord.hrefAssignments.length === 1 &&
    enemy.windowRecord.hrefAssignments[0] === '/game/7/result/8/');
clickEndTurn(enemy.page.endTurnButton);
assert('a second skip click neither reloads again nor resubmits',
    enemy.windowRecord.hrefAssignments.length === 1);

const playerMoves = runPhasePage('playerMoves', '/game/7/board/8/');
assert('the playerMoves phase leaves the end-turn control a native submit',
    (playerMoves.page.endTurnButton.eventHandlers.click ?? []).length === 0);
assert('the playerMoves reload stays scheduled without any skip wiring',
    playerMoves.windowRecord.timeouts.some((entry) => !entry.cleared) &&
    playerMoves.windowRecord.hrefAssignments.length === 0);

const player = runPhasePage(null, '/game/7/board/8/');
assert('the normal player phase keeps the native end-turn submit',
    (player.page.endTurnButton.eventHandlers.click ?? []).length === 0);
assert('the normal player board does not navigate on its own',
    player.windowRecord.hrefAssignments.length === 0);

console.log('enemy turn end-turn skip ok');
""".replace('__LOADING_JS__', repr(loading_js))

        self.assertIn(
            'enemy turn end-turn skip ok',
            _run_node_harness(harness, 'enemy turn end-turn skip rehearsal'),
        )

    def test_draw_renders_drawn_card_loading_from_deck(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        draw_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)

        response = self.client.post(draw_url, {"action": "draw"})
        self.assertContains(response, 'cardContainer loading')
        self.assertContains(response, '<div class="card smallCard">')
        self.assertContains(response, "/static/MMM/1flubeltje.jpg")
        self.assertContains(response, 'data-source-lane="-')

        loading_tag = re.search(
            r'<li class="cardContainer loading"[^>]*>', response.content.decode()
        )
        self.assertIsNotNone(loading_tag)
        self.assertIn('data-source-lane="-', loading_tag.group(0))
        self.assertIn('data-source-ordinal="0"', loading_tag.group(0))

        # the draw itself still happened: one card sits in the player's hand
        self.assertEqual(
            GameCard.objects.filter(
                game_id=self.game.id,
                user_id=self.human_participant.id,
                state__lane=0,
            ).count(),
            1,
        )

    def test_depleted_deck_draw_renders_drawn_card_loading_before_specials(self):
        """The last card's deck->hand flight still plays before the specials.

        Drawing the deck's last card runs the special sequence, which
        shuffles the drawn card back into the deck before the response
        renders. The render must still show that card in the hand, marked
        loading with the deck position as its source, so the player sees
        the draw flight before the special timeline takes over — and the
        deck itself shows its emptied state, because only the timeline's
        shuffle-back wave carries the card back in.
        """
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        draw_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        self._replace_deck_with_count(self.human_participant, 1)
        deck_card = GameCard.objects.get(
            game_id=self.game.id,
            user_id=self.human_participant.id,
            state__inDeck=True,
        )

        response = self.client.post(draw_url, {"action": "draw"})
        content = response.content.decode()

        self.assertContains(response, 'data-phase="playerMoves"')
        self.assertContains(response, 'id="timelineSteps"')
        self.assertContains(response, '"shuffle-back"')
        self.assertIn(f'"cardId": {deck_card.id},', content)
        self.assertContains(response, '<div class="card back emptyDeck">')
        self.assertNotContains(response, 'class="card back draw"')

        loading_tag = re.search(r'<li class="cardContainer loading"[^>]*>', content)
        self.assertIsNotNone(loading_tag)
        self.assertIn(f'data-card-id="{deck_card.id}"', loading_tag.group(0))
        self.assertIn('data-source-lane="-', loading_tag.group(0))
        self.assertIn('data-source-ordinal="0"', loading_tag.group(0))
        self.assertNotContains(response, '<div class="card back emptyHand">')

        deck_card.state.refresh_from_db()
        self.assertTrue(deck_card.state.inDeck)

    def test_special_sequence_render_keeps_board_cards_on_lanes_until_shuffle_back(self):
        """A user story: my deck runs out mid-draw and my special fires. The
        board I get back still shows my untrusted lane cards face up on
        their lanes, with only the drawn card flying out of the deck; the
        timeline's shuffle-back step carries every shuffled card's lane,
        ordinal and deck destination, so the cards vanish into the deck
        only when that step plays."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        draw_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        lane_game_cards, deck_game_card = self._stage_last_card_draw(
            self.human_participant, [0, 0], 0
        )

        response = self.client.post(draw_url, {"action": "draw"})
        content = response.content.decode()

        self.assertContains(response, 'data-phase="playerMoves"')
        self.assertContains(response, 'id="timelineSteps"')
        for ordinal, lane_game_card in enumerate(lane_game_cards, start=1):
            card_tags = self._visible_card_tags(lane_game_card.id, content)
            self.assertEqual(len(card_tags), 1)
            self.assertIn('data-source-lane="1"', card_tags[0])
            self.assertIn(f'data-source-ordinal="{ordinal}"', card_tags[0])
        loading_tag = re.search(r'<li class="cardContainer loading"[^>]*>', content)
        self.assertIsNotNone(loading_tag)
        self.assertIn(f'data-card-id="{deck_game_card.id}"', loading_tag.group(0))
        self.assertIn("Deck: 0 | Hand: 1", content)

        timeline = self._board_timeline(content)
        int_effect = timeline[1]["affectedCards"]
        self.assertEqual(len(int_effect), 1)
        self.assertEqual(int_effect[0]["cardId"], deck_game_card.id)
        self.assertEqual(int_effect[0]["sourceLane"], 0)
        self.assertEqual(int_effect[0]["sourceOrdinal"], 1)
        self.assertEqual(int_effect[0]["destinationLane"], 1)
        self.assertEqual(int_effect[0]["destinationOrdinal"], 3)
        self.assertFalse(int_effect[0]["flipFaceUp"])
        shuffle_cards = {
            card["cardId"]: (
                card["sourceLane"], card["sourceOrdinal"], card["destinationLane"]
            )
            for card in timeline[-1]["affectedCards"]
        }
        self.assertEqual(
            shuffle_cards,
            {
                lane_game_cards[0].id: (1, 1, -1),
                lane_game_cards[1].id: (1, 2, -1),
                deck_game_card.id: (1, 3, -1),
            },
        )

        for game_card in lane_game_cards + [deck_game_card]:
            game_card.state.refresh_from_db()
            self.assertTrue(game_card.state.inDeck)

    def test_depleted_deck_draw_flies_last_card_to_hand_and_deck_then_redraws_shuffled_order(self):
        """A user story: my deck is down to its last card. I draw it and the
        board I animate shows my deck genuinely emptied — its empty slot, no
        draw button — while that exact card flies out of it into my hand,
        then straight back into the deck with the shuffle wave; the board
        that settles afterwards deals from the refilled deck, and when I
        draw again I get whichever card the shuffle put on top, not a
        fixed card-ID order."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        draw_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        lane_game_cards, deck_game_card = self._stage_last_card_draw(
            self.human_participant, [1, 1, 2], 1
        )

        def drawn_card_last(cards):
            cards.sort(key=lambda card: (card.id == deck_game_card.id, -card.id))

        with mock.patch("MMM.models.random.shuffle", side_effect=drawn_card_last):
            response = self.client.post(draw_url, {"action": "draw"})
        content = response.content.decode()

        self.assertContains(response, 'data-phase="playerMoves"')

        loading_tag = re.search(r'<li class="cardContainer loading"[^>]*>', content)
        self.assertIsNotNone(loading_tag)
        self.assertIn(f'data-card-id="{deck_game_card.id}"', loading_tag.group(0))
        self.assertIn('data-source-lane="-1"', loading_tag.group(0))
        self.assertIn('data-source-ordinal="0"', loading_tag.group(0))
        self.assertEqual(self._visible_card_tags(deck_game_card.id, content), [])
        self.assertIn("Deck: 0 | Hand: 1", content)
        own_deck = re.search(
            r'<div class="deck-stack own-deck-stack".*?<ul class="deck[^"]* active-deck">(.*?)</ul>',
            content,
            re.DOTALL,
        )
        self.assertIsNotNone(own_deck)
        self.assertIn('<div class="card back emptyDeck">', own_deck.group(1))
        self.assertNotIn("<button", own_deck.group(1))

        timeline = self._board_timeline(content)
        shuffle_cards = {
            card["cardId"]: (
                card["sourceLane"], card["sourceOrdinal"], card["destinationLane"]
            )
            for card in timeline[-1]["affectedCards"]
        }
        self.assertEqual(
            shuffle_cards,
            {
                lane_game_cards[0].id: (2, 1, -1),
                lane_game_cards[1].id: (2, 2, -1),
                lane_game_cards[2].id: (3, 3, -1),
                deck_game_card.id: (0, 1, -1),
            },
        )

        response = self.client.get(board_url)
        self.assertContains(response, 'data-phase="enemy"')
        enemy_content = response.content.decode()
        self.assertIn("Deck: 4 | Hand: 0", enemy_content)
        settled_deck = re.search(
            r'<div class="deck-stack own-deck-stack".*?<ul class="deck[^"]* active-deck">(.*?)</ul>',
            enemy_content,
            re.DOTALL,
        )
        self.assertIsNotNone(settled_deck)
        self.assertNotIn('class="card back emptyDeck"', settled_deck.group(1))
        self.assertIn("<button", settled_deck.group(1))

        response = self.client.post(draw_url, {"action": "draw"})
        content = response.content.decode()

        redrawn_card = GameCard.objects.get(
            game_id=self.game.id, user_id=self.human_participant.id, state__lane=0
        )
        self.assertEqual(redrawn_card.id, lane_game_cards[2].id)
        self.assertEqual(
            GameCard.objects.filter(
                game_id=self.game.id, user_id=self.human_participant.id, state__inDeck=True
            ).count(),
            3,
        )
        loading_tag = re.search(r'<li class="cardContainer loading"[^>]*>', content)
        self.assertIsNotNone(loading_tag)
        self.assertIn(f'data-card-id="{lane_game_cards[2].id}"', loading_tag.group(0))
        self.assertNotContains(response, 'id="timelineSteps"')

    def test_int_special_plays_hand_cards_face_up_into_their_lanes_until_shuffle_back(self):
        """A user story: my deck runs out mid-draw while I still hold cards
        and my intelligence lane dominates. The master plan plays my hand
        cards onto their own type lanes face up: the board keeps them in
        my hand at their slots until the timeline's card-effect step flies
        each one out of its hand slot with no flip, and the shuffle-back
        step returns them to the deck."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        draw_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        GameCard.objects.filter(
            game_id=self.game.id, user_id=self.human_participant.id
        ).delete()

        def stage_card(lane, ordinal, card_type, face_down, in_deck=False):
            card = Card.objects.create(
                title=f"int-special-lane{lane}-ord{ordinal}",
                artSource="",
                cardType=card_type,
            )
            game_card = GameCard.create(card.id, self.game.id, self.human_participant.id)
            game_card.save()
            game_card.state.inDeck = in_deck
            game_card.state.lane = lane
            game_card.state.laneOrdinal = ordinal
            game_card.state.faceDown = face_down
            game_card.state.trusted = False
            game_card.state.save()
            return game_card

        lane_game_cards = [
            stage_card(1, 1, 0, face_down=False),
            stage_card(1, 2, 0, face_down=False),
        ]
        hand_game_cards = [
            stage_card(0, 1, 0, face_down=True),
            stage_card(0, 2, 1, face_down=True),
        ]
        deck_game_card = stage_card(-1, 0, 3, face_down=True, in_deck=True)

        def drawn_card_last(cards):
            cards.sort(key=lambda card: card.id == deck_game_card.id)

        with mock.patch("MMM.battle_services.random.shuffle", side_effect=drawn_card_last):
            response = self.client.post(draw_url, {"action": "draw"})
        content = response.content.decode()

        self.assertContains(response, 'data-phase="playerMoves"')
        timeline = self._board_timeline(content)
        self.assertEqual(
            [step["kind"] for step in timeline],
            ["special-trigger", "card-effect", "shuffle-back"],
        )
        int_effect = {card["cardId"]: card for card in timeline[1]["affectedCards"]}
        self.assertEqual(
            set(int_effect), {hand_game_cards[0].id, hand_game_cards[1].id}
        )
        self.assertEqual(
            int_effect[hand_game_cards[0].id],
            {
                "cardId": hand_game_cards[0].id,
                "sourceLane": 0,
                "sourceOrdinal": 1,
                "destinationLane": 1,
                "destinationOrdinal": 3,
                "flipFaceUp": False,
                "trust": False,
            },
        )
        self.assertEqual(
            int_effect[hand_game_cards[1].id],
            {
                "cardId": hand_game_cards[1].id,
                "sourceLane": 0,
                "sourceOrdinal": 2,
                "destinationLane": 2,
                "destinationOrdinal": 1,
                "flipFaceUp": False,
                "trust": False,
            },
        )

        for hand_ordinal, game_card in enumerate(hand_game_cards, start=1):
            card_tags = self._visible_card_tags(game_card.id, content)
            self.assertEqual(len(card_tags), 1)
            self.assertIn('data-source-lane="0"', card_tags[0])
            self.assertIn(f'data-source-ordinal="{hand_ordinal}"', card_tags[0])

        loading_tag = re.search(r'<li class="cardContainer loading"[^>]*>', content)
        self.assertIsNotNone(loading_tag)
        self.assertIn(f'data-card-id="{deck_game_card.id}"', loading_tag.group(0))
        self.assertIn('data-source-lane="-1"', loading_tag.group(0))

        shuffle_cards = {
            card["cardId"]: (
                card["sourceLane"], card["sourceOrdinal"], card["destinationLane"]
            )
            for card in timeline[-1]["affectedCards"]
        }
        self.assertEqual(
            shuffle_cards,
            {
                lane_game_cards[0].id: (1, 1, -1),
                lane_game_cards[1].id: (1, 2, -1),
                hand_game_cards[0].id: (1, 3, -1),
                hand_game_cards[1].id: (2, 1, -1),
                deck_game_card.id: (0, 3, -1),
            },
        )
        for game_card in lane_game_cards + hand_game_cards + [deck_game_card]:
            game_card.state.refresh_from_db()
            self.assertTrue(game_card.state.inDeck)

    def test_res_special_trusts_lane_cards_from_their_slots_into_the_trusted_row(self):
        """A user story: my deck runs out mid-draw and my resolve lane
        dominates. The board I get back still shows my newly trusted cards
        face up on their lane slots, upright among my regular cards; the
        timeline's trust card-effect carries each card's lane slot as its
        flight source, so the trust transition animates the cards into
        their lanes' trusted rows like a play flight, and the next board
        shows them settled there as trusted."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        draw_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        lane_game_cards, deck_game_card = self._stage_last_card_draw(
            self.human_participant, [3, 3], 3
        )

        response = self.client.post(draw_url, {"action": "draw"})
        content = response.content.decode()

        self.assertContains(response, 'data-phase="playerMoves"')
        self.assertIn("holds and trusts", content)
        timeline = self._board_timeline(content)
        self.assertEqual(
            [step["kind"] for step in timeline],
            ["special-trigger", "card-effect", "shuffle-back"],
        )
        trust_effects = {
            card["cardId"]: card for card in timeline[1]["affectedCards"]
        }
        self.assertEqual(set(trust_effects), {card.id for card in lane_game_cards})
        for ordinal, game_card in enumerate(lane_game_cards, start=1):
            self.assertEqual(
                trust_effects[game_card.id],
                {
                    "cardId": game_card.id,
                    "sourceLane": 4,
                    "sourceOrdinal": ordinal,
                    "destinationLane": 4,
                    "destinationOrdinal": ordinal,
                    "flipFaceUp": False,
                    "trust": True,
                },
            )

        for ordinal, game_card in enumerate(lane_game_cards, start=1):
            card_tags = self._visible_card_tags(game_card.id, content)
            self.assertEqual(len(card_tags), 1)
            self.assertIn('data-source-lane="4"', card_tags[0])
            self.assertIn(f'data-source-ordinal="{ordinal}"', card_tags[0])
            self.assertNotIn("trustedCard", card_tags[0])

        for game_card in lane_game_cards:
            game_card.state.refresh_from_db()
            self.assertTrue(game_card.state.trusted)

        settled_content = self.client.get(board_url).content.decode()
        trusted_rows = "".join(
            re.findall(
                r'<ul class="cardRow" title="trustedCards">(.*?)</ul>',
                settled_content,
                re.DOTALL,
            )
        )
        for game_card in lane_game_cards:
            self.assertIn(f'data-card-id="{game_card.id}"', trusted_rows)

    def test_shuffle_board_returns_combined_cards_in_shuffled_deck_order(self):
        """shuffleBoard sweeps untrusted face-up board cards and hand cards
        back into the deck together in one randomized order: each card takes
        a distinct deck position, the next draw follows that order, and
        trusted or face-down board cards keep their lanes."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        lane_game_cards, deck_game_card = self._stage_last_card_draw(
            self.human_participant, [1, 1, 2], 1
        )
        excluded_game_cards = []
        for lane, face_down, trusted in ((1, False, True), (2, True, False)):
            excluded_card = Card.objects.create(
                title=f"Human-untouched-{lane}-{trusted}", artSource="", cardType=lane - 1
            )
            excluded_game_card = GameCard.create(
                excluded_card.id, self.game.id, self.human_participant.id
            )
            excluded_game_card.save()
            excluded_game_card.state.inDeck = False
            excluded_game_card.state.lane = lane
            excluded_game_card.state.laneOrdinal = 4
            excluded_game_card.state.faceDown = face_down
            excluded_game_card.state.trusted = trusted
            excluded_game_card.state.save()
            excluded_game_cards.append(excluded_game_card)
        deck_game_card.state.draw()
        deck_game_card.state.updateOrdinal(1)
        deck_game_card.state.save()

        shuffled_cards_seen = []

        def newest_card_first(cards):
            shuffled_cards_seen.extend(cards)
            cards.sort(key=lambda card: -card.id)

        with mock.patch("MMM.models.random.shuffle", side_effect=newest_card_first) as shuffle_mock:
            self.human_participant.shuffleBoard()

        self.assertEqual(shuffle_mock.call_count, 1)
        self.assertEqual(
            {card.id for card in shuffled_cards_seen},
            {card.id for card in lane_game_cards + [deck_game_card]},
        )
        deck_lanes = {}
        for game_card in lane_game_cards + [deck_game_card]:
            game_card.state.refresh_from_db()
            self.assertTrue(game_card.state.inDeck)
            self.assertEqual(game_card.state.laneOrdinal, 0)
            deck_lanes[game_card.id] = game_card.state.lane
        self.assertEqual(
            deck_lanes,
            {
                lane_game_cards[0].id: -4,
                lane_game_cards[1].id: -3,
                lane_game_cards[2].id: -2,
                deck_game_card.id: -1,
            },
        )
        self.assertEqual(self.human_participant.getNextDeckCard().id, deck_game_card.id)
        for excluded_game_card in excluded_game_cards:
            excluded_game_card.state.refresh_from_db()
            self.assertFalse(excluded_game_card.state.inDeck)
            self.assertNotIn(excluded_game_card.state.lane, deck_lanes.values())

    def test_static_hand_card_uses_the_same_css_face_as_field_cards(self):
        for card in self.human_cards + self.bot_cards:
            card.artSource = "static"
            card.save(update_fields=["artSource"])

        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        draw_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        response = self.client.post(draw_url, {"action": "draw"})

        self.assertContains(response, 'class="card smallCard staticCard')
        self.assertContains(response, "staticCard")
        self.assertContains(response, '<span class="suit">')
        self.assertContains(response, 'class="cardType"')
        self.assertNotContains(response, 'class="cardTitle"')
        self.assertNotContains(response, "/static/1flubeltje.jpg")

    def test_draw_sets_no_play_cookie(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        draw_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        response = self.client.post(draw_url, {"action": "draw"})

        drawn_card = GameCard.objects.get(
            game_id=self.game.id, user_id=self.human_participant.id, state__lane=0
        )

        self.assertNotIn(str(drawn_card.id), response.cookies)
        self.assertFalse([name for name in response.cookies if name.isdigit()])

    def test_action_posts_render_no_board_veil(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        action_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)

        response = self.client.post(action_url, {"action": "draw"})
        self.assertNotContains(response, "boardVeil")

        response = self.client.post(action_url, {"action": "end_turn"})
        self.assertNotContains(response, "boardVeil")

    def test_enemy_deck_and_hand_render_as_card_elements(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        response = self.client.get(board_url)

        # enemy deck and hand render as real face-down card elements so enemy
        # animations have a source element to fly from
        self.assertContains(response, "enemyDeckHand")
        bot_deck_count = GameCard.objects.filter(
            game_id=self.game.id, user_id=self.bot_participant.id, state__inDeck=True
        ).count()
        bot_hand_count = GameCard.objects.filter(
            game_id=self.game.id, user_id=self.bot_participant.id, state__lane=0
        ).count()
        self.assertGreater(bot_deck_count, 0)
        content = response.content.decode()
        enemy_deck_hand = re.search(
            r'<div class="enemyDeckHand">(.*?)<ul class="lanes">',
            content,
            re.DOTALL,
        )
        self.assertIsNotNone(enemy_deck_hand)
        enemy_board = battle_services.context_board(
            GameCard.objects.filter(game_id=self.game.id),
            self.bot_participant.id,
        )
        self.assertEqual(
            enemy_deck_hand.group(1).count("cardContainer faceDown"),
            len(enemy_board["deckStack"]) + bot_hand_count,
        )
        self.assertNotIn("fourColours", content)
        self.assertIn(
            f'title="{self.bot_cards[0].title} of {self.bot.name}"',
            content,
        )

    def test_large_decks_keep_real_counts_and_active_top_card(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)

        for deck_count in (32, 40, 64, 65):
            self._replace_deck_with_count(self.human_participant, deck_count)
            self._replace_deck_with_count(self.bot_participant, deck_count)

            own_board = battle_services.context_board(
                GameCard.objects.filter(game_id=self.game.id),
                self.human_participant.id,
            )
            enemy_board = battle_services.context_board(
                GameCard.objects.filter(game_id=self.game.id),
                self.bot_participant.id,
            )
            expected_indicator_count = max(0, (deck_count - 1) // 32)
            expected_active_count = deck_count - expected_indicator_count * 32

            for board, participant in (
                (own_board, self.human_participant),
                (enemy_board, self.bot_participant),
            ):
                self.assertEqual(board["deckCount"], deck_count)
                self.assertEqual(len(board["deckStack"]), expected_active_count)
                self.assertEqual(
                    len(board["deckIndicators"]), expected_indicator_count
                )
                self.assertEqual(
                    board["deckStack"][-1].id,
                    participant.getNextDeckCard().id,
                )

            response = self.client.get(board_url)
            content = response.content.decode()
            own_section = re.search(
                r'<div class="deck-stack own-deck-stack"[^>]*>(.*?)<div class="hand-scroll"[^>]*>',
                content,
                re.DOTALL,
            )
            enemy_section = re.search(
                r'<div class="enemyDeckHand">(.*?)<ul class="lanes">',
                content,
                re.DOTALL,
            )
            self.assertIsNotNone(own_section)
            self.assertIsNotNone(enemy_section)

            for section in (own_section.group(1), enemy_section.group(1)):
                indicators = re.findall(
                    r'<ul class="deck-indicator"[^>]*>.*?</ul>',
                    section,
                    re.DOTALL,
                )
                self.assertEqual(len(indicators), expected_indicator_count)
                for indicator in indicators:
                    self.assertIn('aria-hidden="true"', indicator)
                    self.assertNotIn("<form", indicator)
                    self.assertNotIn("<button", indicator)
                    self.assertNotIn("data-card-id", indicator)
                    self.assertRegex(
                        indicator,
                        r'--deck-indicator-offset: -\d+(\.\d+)?em;',
                        "deck indicator offsets must follow the board font (em) so the "
                        "fanned indicator piles track the scaled deck on phones",
                    )

            own_active = re.search(
                r'<ul class="deck(?: blocked)? active-deck">(.*?)</ul>',
                own_section.group(1),
                re.DOTALL,
            )
            enemy_active = re.search(
                r'<ul class="deck enemyDeck active-deck">(.*?)</ul>',
                enemy_section.group(1),
                re.DOTALL,
            )
            self.assertIsNotNone(own_active)
            self.assertIsNotNone(enemy_active)
            self.assertEqual(own_active.group(1).count("<li>"), expected_active_count)
            self.assertEqual(
                enemy_active.group(1).count("<li"), expected_active_count
            )
            self.assertEqual(own_active.group(1).count("<button"), 1)
            self.assertNotIn("<form", enemy_active.group(1))
            self.assertNotIn("<button", enemy_active.group(1))

    def test_empty_decks_keep_active_empty_indicators_and_no_draw_button(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)
        self._replace_deck_with_count(self.human_participant, 0)
        self._replace_deck_with_count(self.bot_participant, 0)

        response = self.client.get(board_url)
        content = response.content.decode()
        self.assertContains(response, "emptyDeck")
        self.assertNotContains(response, "deck-indicator")
        self.assertNotContains(response, 'class="card back draw"')

        enemy_section = re.search(
            r'<div class="enemyDeckHand">(.*?)<ul class="lanes">',
            content,
            re.DOTALL,
        )
        self.assertIsNotNone(enemy_section)
        self.assertIn("emptyDeck", enemy_section.group(1))
        for button_tag in re.findall(r'<button[^>]*>', enemy_section.group(1)):
            self.assertIn(
                'disabled', button_tag,
                "the enemy section may only carry inert controls; the empty deck "
                "must not gain an active button",
            )

    def test_board_renders_backdrop_and_deck_indicator_face_art(self):
        """The wood-texture backdrop and the deck-indicator card-back faces are
        real visible art served from static files in deployment; phantom-asset
        sweeps must not strip them from the board again."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)
        self._replace_deck_with_count(self.human_participant, 64)
        self._replace_deck_with_count(self.bot_participant, 64)

        response = self.client.get(board_url)
        content = response.content.decode()

        self.assertIn(
            '<img draggable="false" class="fit-picture fullpage-background" '
            'src="/static/woodtextureorangedark2.jpg"',
            content,
        )

        deck_face = (
            '<img class="deck-indicator-face" draggable="false" '
            'src="/static/extradeck.png"'
        )
        own_section = re.search(
            r'<div class="deck-stack own-deck-stack"[^>]*>(.*?)<div class="hand-scroll"[^>]*>',
            content,
            re.DOTALL,
        )
        enemy_section = re.search(
            r'<div class="enemyDeckHand">(.*?)<ul class="lanes">',
            content,
            re.DOTALL,
        )
        for section_name, section in (
            ("own", own_section),
            ("enemy", enemy_section),
        ):
            self.assertIsNotNone(section)
            self.assertIn(
                deck_face,
                section.group(1),
                f"the {section_name} deck indicator lost its card-back face art",
            )

    def test_board_preloads_backdrop_and_paints_fallback_color_before_image(self):
        """Board actions re-render the whole document, so the wood backdrop is
        advertised in the head and the page paints a matching color until the
        image loads; reloads must not flash white."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)

        content = self.client.get(board_url).content.decode()

        head = content[: content.index("</head>")]
        self.assertIn(
            '<link rel="preload" as="image" href="/static/woodtextureorangedark2.jpg">',
            head,
        )
        self.assertLess(
            head.index("woodtextureorangedark2.jpg"),
            content.index('class="fit-picture fullpage-background"'),
            "the backdrop must be advertised for eager loading before body content",
        )

    def test_deck_animation_and_draw_selectors_use_active_deck_only(self):
        # The active deck lives inside the playerBoard section of the DOM the
        # board actually renders, never inside the deckHand row.
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)
        content = self.client.get(board_url).content.decode()
        player_board_section = re.search(
            r'<li class="playerBoard[^>]*>(.*?)<div class="deckHand', content, re.DOTALL,
        )
        deck_hand_section = re.search(
            r'<div class="deckHand[^"]*"[^>]*>(.*)', content, re.DOTALL,
        )
        self.assertIsNotNone(player_board_section)
        self.assertIsNotNone(deck_hand_section)
        self.assertIn('active-deck', player_board_section.group(1))
        self.assertIn('deck-stack', player_board_section.group(1))
        self.assertNotIn('active-deck', deck_hand_section.group(1))

    def test_end_turn_turn_phase_sequence_across_reloads(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        end_turn_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        response = self.client.post(end_turn_url, {"action": "end_turn"})

        self.assertContains(response, 'data-phase="playerMoves"')
        self.assertEqual(response.cookies["turn_phase"].value, "enemy")
        self.assertEqual(response.cookies["turn_phase"]["path"], board_url)

        response = self.client.get(board_url)
        self.assertContains(response, 'data-phase="enemy"')
        self.assertEqual(response.cookies["turn_phase"].value, "player")
        self.assertEqual(response.cookies["turn_phase"]["max-age"], "")
        self.assertEqual(response.cookies["turn_phase"]["expires"], "")

        response = self.client.get(board_url)
        self.assertContains(response, 'data-phase="player"')
        self.assertEqual(response.cookies["turn_phase"].value, "")
        self.assertEqual(response.cookies["turn_phase"]["max-age"], 0)

        self.client.cookies = SimpleCookie()
        response = self.client.get(board_url)
        self.assertNotContains(response, "data-phase=")

    def test_enemy_phase_renders_even_without_bot_actions(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        end_turn_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)

        for game_card in GameCard.objects.filter(
            game_id=self.game.id, user_id=self.bot_participant.id
        ):
            game_card.state.inDeck = False
            game_card.state.lane = 1
            game_card.state.laneOrdinal = 1
            game_card.state.faceDown = False
            game_card.state.trusted = True
            game_card.state.save()

        response = self.client.post(end_turn_url, {"action": "end_turn"})
        
        self.assertFalse([name for name in response.cookies if name.isdigit()])
        self.assertEqual(response.cookies["turn_phase"].value, "enemy")

        response = self.client.get(board_url)
        self.assertContains(response, 'data-phase="enemy"')
        self.assertNotContains(response, "cardContainer loading")
        self.assertEqual(response.cookies["turn_phase"].value, "player")

    def test_enemy_resolve_special_hands_off_to_player_phase(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        end_turn_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        
        bot_cards = list(
            GameCard.objects.filter(
                game_id=self.game.id, user_id=self.bot_participant.id
            ).order_by("id")
        )
        last_card = bot_cards[-1]
        for ordinal, game_card in enumerate(bot_cards[:-1], start=1):
            game_card.state.inDeck = False
            game_card.state.lane = 4
            game_card.state.laneOrdinal = ordinal
            game_card.state.faceDown = False
            game_card.state.trusted = True
            game_card.state.save()
        last_card.state.inDeck = True
        last_card.state.lane = -1
        last_card.state.laneOrdinal = 0
        last_card.state.faceDown = True
        last_card.state.trusted = False
        last_card.state.save()

        response = self.client.post(end_turn_url, {"action": "end_turn"})
        self.assertEqual(response.cookies["turn_phase"].value, "enemy")

        response = self.client.get(board_url)
        self.assertContains(response, 'data-phase="enemy"')
        self.assertContains(response, 'id="timelineSteps"')
        self.assertEqual(response.cookies["turn_phase"].value, "player")
        self.assertFalse(
            GameCard.objects.filter(
                game_id=self.game.id,
                user_id=self.bot_participant.id,
                cssClass="loading",
            ).exists()
        )

        response = self.client.get(board_url)
        self.assertContains(response, 'data-phase="player"')
        self.assertEqual(response.cookies["turn_phase"].value, "")

    def _stage_last_card_draw(self, participant, lane_card_types, deck_card_type):
        """Replace the participant's game cards with untrusted face-up lane
        cards of the given types plus exactly one deck card, so their next
        draw empties the deck and fires the special sequence."""
        GameCard.objects.filter(
            game_id=self.game.id, user_id=participant.id
        ).delete()
        lane_game_cards = []
        for ordinal, card_type in enumerate(lane_card_types, start=1):
            card = Card.objects.create(
                title=f"{participant.player.name}-lane-{card_type}-{ordinal}",
                artSource="",
                cardType=card_type,
            )
            game_card = GameCard.create(card.id, self.game.id, participant.id)
            game_card.save()
            game_card.state.inDeck = False
            game_card.state.lane = card_type + 1
            game_card.state.laneOrdinal = ordinal
            game_card.state.faceDown = False
            game_card.state.trusted = False
            game_card.state.save()
            lane_game_cards.append(game_card)
        deck_card = Card.objects.create(
            title=f"{participant.player.name}-deck-last-{deck_card_type}",
            artSource="",
            cardType=deck_card_type,
        )
        deck_game_card = GameCard.create(
            deck_card.id, self.game.id, participant.id
        )
        deck_game_card.save()
        deck_game_card.state.inDeck = True
        deck_game_card.state.lane = -1
        deck_game_card.state.laneOrdinal = 0
        deck_game_card.state.faceDown = True
        deck_game_card.state.trusted = False
        deck_game_card.state.save()
        return lane_game_cards, deck_game_card

    def _board_timeline(self, content):
        """The board render's parsed special timeline, or None."""
        timeline_match = re.search(
            r'<script id="timelineSteps" type="application/json">(.*?)</script>',
            content,
            re.DOTALL,
        )
        return (
            json.loads(timeline_match.group(1)) if timeline_match else None
        )

    def _visible_card_tags(self, game_card_id, content):
        """The rendered li tags of a card that are not loading-hidden."""
        return [
            tag
            for tag in re.findall(
                r'<li[^>]*data-card-id="%d"[^>]*>' % game_card_id, content
            )
            if "loading" not in tag
        ]

    def _enemy_phase_timeline(self):
        """End the player's turn and read the enemy-phase board render with
        its parsed special timeline."""
        end_turn_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])
        self.client.post(end_turn_url, {"action": "end_turn"})
        response = self.client.get(board_url)
        return response, self._board_timeline(response.content.decode())

    def test_bot_last_card_draw_renders_drawn_card_loading_before_specials(self):
        """The bot's last-card draw plays its deck->hand flight before the
        specials, exactly like the player's own last-card draw.

        The special sequence shuffles the drawn card back into the deck before
        the enemy-phase render, so the render must still show that card in the
        bot's hand, marked loading with the deck position as its source."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)
        _, deck_game_card = self._stage_last_card_draw(self.bot_participant, [0, 0], 0)

        response, timeline = self._enemy_phase_timeline()
        content = response.content.decode()

        self.assertContains(response, 'data-phase="enemy"')
        self.assertIsNotNone(timeline)
        self.assertIn("enacts master plan", content)

        enemy_hand = re.search(
            r'<ul class="hand enemyHand">(.*?)</ul>', content, re.DOTALL
        )
        self.assertIsNotNone(enemy_hand)
        self.assertEqual(enemy_hand.group(1).count("cardContainer"), 1)
        loading_tag = re.search(
            r'<li class="cardContainer faceDown loading"[^>]*>',
            enemy_hand.group(1),
        )
        self.assertIsNotNone(loading_tag)
        self.assertIn('data-source-lane="-1"', loading_tag.group(0))
        self.assertIn('data-source-ordinal="0"', loading_tag.group(0))
        self.assertIn("Hand: 1", content)

        deck_game_card.state.refresh_from_db()
        self.assertTrue(deck_game_card.state.inDeck)

    def test_bot_int_special_renders_specials_and_shuffle_during_enemy_phase(self):
        """A bot whose intelligence lane dominates fires the master-plan
        special during its own turn, and the enemy-phase render carries the
        full timeline: trigger banner, hand->lane card flights, shuffle-back."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)
        _, deck_game_card = self._stage_last_card_draw(self.bot_participant, [0, 0], 0)

        response, timeline = self._enemy_phase_timeline()
        content = response.content.decode()

        self.assertContains(response, 'data-phase="enemy"')
        self.assertEqual(
            [step["kind"] for step in timeline],
            ["special-trigger", "card-effect", "shuffle-back"],
        )
        self.assertIn("enacts master plan", content)
        int_effect = timeline[1]["affectedCards"]
        self.assertEqual(int_effect[0]["cardId"], deck_game_card.id)
        self.assertEqual(int_effect[0]["sourceLane"], 0)
        self.assertEqual(int_effect[0]["sourceOrdinal"], 1)
        self.assertEqual(int_effect[0]["destinationLane"], 1)
        self.assertEqual(int_effect[0]["destinationOrdinal"], 3)
        self.assertFalse(int_effect[0]["flipFaceUp"])
        self.assertIn(
            deck_game_card.id,
            [card["cardId"] for card in timeline[2]["affectedCards"]],
        )

    def test_bot_special_sequence_render_keeps_bot_board_cards_on_lanes(self):
        """The bot's special plays out over an intact bot board: its
        untrusted lane cards stay face up on their lanes and only the drawn
        card flies out of the bot's deck, so the timeline's shuffle-back
        step alone carries the cards into the deck."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)
        lane_game_cards, deck_game_card = self._stage_last_card_draw(
            self.bot_participant, [0, 0], 0
        )

        response, timeline = self._enemy_phase_timeline()
        content = response.content.decode()

        self.assertContains(response, 'data-phase="enemy"')
        for ordinal, lane_game_card in enumerate(lane_game_cards, start=1):
            card_tags = self._visible_card_tags(lane_game_card.id, content)
            self.assertEqual(len(card_tags), 1)
            self.assertIn('data-source-lane="1"', card_tags[0])
            self.assertIn(f'data-source-ordinal="{ordinal}"', card_tags[0])
        self.assertIn("Deck: 0 | Hand: 1", content)
        enemy_deck = re.search(
            r'<div class="enemyDeckHand">.*?<ul class="deck enemyDeck active-deck">(.*?)</ul>',
            content,
            re.DOTALL,
        )
        self.assertIsNotNone(enemy_deck)
        self.assertIn('<div class="card back emptyDeck">', enemy_deck.group(1))

        shuffle_cards = {
            card["cardId"]: (
                card["sourceLane"], card["sourceOrdinal"], card["destinationLane"]
            )
            for card in timeline[-1]["affectedCards"]
        }
        self.assertEqual(
            shuffle_cards,
            {
                lane_game_cards[0].id: (1, 1, -1),
                lane_game_cards[1].id: (1, 2, -1),
                deck_game_card.id: (1, 3, -1),
            },
        )

    def test_bot_spd_special_renders_flee_timeline_during_enemy_phase(self):
        """A bot whose speed lane dominates and who cannot rush the player
        down flees instead; the enemy-phase render carries the flee banner,
        the participant effect, and the shuffle-back."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)
        _, deck_game_card = self._stage_last_card_draw(self.bot_participant, [1, 1], 1)

        response, timeline = self._enemy_phase_timeline()
        content = response.content.decode()

        self.assertContains(response, 'data-phase="enemy"')
        self.assertIn("flees from", content)
        kinds = [step["kind"] for step in timeline]
        self.assertEqual(kinds[0], "special-trigger")
        self.assertEqual(kinds[1], "participant-effect")
        self.assertEqual(kinds[-1], "shuffle-back")
        self.assertEqual(timeline[1]["fledParticipantId"], self.bot_participant.id)
        self.bot_participant.refresh_from_db()
        self.assertTrue(self.bot_participant.fled)
        deck_game_card.state.refresh_from_db()
        self.assertTrue(deck_game_card.state.inDeck)

    def test_bot_spd_rush_down_renders_opponent_specials_during_enemy_phase(self):
        """A user story: the bot draws its last card and its speed special
        rushes me down, which starts my own specials mid-enemy-turn: my
        intelligence lane dominates, so my master plan plays one of my hand
        cards — the board keeps that card in my hand until the timeline's
        card-effect flight carries it onto my lane — and after my specials
        the shuffle-back wave returns it and my remaining hand to my deck,
        joining the card my deck already held without displacing it, before
        the bot's own sweep closes the sequence."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)
        self._stage_last_card_draw(self.bot_participant, [1, 1, 3], 1)
        GameCard.objects.filter(
            game_id=self.game.id, user_id=self.human_participant.id
        ).delete()

        def stage_card(title, lane, ordinal, card_type, face_down, trusted=False, in_deck=False):
            card = Card.objects.create(title=title, artSource="", cardType=card_type)
            game_card = GameCard.create(card.id, self.game.id, self.human_participant.id)
            game_card.save()
            game_card.state.inDeck = in_deck
            game_card.state.lane = lane
            game_card.state.laneOrdinal = ordinal
            game_card.state.faceDown = face_down
            game_card.state.trusted = trusted
            game_card.state.save()
            return game_card

        trusted_game_card = stage_card(
            "Human-start", 1, 1, 0, face_down=False, trusted=True
        )
        played_game_card = stage_card("Human-hand-1", 0, 1, 0, face_down=True)
        kept_game_card = stage_card("Human-hand-2", 0, 2, 0, face_down=True)
        held_deck_game_card = stage_card(
            "Human-held-deck-card", -1, 0, 0, face_down=True, in_deck=True
        )

        def played_card_first(cards):
            cards.sort(key=lambda card: card.id == kept_game_card.id)

        with mock.patch(
            "MMM.battle_services.random.shuffle", side_effect=played_card_first
        ):
            response, timeline = self._enemy_phase_timeline()
        content = response.content.decode()

        self.assertContains(response, 'data-phase="enemy"')
        self.assertIn("rushes down", content)
        self.assertIn("enacts master plan", content)
        self.assertEqual(
            [step["kind"] for step in timeline],
            ["special-trigger", "special-trigger", "card-effect", "shuffle-back", "shuffle-back"],
        )
        trigger_participants = [
            step["participantId"]
            for step in timeline
            if step["kind"] == "special-trigger"
        ]
        self.assertEqual(
            trigger_participants,
            [self.bot_participant.id, self.human_participant.id],
        )
        int_effect = timeline[2]["affectedCards"]
        self.assertEqual(len(int_effect), 1)
        self.assertEqual(int_effect[0]["cardId"], played_game_card.id)
        self.assertEqual(int_effect[0]["sourceLane"], 0)
        self.assertEqual(int_effect[0]["sourceOrdinal"], 1)
        self.assertEqual(int_effect[0]["destinationLane"], 1)
        self.assertEqual(int_effect[0]["destinationOrdinal"], 2)
        shuffle_steps = [step for step in timeline if step["kind"] == "shuffle-back"]
        self.assertEqual(
            [step["participantId"] for step in shuffle_steps],
            [self.human_participant.id, self.bot_participant.id],
        )
        defender_shuffle_cards = {
            card["cardId"]: (
                card["sourceLane"], card["sourceOrdinal"], card["destinationLane"]
            )
            for card in shuffle_steps[0]["affectedCards"]
        }
        self.assertEqual(
            defender_shuffle_cards,
            {
                played_game_card.id: (1, 2, -1),
                kept_game_card.id: (0, 2, -1),
            },
        )

        for hand_ordinal, game_card in ((1, played_game_card), (2, kept_game_card)):
            card_tags = self._visible_card_tags(game_card.id, content)
            self.assertEqual(len(card_tags), 1)
            self.assertIn('data-source-lane="0"', card_tags[0])
            self.assertIn(f'data-source-ordinal="{hand_ordinal}"', card_tags[0])
        trusted_tags = self._visible_card_tags(trusted_game_card.id, content)
        self.assertEqual(len(trusted_tags), 1)
        self.assertIn("trustedCard", trusted_tags[0])
        self.assertIn("Deck: 1 | Hand: 2", content)

        played_game_card.state.refresh_from_db()
        self.assertTrue(played_game_card.state.inDeck)
        kept_game_card.state.refresh_from_db()
        self.assertTrue(kept_game_card.state.inDeck)
        trusted_game_card.state.refresh_from_db()
        self.assertFalse(trusted_game_card.state.inDeck)
        held_deck_game_card.state.refresh_from_db()
        self.assertTrue(held_deck_game_card.state.inDeck)
        self.assertEqual(held_deck_game_card.state.lane, -1)
        self.assertEqual(
            {played_game_card.state.lane, kept_game_card.state.lane},
            {-2, -3},
        )
        self.assertEqual(
            self.human_participant.getNextDeckCard().id, held_deck_game_card.id
        )
        self.bot_participant.refresh_from_db()
        self.assertFalse(self.bot_participant.fled)
        self.human_participant.refresh_from_db()
        self.assertFalse(self.human_participant.defeated)

    def test_bot_vis_special_renders_attack_timeline_during_enemy_phase(self):
        """A bot whose viciousness lane dominates spends a resolve card to
        attack the player; the enemy-phase render carries the attack banner,
        the resolve trust glow, the player's defeat, and the shuffle-back."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)
        lane_game_cards, deck_game_card = self._stage_last_card_draw(self.bot_participant, [2, 2, 3], 2)

        response, timeline = self._enemy_phase_timeline()
        content = response.content.decode()

        self.assertContains(response, 'data-phase="enemy"')
        self.assertIn("attacks and defeats", content)
        kinds = [step["kind"] for step in timeline]
        self.assertEqual(kinds[0], "special-trigger")
        self.assertEqual(kinds[1], "card-effect")
        self.assertEqual(kinds[2], "participant-effect")
        self.assertEqual(kinds[-1], "shuffle-back")
        resolve_spent = [
            card
            for card in timeline[1]["affectedCards"]
            if card["cardId"] == lane_game_cards[2].id
        ]
        self.assertEqual(len(resolve_spent), 1)
        self.assertTrue(resolve_spent[0]["trust"])
        self.assertEqual(timeline[2]["defeatedParticipantId"], self.human_participant.id)
        self.human_participant.refresh_from_db()
        self.assertTrue(self.human_participant.defeated)
        deck_game_card.state.refresh_from_db()
        self.assertTrue(deck_game_card.state.inDeck)

    def test_bot_res_special_renders_trust_timeline_during_enemy_phase(self):
        """A bot whose resolve lane dominates trusts its own board cards; the
        enemy-phase render carries the trust banner, the trust glows, and the
        shuffle-back."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)
        lane_game_cards, _ = self._stage_last_card_draw(self.bot_participant, [3, 3], 3)

        response, timeline = self._enemy_phase_timeline()
        content = response.content.decode()

        self.assertContains(response, 'data-phase="enemy"')
        self.assertIn("holds and trusts", content)
        kinds = [step["kind"] for step in timeline]
        self.assertEqual(kinds[0], "special-trigger")
        self.assertEqual(kinds[1], "card-effect")
        self.assertEqual(kinds[-1], "shuffle-back")
        trusted_ids = {
            card["cardId"]
            for card in timeline[1]["affectedCards"]
            if card["trust"]
        }
        self.assertEqual(
            trusted_ids, {game_card.id for game_card in lane_game_cards}
        )
        for game_card in lane_game_cards:
            game_card.state.refresh_from_db()
            self.assertTrue(game_card.state.trusted)

    def test_autochoose_off_pauses_own_special_until_continue(self):
        """A user story: with specials autochoose off, drawing my deck's last
        card waits for me. The board says a special is waiting, every other
        action is refused, and continuing resolves the special with its
        animations while the drawn card flies back into the deck."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        draw_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        self.client.post(
            reverse("MMM:toggleSpecialsAutochoose"), {"enable": "false"}
        )
        lane_game_cards, deck_card = self._stage_last_card_draw(
            self.human_participant, [3], 3
        )

        response = self.client.post(draw_url, {"action": "draw"})
        content = response.content.decode()

        self.assertNotIn("timelineSteps", content)
        loading_tag = re.search(
            r'<li class="cardContainer loading"[^>]*>', content
        )
        self.assertIsNotNone(loading_tag)
        self.assertIn(f'data-card-id="{deck_card.id}"', loading_tag.group(0))
        self.assertIn('data-source-lane="-1"', loading_tag.group(0))
        self.assertIn("special is waiting for your input", content)
        self.assertIn(
            '<input type="hidden" name="action" value="continue_special">', content
        )
        self.assertIn("Continue", content)
        self.assertEqual(
            Game.objects.get(pk=self.game.id).pendingSpecial_id,
            self.human_participant.id,
        )
        deck_card.state.refresh_from_db()
        self.assertFalse(deck_card.state.inDeck)
        self.assertEqual(deck_card.state.lane, 0)

        blocked = self.client.post(draw_url, {"action": "draw"})
        self.assertContains(blocked, "A special is waiting for input")

        response = self.client.post(draw_url, {"action": "continue_special"})
        content = response.content.decode()

        self.assertContains(response, 'data-phase="playerMoves"')
        self.assertContains(response, 'id="timelineSteps"')
        self.assertContains(response, '"shuffle-back"')
        self.assertNotIn("special is waiting for your input", content)
        self.assertIsNone(Game.objects.get(pk=self.game.id).pendingSpecial)
        deck_card.state.refresh_from_db()
        self.assertTrue(deck_card.state.inDeck)

        response = self.client.get(board_url)
        self.assertNotContains(response, "specialPending")
        self.assertNotContains(response, "timelineSteps")

    def test_possessive_owner_names_use_apostrophe_only(self):
        """A user story: when Lucas owns the pending special, the board reads
        "Lucas' special is waiting for your input" — never "Lucas's"."""
        self.human.name = "Lucas"
        self.human.save()
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        draw_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        self.client.post(
            reverse("MMM:toggleSpecialsAutochoose"), {"enable": "false"}
        )
        self._stage_last_card_draw(self.human_participant, [3], 3)
        self.client.post(draw_url, {"action": "draw"})

        content = self.client.get(board_url).content.decode()
        self.assertIn("Lucas&#39; special is waiting for your input", content)
        self.assertNotIn("Lucas&#39;s", content)

    def test_continue_special_render_keeps_cards_where_the_special_found_them(self):
        """A user story: with specials autochoose off, continuing my paused
        special resolves it over the board exactly as I left it: my lane
        cards still sit face up on their lanes and the drawn card the
        master plan played still sits in my hand where the draw left it —
        only the timeline's steps move them, ending in the shuffle-back
        wave into the deck."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        draw_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        self.client.post(
            reverse("MMM:toggleSpecialsAutochoose"), {"enable": "false"}
        )
        lane_game_cards, deck_game_card = self._stage_last_card_draw(
            self.human_participant, [0, 0], 0
        )

        self.client.post(draw_url, {"action": "draw"})
        response = self.client.post(draw_url, {"action": "continue_special"})
        content = response.content.decode()

        self.assertContains(response, 'data-phase="playerMoves"')
        self.assertContains(response, 'id="timelineSteps"')
        self.assertIn("Deck: 0 | Hand: 1", content)
        for ordinal, game_card in enumerate(lane_game_cards, start=1):
            card_tags = self._visible_card_tags(game_card.id, content)
            self.assertEqual(len(card_tags), 1)
            self.assertIn('data-source-lane="1"', card_tags[0])
            self.assertIn(f'data-source-ordinal="{ordinal}"', card_tags[0])
        drawn_card_tags = self._visible_card_tags(deck_game_card.id, content)
        self.assertEqual(len(drawn_card_tags), 1)
        self.assertIn('data-source-lane="0"', drawn_card_tags[0])
        self.assertIn('data-source-ordinal="1"', drawn_card_tags[0])

        timeline = self._board_timeline(content)
        shuffle_cards = {
            card["cardId"]: (
                card["sourceLane"], card["sourceOrdinal"], card["destinationLane"]
            )
            for card in timeline[-1]["affectedCards"]
        }
        self.assertEqual(
            shuffle_cards,
            {
                lane_game_cards[0].id: (1, 1, -1),
                lane_game_cards[1].id: (1, 2, -1),
                deck_game_card.id: (1, 3, -1),
            },
        )

    def test_deck_card_restored_for_the_draw_flight_is_never_a_playable_board_card(self):
        """A user story: my deck runs out mid-draw and the special sequence
        sweeps the drawn card back into my deck. The board still plays the
        draw flight — the card shows in my hand, loading, flying out of my
        deck — but a card that is in my deck never works as a board card:
        it carries no drag hook, and a staged play posted for it answers
        with a clear action error while the card stays in my deck; the
        settled board afterwards shows it nowhere but the deck."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        draw_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        _, deck_game_card = self._stage_last_card_draw(self.human_participant, [3], 3)

        response = self.client.post(draw_url, {"action": "draw"})
        content = response.content.decode()

        loading_tag = re.search(
            r'<li class="cardContainer loading"[^>]*>', content
        )
        self.assertIsNotNone(loading_tag)
        self.assertIn(f'data-card-id="{deck_game_card.id}"', loading_tag.group(0))
        self.assertIn('data-source-lane="-1"', loading_tag.group(0))
        self.assertIn('draggable="false"', loading_tag.group(0))
        self.assertIn('aria-disabled="true"', loading_tag.group(0))
        self.assertIn("This card is in the deck and cannot be played", loading_tag.group(0))
        self.assertNotIn('draggable="true"', loading_tag.group(0))

        deck_game_card.state.refresh_from_db()
        self.assertTrue(deck_game_card.state.inDeck)

        self.client.cookies[str(deck_game_card.id)] = (
            '{"laneValue": "2", "sourceLane": -1, "sourceOrdinal": 0, "flipFaceUp": false}'
        )
        response = self.client.post(draw_url, {"action": "end_turn"})
        content = response.content.decode()

        self.assertIn("cannot play a card that is in the deck", content)
        deck_game_card.state.refresh_from_db()
        self.assertTrue(deck_game_card.state.inDeck)
        self.assertLess(deck_game_card.state.lane, 0)
        self.assertFalse(
            GameCard.objects.filter(
                game_id=self.game.id,
                user_id=self.human_participant.id,
                state__lane=2,
            ).exists()
        )

        settled_content = self.client.get(board_url).content.decode()
        self.assertNotIn(f'data-card-id="{deck_game_card.id}"', settled_content)

    def test_autochoose_off_pauses_bot_special_until_continue(self):
        """A user story: with specials autochoose off, the bot's last-card
        draw halts its turn at the special. The enemy-phase render shows the
        bot's draw flight and a waiting special; continuing resolves the bot's
        special with its animations."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        end_turn_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        self.client.post(
            reverse("MMM:toggleSpecialsAutochoose"), {"enable": "false"}
        )
        _, deck_game_card = self._stage_last_card_draw(self.bot_participant, [0, 0], 0)

        self.client.post(end_turn_url, {"action": "end_turn"})
        response = self.client.get(board_url)
        content = response.content.decode()

        self.assertContains(response, 'data-phase="enemy"')
        self.assertNotContains(response, "timelineSteps")
        enemy_hand = re.search(
            r'<ul class="hand enemyHand">(.*?)</ul>', content, re.DOTALL
        )
        self.assertIsNotNone(enemy_hand)
        loading_tag = re.search(
            r'<li class="cardContainer faceDown loading"[^>]*>',
            enemy_hand.group(1),
        )
        self.assertIsNotNone(loading_tag)
        self.assertIn('data-source-lane="-1"', loading_tag.group(0))
        self.assertIn(f"{self.bot.name}&#39;s special is waiting for your input", content)
        self.assertEqual(
            Game.objects.get(pk=self.game.id).pendingSpecial_id,
            self.bot_participant.id,
        )
        deck_game_card.state.refresh_from_db()
        self.assertEqual(deck_game_card.state.lane, 0)
        self.assertEqual(response.cookies["turn_phase"].value, "player")

        response = self.client.post(end_turn_url, {"action": "continue_special"})
        content = response.content.decode()

        self.assertContains(response, 'data-phase="playerMoves"')
        self.assertContains(response, 'id="timelineSteps"')
        self.assertIn("enacts master plan", content)
        self.assertContains(response, '"shuffle-back"')
        self.assertNotIn("special is waiting for your input", content)
        self.assertIsNone(Game.objects.get(pk=self.game.id).pendingSpecial)
        deck_game_card.state.refresh_from_db()
        self.assertTrue(deck_game_card.state.inDeck)

    def test_continue_special_without_pending_special_errors(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        action_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        response = self.client.post(action_url, {"action": "continue_special"})

        self.assertContains(response, "No special is waiting for input")
        self.assertNotContains(response, "timelineSteps")
        self.assertIsNone(Game.objects.get(pk=self.game.id).pendingSpecial)

    def test_enemy_hand_cards_can_be_marked_loading(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)

        deck_card = self.bot_participant.getNextDeckCard()
        deck_card.state.draw()
        deck_card.state.updateOrdinal(1)
        deck_card.state.save()

        hand_cards = list(
            GameCard.objects.filter(
                game_id=self.game.id, user_id=self.bot_participant.id, state__lane=0
            )
        )
        self.assertEqual(len(hand_cards), 1)

        plays = [
            {
                "cardId": str(deck_card.id),
                "participantId": self.bot_participant.id,
                "laneValue": 0,
                "sourceLane": -2,
                "sourceOrdinal": 0,
                "flipFaceUp": False,
            }
        ]
        updated = views._update_moved_hand_cards(hand_cards, plays)

        self.assertEqual(updated[0].cssClass, "loading")
        self.assertEqual(updated[0].state.lane, -2)
        self.assertEqual(updated[0].state.laneOrdinal, 0)

    def test_update_played_cards_marks_source_state(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        end_turn_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        self.client.post(end_turn_url, {"action": "end_turn"})
        self.client.get(board_url)

        bot_lane_card = GameCard.objects.filter(
            game_id=self.game.id,
            user_id=self.bot_participant.id,
            state__lane__gt=0,
            state__trusted=False,
        ).first()
        self.assertIsNotNone(bot_lane_card)
        final_ordinal = bot_lane_card.state.laneOrdinal

        lane_rows = battle_services.context_board(
            GameCard.objects.filter(game_id=self.game.id), self.bot_participant.id
        )["laneRows"]
        plays = [
            {
                "cardId": str(bot_lane_card.id),
                "participantId": self.bot_participant.id,
                "laneValue": bot_lane_card.state.lane,
                "sourceLane": 0,
                "sourceOrdinal": 2,
                "flipFaceUp": True,
            }
        ]
        updated = views._update_played_cards(lane_rows, plays)

        marked = [
            card
            for row in updated
            for card in row["cards"]
            if card.id == bot_lane_card.id
        ]
        self.assertEqual(len(marked), 1)
        self.assertEqual(marked[0].cssClass, "loading")
        self.assertEqual(marked[0].state.lane, 0)
        self.assertEqual(marked[0].state.laneOrdinal, 2)
        self.assertNotEqual(marked[0].state.laneOrdinal, final_ordinal)

    def test_foreign_play_cookies_not_consumed_as_player_actions(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        action_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)

        bot_card = GameCard.objects.filter(
            game_id=self.game.id, user_id=self.bot_participant.id
        ).first()
        bot_lane_cards = GameCard.objects.filter(
            game_id=self.game.id,
            user_id=self.bot_participant.id,
            state__lane__gt=0,
        ).count()
        
        self.client.cookies[str(bot_card.id)] = (
            '{"laneValue": 2, "sourceLane": 0, "sourceOrdinal": 1, "flipFaceUp": true}'
        )
        response = self.client.post(action_url, {"action": "draw"})

        self.assertNotContains(response, "Action error")
        human_hand_cards = GameCard.objects.filter(
            game_id=self.game.id,
            user_id=self.human_participant.id,
            state__lane=0,
        ).count()
        self.assertEqual(human_hand_cards, 1)
        self.assertEqual(
            GameCard.objects.filter(
                game_id=self.game.id,
                user_id=self.bot_participant.id,
                state__lane__gt=0,
            ).count(),
            bot_lane_cards,
        )

    def test_staged_play_cookie_from_board_consumes_the_play(self):
        """A play staged under the card id rendered on the board lands the card."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        draw_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        end_turn_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        self.client.post(draw_url, {"action": "draw"})

        hand_card = GameCard.objects.filter(
            game_id=self.game.id,
            user_id=self.human_participant.id,
            state__lane=0,
        ).get()

        # The drag-drop JS reads the card id the board renders and stages the
        # play cookie under that exact name, so the rendered id must be the
        # name the board action resolves back to this card.
        board = self.client.get(board_url)
        hand_fans = re.findall(
            r'<ul class="hand hand-fan" data-fan-index="\d+">(.*?)</ul>',
            board.content.decode(),
            re.DOTALL,
        )
        rendered_hand_card_ids = re.findall(
            r'<li class="cardContainer [^>]+data-card-id="([^"]+)"[^>]*>',
            "".join(hand_fans),
        )

        self.assertEqual(rendered_hand_card_ids, [str(hand_card.id)])

        self.client.cookies[rendered_hand_card_ids[0]] = (
            '{"laneValue": "2", "sourceLane": 0, "sourceOrdinal": 1, "flipFaceUp": false}'
        )
        response = self.client.post(end_turn_url, {"action": "end_turn"})

        self.assertNotContains(response, "Action error")
        hand_card.refresh_from_db()
        self.assertEqual(hand_card.state.lane, 2)
        self.assertTrue(hand_card.state.faceDown)
        self.assertEqual(
            GameCard.objects.filter(
                game_id=self.game.id,
                user_id=self.human_participant.id,
                state__lane=0,
            ).count(),
            0,
        )

    def test_empty_enemy_hand_renders_no_empty_indicator(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        
        self.assertFalse(
            GameCard.objects.filter(game_id=self.game.id, state__lane=0).exists()
        )

        response = self.client.get(board_url)
        content = response.content.decode()

        self.assertEqual(content.count("emptyHand"), 1)

        enemy_hand = re.search(
            r'<ul class="hand enemyHand">(.*?)</ul>', content, re.DOTALL
        )
        self.assertIsNotNone(enemy_hand)
        self.assertNotIn("emptyHand", enemy_hand.group(1))
        self.assertEqual(enemy_hand.group(1).strip(), "")

    def test_enemy_deck_and_hand_have_no_interactive_hooks(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        
        revealed_lane_card = self._initialize_with_hand_card(
            self.human_participant, self.human_cards[1]
        )
        self.human_participant.playCard(
            revealed_lane_card.id, flipFaceUp=True, specialClause=True
        )
        facedown_lane_card = self._initialize_with_hand_card(
            self.human_participant, self.human_cards[2]
        )
        self.human_participant.playCard(facedown_lane_card.id, specialClause=True)

        response = self.client.get(board_url)
        content = response.content.decode()
        
        enemy_deck_hand = re.search(
            r'<div class="enemyDeckHand">(.*?)<ul class="lanes">', content, re.DOTALL
        )
        self.assertIsNotNone(enemy_deck_hand)
        block = enemy_deck_hand.group(1)
        self.assertNotIn("<form", block)
        for button_tag in re.findall(r'<button[^>]*>', block):
            self.assertIn(
                'disabled', button_tag,
                "the enemy deck and hand may only carry inert controls",
            )
        self.assertNotIn("draggable", block)
        self.assertNotIn("data-card-id", block)

        enemy_section = re.search(
            r'<ul class="enemyBoards.*?>(.*?)</ul>\s*<ul class="basic-mat table">',
            content, re.DOTALL
        )
        self.assertIsNotNone(enemy_section)
        self.assertNotIn('tabindex', enemy_section.group(1))
        
        own_board = re.search(
            r'<li class="playerBoard.*?(?=<div class="deckHand)',
            content, re.DOTALL
        )
        self.assertIsNotNone(own_board)
        own_board_markup = own_board.group(0)

        def row_container_tags(row_title):
            return [
                tag
                for row in re.findall(
                    rf'<ul class="cardRow" title="{row_title}">(.*?)</ul>',
                    own_board_markup,
                    re.DOTALL,
                )
                for tag in re.findall(r'<li class="cardContainer[^>]*>', row)
            ]

        flippable_tags = row_container_tags("cards")
        self.assertTrue(flippable_tags)
        for tag in flippable_tags:
            if "faceDown" in tag:
                self.assertIn('tabindex="0"', tag)
            else:
                self.assertNotIn("tabindex", tag)

        trusted_tags = row_container_tags("trustedCards")
        self.assertTrue(trusted_tags)
        for tag in trusted_tags:
            self.assertNotIn("tabindex", tag)
            self.assertIn("data-card-id", tag)

        self.assertContains(response, 'class="card back draw"')

    def test_flip_exhaustion_blocks_but_keeps_face_down_cards_focusable(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)

        revealed_lane_card = self._initialize_with_hand_card(
            self.human_participant, self.human_cards[1]
        )
        self.human_participant.playCard(
            revealed_lane_card.id, flipFaceUp=True, specialClause=True
        )
        facedown_lane_card = self._initialize_with_hand_card(
            self.human_participant, self.human_cards[2]
        )
        self.human_participant.playCard(facedown_lane_card.id, specialClause=True)

        self.human_participant.flippedCardsAmount = 5
        self.human_participant.save(update_fields=["flippedCardsAmount"])

        response = self.client.get(board_url)
        content = response.content.decode()
        self.assertIn('data-flips-left="0"', content)

        own_board = re.search(
            r'<li class="playerBoard.*?(?=<div class="deckHand)',
            content, re.DOTALL,
        )
        self.assertIsNotNone(own_board)
        own_board_markup = own_board.group(0)

        def row_container_tags(row_title):
            return [
                tag
                for row in re.findall(
                    rf'<ul class="cardRow" title="{row_title}">(.*?)</ul>',
                    own_board_markup,
                    re.DOTALL,
                )
                for tag in re.findall(r'<li class="cardContainer[^>]*>', row)
            ]

        flip_blocked_title = self.human_participant.getTurnAllowances()["blocked_titles"]["flip"]
        lane_tags = row_container_tags("cards")
        self.assertTrue(any("faceDown" in tag for tag in lane_tags))
        for tag in lane_tags:
            css_class = re.search(r'class="([^"]*)"', tag).group(1)
            if "faceDown" in tag:
                self.assertIn("blocked", css_class.split())
                self.assertIn('tabindex="0"', tag)
                self.assertIn(flip_blocked_title, tag)
            else:
                self.assertNotIn("tabindex", tag)

        for tag in row_container_tags("trustedCards"):
            self.assertNotIn("tabindex", tag)

    def test_game_ending_end_turn_renders_player_moves_instead_of_redirecting(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        end_turn_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)

        self.human_participant.defeated = True
        self.human_participant.save()

        response = self.client.post(end_turn_url, {"action": "end_turn"})
        
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-phase="playerMoves"')
        self.assertContains(response, f'data-next-url="{board_url}"')
        self.assertEqual(response.cookies["turn_phase"].value, "enemy")

    def test_finished_game_enemy_phase_targets_result_and_ends_phase_chain(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        end_turn_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])
        result_url = reverse("MMM:viewResult", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        self.human_participant.defeated = True
        self.human_participant.save()

        self.client.post(end_turn_url, {"action": "end_turn"})

        response = self.client.get(board_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-phase="enemy"')
        self.assertContains(response, f'data-next-url="{result_url}"')

        self.assertEqual(response.cookies["turn_phase"].value, "")
        self.assertEqual(response.cookies["turn_phase"]["max-age"], 0)

        response = self.client.get(board_url)
        self.assertRedirects(response, result_url)

    def test_game_ending_draw_targets_result_url(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        draw_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        result_url = reverse("MMM:viewResult", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)

        # force the game to be over before the draw POST
        self.bot_participant.defeated = True
        self.bot_participant.save()

        # a non-end_turn action render on a finished game still renders its
        # animation (200, not a redirect), but navigates to the result page
        response = self.client.post(draw_url, {"action": "draw"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'data-next-url="{result_url}"')

    def test_plain_board_get_on_finished_game_redirects_to_result(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])
        result_url = reverse("MMM:viewResult", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        self.human_participant.defeated = True
        self.human_participant.save()

        # a plain board visit on a finished game (no animation cookies, no
        # phase signal) has nothing left to play out and skips to the results
        self.client.cookies = SimpleCookie()
        response = self.client.get(board_url)
        self.assertRedirects(response, result_url)

    def test_finished_game_redirect_deletes_stale_phase_cookie(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])
        result_url = reverse("MMM:viewResult", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        self.human_participant.defeated = True
        self.human_participant.save()

        # a stale phase signal never lingers on a finished game: the redirect
        # response deletes it (a stale "player" signal renders nothing, so
        # this visit has no sequence left to play out)
        self.client.cookies = SimpleCookie()
        self.client.cookies["turn_phase"] = "player"
        response = self.client.get(board_url)
        self.assertRedirects(response, result_url)
        self.assertEqual(response.cookies["turn_phase"].value, "")
        self.assertEqual(response.cookies["turn_phase"]["max-age"], 0)
        self.assertEqual(response.cookies["turn_phase"]["path"], board_url)

    def test_result_redirects_back_to_board_when_unfinished(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])
        result_url = reverse("MMM:viewResult", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)

        # the viewResult guard is unchanged: an unfinished game has no result
        # page yet and bounces back to the board
        response = self.client.get(result_url)
        self.assertRedirects(response, board_url)

    # ------------------------------------------------------------------
    # Blocked-board-visuals tests
    # ------------------------------------------------------------------

    def _create_all_resolve_game(self):
        """Create a game where the human has 4 all-Resolve cards (intCount=0, spdCount=0, tactics=0)."""
        player = Player.objects.create(name="ResolvePlayer")
        owner = CardOwnerHistory.objects.create(cardOwner=player)
        cards = [self._create_owned_card(owner, f"Resolve-{i}", 3) for i in range(4)]
        deck = Deck.create(
            player.id, deckTitle="All Resolve", newDescription="all resolve", newDeckCards=cards
        )
        bot = Player.objects.create(name="ResolveBot")
        bot_owner = CardOwnerHistory.objects.create(cardOwner=bot)
        bot_cards = [self._create_owned_card(bot_owner, f"Bot-{i}", i % 4) for i in range(4)]
        bot_deck = Deck.create(
            bot.id, deckTitle="Bot deck", newDescription="test", newDeckCards=bot_cards
        )
        history = BattleHistory.objects.create(challenger=player)
        game = Game.objects.create(title="ResolveGame", history=history, roundNumber=0)
        participant = history.addHumanChallenger(
            challengerPlayer_id=player.id, startingCard_id=cards[0].id, deck_id=deck.id,
        )
        history.addRobotChallenger(
            challengerPlayer_id=bot.id, startingCard_id=bot_cards[0].id, deck_id=bot_deck.id,
        )
        return game, player, participant

    def test_fresh_board_no_blocked(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        response = self.client.get(board_url)
        content = response.content.decode()

        # No element has "blocked" as a CSS class on a fresh board
        for pattern in ('class="deck blocked"', 'class="card back draw blocked"'):
            self.assertNotIn(pattern, content)
        self.assertNotRegex(content, r'class="[^"]*blocked[^"]*"')

        # The draw button renders with its standard class
        self.assertContains(response, 'class="card back draw"')

    def test_hand_cards_draggable_when_not_blocked(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        draw_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        response = self.client.post(draw_url, {"action": "draw"})
        content = response.content.decode()

        # Hand card has draggable="true" when plays_left > 0
        self.assertIn('draggable="true"', content)
        # No blocked class on the hand card container
        self.assertNotIn('blocked"', content)

    def test_all_resolve_draw_exhaustion(self):
        game, player, participant = self._create_all_resolve_game()
        confirm_url = reverse("MMM:confirmChallenge", args=[game.id, player.id])
        draw_url = reverse("MMM:boardAction", args=[game.id, player.id])

        self.client.post(confirm_url)

        # Exhaust the single draw (intCount=0 → draws_left=1)
        response = self.client.post(draw_url, {"action": "draw"})

        self.assertRegex(response.content.decode(), r'class="deck blocked(?:\s|")')
        self.assertContains(response, "disabled")
        self.assertContains(response, "Draw limit reached")

    def test_mid_turn_play_flip_exhaustion(self):
        game, player, participant = self._create_all_resolve_game()
        confirm_url = reverse("MMM:confirmChallenge", args=[game.id, player.id])
        draw_url = reverse("MMM:boardAction", args=[game.id, player.id])
        end_turn_url = reverse("MMM:boardAction", args=[game.id, player.id])
        board_url = reverse("MMM:viewBoard", args=[game.id, player.id])

        self.client.post(confirm_url)

        # Round 1: draw, end_turn, enemy GET, board GET (to clear phase)
        self.client.post(draw_url, {"action": "draw"})
        self.client.post(end_turn_url, {"action": "end_turn"})
        self.client.get(board_url)
        self.client.get(board_url)

        # Round 2: draw 1 card into hand
        self.client.post(draw_url, {"action": "draw"})

        # Find a card in hand (there are 2 — one from each round)
        hand_card = GameCard.objects.filter(
            game_id=game.id, user_id=participant.id, state__lane=0
        ).first()

        # Stage a play cookie that plays the card face-down (no flip) to consume
        # both a play and leave the card face-down in the lane
        self.client.cookies[str(hand_card.id)] = (
            '{"laneValue": 4, "sourceLane": 0, "sourceOrdinal": 1, "flipFaceUp": false}'
        )

        # POST draw: cookie consumption exhausts plays+flips, then draw fails
        response = self.client.post(draw_url, {"action": "draw"})
        content = response.content.decode()

        # Hand cards are blocked with draggable="false" and play tooltip
        self.assertIn('draggable="false"', content)
        self.assertIn("Play limit reached", content)

        # Face-down lane cards are blocked with flip tooltip
        self.assertIn("faceDown", content)
        self.assertIn("Flip limit reached", content)

    def test_turn_counters_hidden(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        draw_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        response = self.client.post(draw_url, {"action": "draw"})
        content = response.content.decode()

        # id="turnCounters" hidden is in the DOM
        self.assertContains(response, 'id="turnCounters"')
        self.assertContains(response, "hidden")
        # Counter text still rendered inside the hidden span
        self.assertIn("1d", content)

    # ------------------------------------------------------------------
    # Disabled-button affordance tests
    # ------------------------------------------------------------------

    def _board_button_tags(self, content):
        return re.findall(r'<button[^>]*>', content)

    def _single_board_button_tag(self, content, class_marker):
        matching = [
            button_tag for button_tag in self._board_button_tags(content)
            if f'class="{class_marker}' in button_tag
        ]
        self.assertEqual(len(matching), 1, f"expected one {class_marker!r} button")
        return matching[0]

    def _assert_button_affordance_contract(self, content):
        """Every rendered board button is a known control that either works
        right now or is disabled with a truthful unavailable reason as its
        title."""
        button_tags = self._board_button_tags(content)
        self.assertTrue(button_tags, "board renders no buttons")
        available_titles = ("Draw card", "End turn", "Skip", "Continue the special")
        for button_tag in button_tags:
            if not any(marker in button_tag for marker in (
                'class="card back draw',
                'class="end-turn',
                'class="continue-special',
            )):
                self.fail(f"unknown board button in inventory: {button_tag}")
            title_match = re.search(r'title="([^"]*)"', button_tag)
            self.assertIsNotNone(title_match, f"button without a title: {button_tag}")
            if 'disabled' in button_tag:
                self.assertNotIn(
                    title_match.group(1),
                    available_titles,
                    f"disabled button without a truthful reason: {button_tag}",
                )

    def test_board_button_inventory_is_complete_and_dead_targeting_is_gone(self):
        """User story: I open my board and every control I can see is real.
        The old opponent-target arrows never did anything, so they are gone
        from the page; the buttons that remain — Draw and End turn — are
        available with their plain titles."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)
        content = self.client.get(board_url).content.decode()

        self.assertNotIn('class="targeting"', content)
        self.assertNotIn('data-target-participant-id', content)
        self.assertNotIn('enemy-targeting', content)

        available_buttons = []
        for button_tag in self._board_button_tags(content):
            if 'class="card back draw' in button_tag:
                available_buttons.append('draw')
            elif 'class="end-turn' in button_tag:
                available_buttons.append('end-turn')
            else:
                self.fail(f"unknown board button in inventory: {button_tag}")
        self.assertEqual(available_buttons, ['draw', 'end-turn'])
        self.assertNotIn('disabled', self._single_board_button_tag(content, 'card back draw'))
        self.assertIn(
            'title="Draw card"',
            self._single_board_button_tag(content, 'card back draw'),
        )
        self.assertNotIn('disabled', self._single_board_button_tag(content, 'end-turn'))
        self.assertIn(
            'title="End turn"',
            self._single_board_button_tag(content, 'end-turn'),
        )
        self._assert_button_affordance_contract(content)

    def test_player_moves_phase_disables_end_turn_with_reason_until_settled(self):
        """User story: I submit my end turn and my staged card flights start
        playing. The end-turn button is greyed out and cannot be activated
        while that animation runs — its hover title says exactly that — and
        once the board settles it is a normal usable button again."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        end_turn_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)

        moved_content = self.client.post(
            end_turn_url, {"action": "end_turn"}
        ).content.decode()
        self.assertIn('data-phase="playerMoves"', moved_content)
        moved_end_turn = self._single_board_button_tag(moved_content, 'end-turn')
        self.assertIn('disabled', moved_end_turn)
        self.assertIn(
            'title="End turn is unavailable while your moves animate"', moved_end_turn
        )
        self.assertNotIn('autofocus', moved_end_turn)
        moved_draw = self._single_board_button_tag(moved_content, 'card back draw')
        self.assertNotIn('disabled', moved_draw)
        self.assertIn('title="Draw card"', moved_draw)
        self._assert_button_affordance_contract(moved_content)

        enemy_content = self.client.get(board_url).content.decode()
        self.assertIn('data-phase="enemy"', enemy_content)
        enemy_end_turn = self._single_board_button_tag(enemy_content, 'end-turn')
        self.assertNotIn('disabled', enemy_end_turn)
        self.assertIn('title="Skip"', enemy_end_turn)
        self._assert_button_affordance_contract(enemy_content)

        player_content = self.client.get(board_url).content.decode()
        self.assertIn('data-phase="player"', player_content)
        player_end_turn = self._single_board_button_tag(player_content, 'end-turn')
        self.assertNotIn('disabled', player_end_turn)
        self.assertIn('title="End turn"', player_end_turn)
        self._assert_button_affordance_contract(player_content)

        self.client.cookies = SimpleCookie()
        settled_content = self.client.get(board_url).content.decode()
        settled_end_turn = self._single_board_button_tag(settled_content, 'end-turn')
        self.assertNotIn('disabled', settled_end_turn)
        self.assertIn('title="End turn"', settled_end_turn)
        self.assertIn('autofocus', settled_end_turn)
        self._assert_button_affordance_contract(settled_content)

    def test_pending_special_blocks_end_turn_but_keeps_continue_available(self):
        """User story: with specials autochoose off, drawing my deck's last
        card pauses the game for my special. The Continue button is the one
        working control; End turn is disabled with the waiting-special
        reason on hover, and continuing the special hands the board back."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        draw_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)
        self.client.post(
            reverse("MMM:toggleSpecialsAutochoose"), {"enable": "false"}
        )
        self._stage_last_card_draw(self.human_participant, [3], 3)

        pending_content = self.client.post(draw_url, {"action": "draw"}).content.decode()
        self.assertIn("special is waiting for your input", pending_content)
        continue_tag = self._single_board_button_tag(pending_content, 'continue-special')
        self.assertNotIn('disabled', continue_tag)
        self.assertIn('title="Continue the special"', continue_tag)
        end_turn_tag = self._single_board_button_tag(pending_content, 'end-turn')
        self.assertIn('disabled', end_turn_tag)
        self.assertIn(
            'title="A special is waiting for input; continue it first."', end_turn_tag
        )
        self._assert_button_affordance_contract(pending_content)

        resolved_content = self.client.post(
            draw_url, {"action": "continue_special"}
        ).content.decode()
        self.assertIn('data-phase="playerMoves"', resolved_content)
        self.assertNotIn("special is waiting for your input", resolved_content)
        resolved_end_turn = self._single_board_button_tag(resolved_content, 'end-turn')
        self.assertIn('disabled', resolved_end_turn)
        self.assertIn(
            'title="End turn is unavailable while your moves animate"',
            resolved_end_turn,
        )
        self._assert_button_affordance_contract(resolved_content)

    def test_bot_pending_special_keeps_skip_and_continue_but_blocks_player_buttons(self):
        """User story: the bot draws its last card with autochoose off, so
        its special waits for me. During the enemy animation the Skip and
        Continue buttons keep working; once my board settles, my End turn
        and Draw buttons are disabled with the waiting-special reason until
        I continue the special."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        end_turn_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)
        self.client.post(
            reverse("MMM:toggleSpecialsAutochoose"), {"enable": "false"}
        )
        self._stage_last_card_draw(self.bot_participant, [0, 0], 0)

        self.client.post(end_turn_url, {"action": "end_turn"})
        enemy_content = self.client.get(board_url).content.decode()
        self.assertIn('data-phase="enemy"', enemy_content)
        self.assertIn("special is waiting for your input", enemy_content)
        enemy_end_turn = self._single_board_button_tag(enemy_content, 'end-turn')
        self.assertNotIn('disabled', enemy_end_turn)
        self.assertIn('title="Skip"', enemy_end_turn)
        self.assertNotIn(
            'disabled',
            self._single_board_button_tag(enemy_content, 'continue-special'),
        )
        self._assert_button_affordance_contract(enemy_content)

        waiting_content = self.client.get(board_url).content.decode()
        self.assertIn('data-phase="player"', waiting_content)
        waiting_continue = self._single_board_button_tag(
            waiting_content, 'continue-special'
        )
        self.assertNotIn('disabled', waiting_continue)
        self.assertIn('title="Continue the special"', waiting_continue)
        waiting_end_turn = self._single_board_button_tag(waiting_content, 'end-turn')
        self.assertIn('disabled', waiting_end_turn)
        self.assertIn(
            'title="A special is waiting for input; continue it first."',
            waiting_end_turn,
        )
        waiting_draw = self._single_board_button_tag(waiting_content, 'card back draw')
        self.assertIn('disabled', waiting_draw)
        self.assertIn(
            'title="A special is waiting for input; continue it first."', waiting_draw
        )
        self._assert_button_affordance_contract(waiting_content)

    # ------------------------------------------------------------------
    # Staged-action-blocking tests
    # ------------------------------------------------------------------

    def test_staged_play_blocks_remaining_hand(self):
        """After staging a play via cookie, remaining hand cards get .blocked and draggable="false"."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        draw_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)

        # Draw 2 cards into hand (intCount=1 → draws_left=2)
        for _ in range(2):
            self.client.post(draw_url, {"action": "draw"})

        self.human_participant.refresh_from_db()
        # plays_left = max(0, 2+tactics-drawn-flipped-played) = max(0, 2+1-2-0-0) = 1
        self.assertEqual(self.human_participant.getTurnAllowances()["plays_left"], 1)

        hand_cards = list(GameCard.objects.filter(
            game_id=self.game.id, user_id=self.human_participant.id, state__lane=0
        ))
        self.assertEqual(len(hand_cards), 2)

        # Stage 1 play via the card's id (play to lane 4, face down)
        self.client.cookies[str(hand_cards[0].id)] = (
            '{"laneValue": 4, "sourceLane": 0, "sourceOrdinal": 1, "flipFaceUp": false}'
        )

        # POST draw: cookie consumption exhausts the single play slot
        response = self.client.post(draw_url, {"action": "draw"})

        # Remaining hand card must be blocked (draggable="false" on the hand card,
        # not the profile image)
        self.assertIn("Play limit reached", response.content.decode())

    def test_staged_flip_blocks_remaining_lane_cards(self):
        """After exhausting flips via a play+flip cookie, face-down lane cards show blocked."""
        game, player, participant = self._create_all_resolve_game()
        confirm_url = reverse("MMM:confirmChallenge", args=[game.id, player.id])
        draw_url = reverse("MMM:boardAction", args=[game.id, player.id])

        self.client.post(confirm_url)

        # Draw 1 card into hand
        self.client.post(draw_url, {"action": "draw"})

        hand_card = GameCard.objects.filter(
            game_id=game.id, user_id=participant.id, state__lane=0
        ).first()

        # Play it face-down to lane 4 (flipFaceUp=false) via its card id.
        # With int=0, spd=0, after 1 draw + 1 face-down play:
        # flips_left = max(0, 1+min(0, 1-1-1)-0) = 0
        self.client.cookies[str(hand_card.id)] = (
            '{"laneValue": 4, "sourceLane": 0, "sourceOrdinal": 1, "flipFaceUp": false}'
        )

        response = self.client.post(draw_url, {"action": "draw"})
        self.assertIn("Flip limit reached", response.content.decode())

    def test_end_turn_submitted_staged_play_renders_loading_from_hand_source(self):
        """Submitting a staged play keeps the cookie flow and loading flight.

        The drag-drop system stages a play as a card-id keyed cookie with
        lane, source lane, source ordinal and flip fields. Ending the turn
        must consume that cookie, move the card into its lane, and render
        it loading with the hand position as its source so the existing
        hand-to-lane flight animation plays from where the card was.
        """
        from urllib.parse import quote

        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        action_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        self.client.post(action_url, {"action": "draw"})

        hand_card = GameCard.objects.filter(
            game_id=self.game.id,
            user_id=self.human_participant.id,
            state__lane=0,
        ).first()
        hand_ordinal = hand_card.state.laneOrdinal
        staged_payload = json.dumps({
            "laneValue": "2",
            "sourceLane": "0",
            "sourceOrdinal": str(hand_ordinal),
            "flipFaceUp": False,
        })
        self.client.cookies[str(hand_card.id)] = quote(staged_payload)

        response = self.client.post(action_url, {"action": "end_turn"})
        content = response.content.decode()

        self.assertContains(response, 'data-phase="playerMoves"')
        loading_tags = re.findall(r'<li class="cardContainer[^"]*loading"[^>]*>', content)
        self.assertEqual(len(loading_tags), 1)
        self.assertIn('data-source-lane="0"', loading_tags[0])
        self.assertIn(f'data-source-ordinal="{hand_ordinal}"', loading_tags[0])
        self.assertIn(f'name="card_id" value="{hand_card.id}"', content)

        played_card = GameCard.objects.select_related("state").get(pk=hand_card.id)
        self.assertEqual(played_card.state.lane, 2)
        self.assertFalse(played_card.state.inDeck)

        board_path = action_url[:action_url.rfind("action")]
        cleared_cookie = response.cookies.get(str(hand_card.id))
        self.assertIsNotNone(cleared_cookie)
        self.assertEqual(cleared_cookie.value, "")
        self.assertEqual(cleared_cookie["path"], board_path)

    def test_over_playing_shrinks_draw_budget(self):
        """With low int+spd, staging plays reduces draws_left via the min clause so the deck shows .blocked."""
        game, player, participant = self._create_all_resolve_game()
        confirm_url = reverse("MMM:confirmChallenge", args=[game.id, player.id])
        board_url = reverse("MMM:viewBoard", args=[game.id, player.id])

        self.client.post(confirm_url)

        # int=0, spd=0 → draws_left = max(0, 1 + min(0, 1-played-flipped) - drawn)
        # Over-playing: played=2, drawn=0 → min(0, 1-2) = -1 → draws_left = 0
        participant.playedCardsAmount = 2
        participant.save()

        allowances = participant.getTurnAllowances()
        self.assertEqual(allowances["draws_left"], 0)

        response = self.client.get(board_url)
        self.assertRegex(response.content.decode(), r'class="deck blocked(?:\s|")')

    # ------------------------------------------------------------------
    # Hologram row tests
    # ------------------------------------------------------------------

    def test_player_lanes_have_hologram_row(self):
        """Player lanes render an empty .hologramRow above the card rows."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        response = self.client.get(board_url)
        content = response.content.decode()

        # Count hologramRow elements in player lanes (should be 4 — one per lane)
        self.assertEqual(content.count('class="hologramRow"'), 4)

    def test_enemy_lanes_have_no_hologram_row(self):
        """Enemy lanes must NOT contain a .hologramRow."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        response = self.client.get(board_url)
        content = response.content.decode()

        # Enemy board section should not mention hologramRow
        enemy_section = re.search(
            r'<ul class="enemyBoards.*?>(.*?)</ul>\s*<ul class="basic-mat table">',
            content, re.DOTALL
        )
        if enemy_section:
            self.assertNotIn('hologramRow', enemy_section.group(1))

    def test_touch_drag_stages_and_returns_cards_via_dom(self):
        import os
        import subprocess
        import tempfile

        static_dir = os.path.join(os.path.dirname(__file__), '..', 'var', 'www', 'static')
        with open(os.path.join(static_dir, 'cardDragDrop.js')) as js_file:
            drag_js = js_file.read()

        harness = FAKE_ELEMENT_NAVIGATION_CORE + r"""
const documentListeners = {};
const windowListeners = {};
const holdTimers = [];
let nextTimerId = 1;
let nowMs = 1000;
Date.now = () => nowMs;

const body = new FakeElement('body');
const playerScreen = new FakeElement('div', 'playerScreen');
body.appendChild(playerScreen);
const matTable = new FakeElement('ul', 'basic-mat table');
playerScreen.appendChild(matTable);
const playerBoard = new FakeElement('div', 'playerBoard');
matTable.appendChild(playerBoard);

const lanesEl = new FakeElement('ul', 'lanes');
playerBoard.appendChild(lanesEl);
const holoRows = [];
['Intelligence', 'Speed', 'Visciousness', 'Resolve'].forEach((laneName) => {
    const lane = new FakeElement('li', `lane ${laneName}`);
    lane.classList[1] = laneName;
    lanesEl.appendChild(lane);
    const holoRow = new FakeElement('ul', 'hologramRow');
    lane.appendChild(holoRow);
    holoRows.push(holoRow);
});

const deckHand = new FakeElement('div', 'deckHand handContainer');
matTable.appendChild(deckHand);
const handScroll = new FakeElement('div', 'hand-scroll');
deckHand.appendChild(handScroll);
const handList = new FakeElement('ul', 'hand');
handScroll.appendChild(handList);

const makeHandCard = (cardId, cardLane, sourceOrdinal) => {
    const card = new FakeElement('li', 'cardContainer');
    card.setAttribute('tabindex', '0');
    card.setAttribute('draggable', 'true');
    card.dataset.cardLane = String(cardLane);
    card.dataset.sourceLane = '0';
    card.dataset.sourceOrdinal = String(sourceOrdinal);
    const cardFace = new FakeElement('div', 'card smallCard');
    card.appendChild(cardFace);
    const input = new FakeElement('input');
    input.setAttribute('type', 'hidden');
    input.setAttribute('name', 'card_id');
    input.setAttribute('value', String(cardId));
    card.appendChild(input);
    handList.appendChild(card);
    return card;
};
const handA = makeHandCard(301, 1, 1);
const handB = makeHandCard(302, 3, 2);
const handC = makeHandCard(303, 2, 3);

const endTurnForm = new FakeElement('form', 'cardActionForm');
playerScreen.appendChild(endTurnForm);
const endTurnButton = new FakeElement('button', 'end-turn');
endTurnForm.appendChild(endTurnButton);
const focusedHandCardInput = new FakeElement('input');
focusedHandCardInput.setAttribute('type', 'hidden');
focusedHandCardInput.setAttribute('name', 'focused_hand_card');
focusedHandCardInput.setAttribute('value', '1');
endTurnForm.appendChild(focusedHandCardInput);

const turnLimits = new FakeElement('div');
turnLimits.id = 'turnLimits';
turnLimits.dataset = {
    intCount: '2', spdCount: '0', tactics: '0',
    drawn: '0', played: '0', flipped: '0',
    focusedHandCard: '1',
    drawBlockedTitle: 'draw blocked',
    playBlockedTitle: 'play blocked',
    flipBlockedTitle: 'flip blocked',
};

let pointElement = null;
const fakeDocument = {
    documentElement: { contains: () => true },
    querySelector(selector) { return body.querySelector(selector); },
    querySelectorAll(selector) { return body.querySelectorAll(selector); },
    getElementById(id) {
        if (id === 'turnLimits') return turnLimits;
        for (const el of descendantsInOrder(body)) {
            if (el.id === id) return el;
        }
        return null;
    },
    createElement: (tag) => new FakeElement(tag),
    createElementNS: () => new FakeElement('svg'),
    addEventListener(event, handler) {
        (documentListeners[event] ??= []).push(handler);
    },
    removeEventListener(event, handler) {
        documentListeners[event] = (documentListeners[event] ?? []).filter((h) => h !== handler);
    },
    elementFromPoint() { return pointElement; },
    hidden: false,
    visibilityState: 'visible',
    body,
    activeElement: null,
};

const cookieWrites = [];
Object.defineProperty(fakeDocument, 'cookie', {
    set(value) { cookieWrites.push(value); },
    get() { return cookieWrites.join('; '); },
});

for (const el of [body, playerScreen, playerBoard, endTurnForm, endTurnButton, handA, handB, handC, ...holoRows]) {
    el.focus = () => { fakeDocument.activeElement = el; };
    el.blur = () => { if (fakeDocument.activeElement === el) fakeDocument.activeElement = body; };
}

global.document = fakeDocument;
global.window = {
    addEventListener(event, handler) {
        (windowListeners[event] ??= []).push(handler);
    },
    removeEventListener(event, handler) {
        windowListeners[event] = (windowListeners[event] ?? []).filter((h) => h !== handler);
    },
    cardDragDrop: null,
    location: { pathname: '/MMM/game/1/board/1/action/' },
    setTimeout(callback) {
        const id = nextTimerId++;
        holdTimers.push({ id, callback });
        return id;
    },
    clearTimeout(id) {
        const index = holdTimers.findIndex((task) => task.id === id);
        if (index !== -1) holdTimers.splice(index, 1);
    },
};
global.CSS = { escape: (value) => String(value) };
global.getComputedStyle = () => ({ getPropertyValue: () => '1' });
global.Element = function Element() {};
global.MutationObserver = function (handler) {
    this.observe = () => {};
    this.disconnect = () => {};
};

const dragCode = __DRAG_JS__;
eval(dragCode);
(documentListeners['DOMContentLoaded'] || []).forEach((entry) => entry());
const system = global.window.cardDragDrop;
if (!system) throw new Error('cardDragDrop not instantiated');

const zoneFor = (laneValue) => fakeDocument.getElementById(`drop-zone-${laneValue}`);
const cloneInBody = () => descendantsInOrder(body).find(
    (el) => el.classList.contains('touch-drag-clone')
);
const zoneHighlighted = () => [1, 2, 3, 4].every(
    (laneValue) => zoneFor(laneValue).classList.contains('drop-zone-highlight')
);
const stagedHologramFor = (cardId) => holoRows.flatMap((row) => row.children).find(
    (el) => el.dataset.stagedForCardId === String(cardId)
);

const touchEvent = (type, touch) => {
    let prevented = false;
    return {
        type,
        changedTouches: [touch],
        touches: type === 'touchend' || type === 'touchcancel' ? [] : [touch],
        preventDefault() { prevented = true; },
        get prevented() { return prevented; },
    };
};
const cardTouchStart = (card, touch) => {
    const event = touchEvent('touchstart', touch);
    event.currentTarget = card;
    (card.eventHandlers['touchstart'] ?? []).forEach((handler) => handler(event));
    return event;
};
const documentTouch = (type, touch) => {
    const event = touchEvent(type, touch);
    (documentListeners[type] ?? []).forEach((handler) => handler(event));
    return event;
};

const assert = (label, condition) => {
    if (!condition) throw new Error('FAILED: ' + label);
    console.log('ok: ' + label);
};

pointElement = handList;

cardTouchStart(handA, { identifier: 7, clientX: 120, clientY: 400 });
assert('touching a playable hand card tracks the gesture',
    system.touchDrag !== null && (documentListeners['touchmove'] ?? []).length === 1);
const creep = documentTouch('touchmove', { identifier: 7, clientX: 123, clientY: 397 });
assert('a small finger wiggle below the slop neither lifts nor prevents panning',
    !creep.prevented && !system.touchDrag.lifted);
const lift = documentTouch('touchmove', { identifier: 7, clientX: 122, clientY: 330 });
assert('moving up lifts the card into a drag that suppresses touch panning',
    lift.prevented && system.touchDrag.lifted && handA.classList.contains('dragging') &&
    system.draggedCard === handA && zoneHighlighted());
const liftedCarrier = cloneInBody();
const liftedClone = liftedCarrier.querySelector('.cardContainer');
assert('the lifted card rides a playingCards carrier so the clone keeps the card styling',
    Boolean(liftedCarrier) && liftedCarrier.classList.contains('playingCards') &&
    Boolean(liftedClone));
assert('the lifted card shows a clone that follows the finger without the dimmed dragging state',
    liftedClone.classList.contains('cardContainer') &&
    !liftedClone.classList.contains('dragging'));
documentTouch('touchmove', { identifier: 7, clientX: 300, clientY: 200 });
pointElement = zoneFor(2);
const overLane = documentTouch('touchmove', { identifier: 7, clientX: 305, clientY: 205 });
assert('moving over a lane lights up that lane drop zone only',
    overLane.prevented && zoneFor(2).classList.contains('drop-zone-active') &&
    !zoneFor(1).classList.contains('drop-zone-active') &&
    cloneInBody().style.left === '185px');
const stageEnd = documentTouch('touchend', { identifier: 7, clientX: 305, clientY: 205 });
assert('releasing over a lane stages the play with the existing ghost and hologram state',
    stageEnd.prevented && handA.classList.contains('ghost') &&
    handA.getAttribute('draggable') === 'false' && handA.dataset.stagedLane === '2');
const stagedHologram = stagedHologramFor(301);
assert('the staged hologram lands face down in the target lane',
    Boolean(stagedHologram) && holoRows[1].children.includes(stagedHologram) &&
    stagedHologram.querySelector('.cardContainer').classList.contains('faceDown'));
assert('the staged play keeps the card-id keyed cookie shape',
    cookieWrites.length === 1 && cookieWrites[0].startsWith('301=') &&
    cookieWrites[0].endsWith(';path=/MMM/game/1/board/1/'));
const stagedPair = cookieWrites[0].split(';')[0];
const stagedPayload = JSON.parse(decodeURIComponent(stagedPair.split('=').slice(1).join('=')));
assert('the staged payload preserves lane, source and flip fields',
    stagedPayload.laneValue === '2' && stagedPayload.sourceLane === '0' &&
    stagedPayload.sourceOrdinal === '1' && stagedPayload.flipFaceUp === false);
assert('a finished drag clears every gesture trace',
    system.touchDrag === null && system.draggedCard === null &&
    !handA.classList.contains('dragging') && !cloneInBody() && !zoneHighlighted() &&
    !zoneFor(2).classList.contains('drop-zone-active') &&
    (documentListeners['touchmove'] ?? []).length === 0);
assert('staging consumed one play allowance',
    system.staged.plays === 1 && system.remainingAllowances().plays === 1);

nowMs += 1000;
pointElement = handList;
cardTouchStart(handB, { identifier: 8, clientX: 60, clientY: 380 });
documentTouch('touchmove', { identifier: 8, clientX: 62, clientY: 300 });
pointElement = handB;
const returnEnd = documentTouch('touchend', { identifier: 8, clientX: 61, clientY: 305 });
assert('dropping back on the hand zone suppresses the ghost click and stages nothing',
    returnEnd.prevented && cookieWrites.length === 1 && !handB.classList.contains('ghost'));
assert('dropping back on the hand follows the existing hand card selection interaction',
    system.keyboardSelection.selectedCard === handB &&
    system.keyboardSelection.mouseSelecting === true &&
    fakeDocument.getElementById('mousePreviewCursor') !== null &&
    (documentListeners['touchmove'] ?? []).length === 0);

nowMs += 1000;
system.turnAllowances.played = 2;
cardTouchStart(handC, { identifier: 9, clientX: 40, clientY: 380 });
documentTouch('touchmove', { identifier: 9, clientX: 40, clientY: 300 });
documentTouch('touchend', { identifier: 9, clientX: 40, clientY: 300 });
assert('an exhausted play allowance never starts a touch drag nor stages a play',
    system.touchDrag === null && (documentListeners['touchmove'] ?? []).length === 0 &&
    cookieWrites.length === 1 && !handC.classList.contains('ghost'));

nowMs += 1000;
system.turnAllowances.played = 0;
cardTouchStart(handC, { identifier: 10, clientX: 40, clientY: 380 });
documentTouch('touchmove', { identifier: 10, clientX: 42, clientY: 300 });
const turnPhaseEl = new FakeElement('div');
turnPhaseEl.setAttribute('id', 'turnPhase');
turnPhaseEl.setAttribute('data-phase', 'enemy');
turnPhaseEl.dataset.phase = 'enemy';
body.appendChild(turnPhaseEl);
pointElement = zoneFor(4);
const enemyEnd = documentTouch('touchend', { identifier: 10, clientX: 350, clientY: 150 });
assert('a lane drop during the enemy phase stages nothing and clears the gesture',
    enemyEnd.prevented && cookieWrites.length === 1 &&
    !handC.classList.contains('ghost') && !handC.classList.contains('dragging') &&
    system.touchDrag === null && !cloneInBody());
turnPhaseEl.remove();

nowMs += 1000;
cardTouchStart(handC, { identifier: 11, clientX: 40, clientY: 380 });
documentTouch('touchmove', { identifier: 11, clientX: 42, clientY: 300 });
documentTouch('touchcancel', { identifier: 11, clientX: 44, clientY: 290 });
assert('a cancelled gesture cleans up styling and listeners without staging',
    system.touchDrag === null && !handC.classList.contains('dragging') &&
    !cloneInBody() && !zoneHighlighted() &&
    (documentListeners['touchmove'] ?? []).length === 0 &&
    cookieWrites.length === 1);

nowMs += 1000;
cardTouchStart(handC, { identifier: 12, clientX: 40, clientY: 380 });
const swipe = documentTouch('touchmove', { identifier: 12, clientX: 140, clientY: 379 });
documentTouch('touchend', { identifier: 12, clientX: 150, clientY: 379 });
assert('a sideways swipe releases the card so the hand keeps its native scrolling',
    !swipe.prevented && system.touchDrag === null &&
    !handC.classList.contains('dragging') &&
    (documentListeners['touchmove'] ?? []).length === 0 &&
    cookieWrites.length === 1);

nowMs += 1000;
cardTouchStart(handC, { identifier: 13, clientX: 40, clientY: 380 });
const tapEnd = documentTouch('touchend', { identifier: 13, clientX: 40, clientY: 380 });
assert('a plain tap keeps the default click path so the existing selection flow still runs',
    !tapEnd.prevented && system.touchDrag === null);
const clickEvent = {
    button: 0,
    target: handC,
    clientX: 40,
    clientY: 380,
    preventDefault() {},
};
(documentListeners['click'] ?? []).forEach((handler) => handler(clickEvent));
assert('the tap-then-click interaction selects the hand card exactly as on desktop',
    system.keyboardSelection.selectedCard === handC &&
    system.keyboardSelection.mouseSelecting === true);

nowMs += 1000;
cardTouchStart(handC, { identifier: 14, clientX: 40, clientY: 380 });
documentTouch('touchmove', { identifier: 14, clientX: 42, clientY: 300 });
(windowListeners['pagehide'] ?? []).forEach((handler) => handler());
assert('hiding the page mid-drag clears the gesture completely',
    system.touchDrag === null && !handC.classList.contains('dragging') &&
    !cloneInBody() && !zoneHighlighted() && !zoneFor(4).classList.contains('drop-zone-active') &&
    (documentListeners['touchmove'] ?? []).length === 0 &&
    cookieWrites.length === 1);

console.log('touch drag staging ok');
""".replace('__DRAG_JS__', repr(drag_js))

        try:
            node_binary = subprocess.run(
                ['node', '--version'],
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            self.skipTest('node binary unavailable; skipping touch drag staging DOM test')
        if node_binary.returncode != 0:
            self.skipTest('node binary unavailable; skipping touch drag staging DOM test')

        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as handle:
            handle.write(harness)
            temp_path = handle.name
        try:
            completed = subprocess.run(
                ['node', temp_path],
                capture_output=True,
                text=True,
                check=False,
            )
        finally:
            os.unlink(temp_path)
        if completed.returncode != 0:
            self.fail(
                'touch drag staging harness failed:\n'
                f'stdout={completed.stdout}\nstderr={completed.stderr}'
            )
        self.assertIn('touch drag staging ok', completed.stdout)

    def test_click_staged_hand_play_is_immediate_ghost_below_remaining_hand_via_dom(self):
        """Staging a hand play ghosts the card before any POST or reload.

        Click a hand card, then click a lane drop zone, and verify the
        source card is a ghost with the play cookie written before the
        turn is submitted, and that the real stylesheets keep the ghost
        dimmed and below every unplayed hand card, including while the
        hover, arrow and focus states are active on it.
        """
        static_dir = os.path.join(os.path.dirname(__file__), '..', 'var', 'www', 'static')
        with open(os.path.join(static_dir, 'cardDragDrop.js')) as js_file:
            drag_js = js_file.read()
        with open(os.path.join(static_dir, 'cardDragDrop.css')) as css_file:
            drag_css = css_file.read()
        with open(os.path.join(static_dir, 'cards.css')) as css_file:
            cards_css = css_file.read()

        harness = FAKE_ELEMENT_DATASET_CORE + CSS_CASCADE_ENGINE_JS + r"""
const documentListeners = {};
const windowListeners = {};
const holdTimers = [];
let nextTimerId = 1;

const body = new FakeElement('body');
const playerScreen = new FakeElement('div', 'playerScreen playingCards');
body.appendChild(playerScreen);
const matTable = new FakeElement('ul', 'basic-mat table');
playerScreen.appendChild(matTable);
const playerBoard = new FakeElement('div', 'playerBoard');
matTable.appendChild(playerBoard);

const lanesEl = new FakeElement('ul', 'lanes');
playerBoard.appendChild(lanesEl);
const holoRows = [];
['Intelligence', 'Speed', 'Visciousness', 'Resolve'].forEach((laneName) => {
    const lane = new FakeElement('li', `lane ${laneName}`);
    lane.classList[1] = laneName;
    lanesEl.appendChild(lane);
    const holoRow = new FakeElement('ul', 'hologramRow');
    lane.appendChild(holoRow);
    holoRows.push(holoRow);
});

const deckHand = new FakeElement('div', 'deckHand handContainer');
matTable.appendChild(deckHand);
const handScroll = new FakeElement('div', 'hand-scroll');
deckHand.appendChild(handScroll);
const handList = new FakeElement('ul', 'hand hand-fan');
handScroll.appendChild(handList);

const makeHandCard = (cardId, cardLane, sourceOrdinal) => {
    const card = new FakeElement('li', 'cardContainer');
    card.setAttribute('tabindex', '0');
    card.setAttribute('draggable', 'true');
    card.dataset.cardLane = String(cardLane);
    card.dataset.sourceLane = '0';
    card.dataset.sourceOrdinal = String(sourceOrdinal);
    const cardFace = new FakeElement('div', 'card smallCard');
    card.appendChild(cardFace);
    const input = new FakeElement('input');
    input.setAttribute('type', 'hidden');
    input.setAttribute('name', 'card_id');
    input.setAttribute('value', String(cardId));
    card.appendChild(input);
    handList.appendChild(card);
    return card;
};
const handA = makeHandCard(201, 2, 1);
const handB = makeHandCard(202, 1, 2);
const handC = makeHandCard(203, 4, 3);

const endTurnForm = new FakeElement('form', 'cardActionForm end-turn');
playerScreen.appendChild(endTurnForm);
const endTurnButton = new FakeElement('button', 'end-turn');
endTurnForm.appendChild(endTurnButton);
const focusedHandCardInput = new FakeElement('input');
focusedHandCardInput.setAttribute('type', 'hidden');
focusedHandCardInput.setAttribute('name', 'focused_hand_card');
focusedHandCardInput.setAttribute('value', '1');
endTurnForm.appendChild(focusedHandCardInput);

let endTurnSubmissions = 0;
let endTurnClicks = 0;
endTurnForm.requestSubmit = () => { endTurnSubmissions += 1; };
endTurnButton.click = () => { endTurnClicks += 1; };

const turnLimits = new FakeElement('div');
turnLimits.id = 'turnLimits';
turnLimits.dataset = {
    intCount: '2', spdCount: '0', tactics: '0',
    drawn: '0', played: '0', flipped: '0',
    focusedHandCard: '1',
    drawBlockedTitle: 'draw blocked',
    playBlockedTitle: 'play blocked',
    flipBlockedTitle: 'flip blocked',
};

const fakeDocument = {
    documentElement: { contains: () => true },
    querySelector(selector) { return body.querySelector(selector); },
    querySelectorAll(selector) { return body.querySelectorAll(selector); },
    getElementById(id) {
        if (id === 'turnLimits') return turnLimits;
        for (const el of descendantsInOrder(body)) {
            if (el.id === id) return el;
        }
        return null;
    },
    createElement: (tag) => new FakeElement(tag),
    createElementNS: () => new FakeElement('svg'),
    addEventListener(event, handler) {
        (documentListeners[event] ??= []).push(handler);
    },
    removeEventListener(event, handler) {
        documentListeners[event] = (documentListeners[event] ?? []).filter((h) => h !== handler);
    },
    hidden: false,
    visibilityState: 'visible',
    body,
    activeElement: null,
};

const cookieWrites = [];
Object.defineProperty(fakeDocument, 'cookie', {
    set(value) { cookieWrites.push(value); },
    get() { return cookieWrites.join('; '); },
});

for (const el of [body, playerScreen, endTurnForm, endTurnButton, handA, handB, handC]) {
    el.focus = () => { fakeDocument.activeElement = el; };
    el.blur = () => { if (fakeDocument.activeElement === el) fakeDocument.activeElement = body; };
}

global.document = fakeDocument;
global.window = {
    addEventListener(event, handler) {
        (windowListeners[event] ??= []).push(handler);
    },
    removeEventListener(event, handler) {
        windowListeners[event] = (windowListeners[event] ?? []).filter((h) => h !== handler);
    },
    cardDragDrop: null,
    location: { pathname: '/MMM/game/1/board/1/action/' },
    setTimeout(callback) {
        const id = nextTimerId++;
        holdTimers.push({ id, callback });
        return id;
    },
    clearTimeout(id) {
        const index = holdTimers.findIndex((task) => task.id === id);
        if (index !== -1) holdTimers.splice(index, 1);
    },
};
global.CSS = { escape: (value) => String(value) };
global.getComputedStyle = () => ({ getPropertyValue: () => '1' });
global.Element = function Element() {};
global.MutationObserver = function (handler) {
    this.observe = () => {};
    this.disconnect = () => {};
};

const dragCode = __DRAG_JS__;
eval(dragCode);
(documentListeners['DOMContentLoaded'] || []).forEach((entry) => entry());
const system = global.window.cardDragDrop;
if (!system) throw new Error('cardDragDrop not instantiated');

const zoneFor = (laneValue) => fakeDocument.getElementById(`drop-zone-${laneValue}`);
const fireZone = (zone, type, event = {}) => {
    (zone.eventHandlers[type] ?? []).forEach((handler) => handler({ target: zone, ...event }));
};
const fireDocumentClick = (target) => {
    (documentListeners['click'] ?? []).forEach((handler) => handler({
        type: 'click', button: 0, target, clientX: 5, clientY: 5,
    }));
};
const assert = (label, condition) => {
    if (!condition) throw new Error('FAILED: ' + label);
    console.log('ok: ' + label);
};

fakeDocument.activeElement = body;
fireDocumentClick(handA);
assert('clicking a playable hand card starts the mouse selection',
    system.keyboardSelection.selectedCard === handA &&
    system.keyboardSelection.mouseSelecting === true);
assert('the selection click alone neither stages nor submits anything',
    cookieWrites.length === 0 && !handA.classList.contains('ghost') &&
    endTurnSubmissions === 0 && endTurnClicks === 0);

fireZone(zoneFor(2), 'mouseenter');
fireZone(zoneFor(2), 'click', { currentTarget: zoneFor(2), preventDefault() {}, stopPropagation() {} });
assert('clicking the lane stages the play with the ghost state before any submit',
    handA.classList.contains('ghost') &&
    handA.getAttribute('draggable') === 'false' &&
    handA.dataset.stagedLane === '2' &&
    !handA.classList.contains('loading'));
const stagedHologram = holoRows[1].children[0];
assert('the staged hologram lands face down in the target lane row',
    Boolean(stagedHologram) && holoRows[0].children.length === 0 &&
    stagedHologram.dataset.stagedForCardId === '201' &&
    stagedHologram.querySelector('.cardContainer').classList.contains('faceDown'));
assert('the staged play keeps the card-id keyed cookie shape',
    cookieWrites.length === 1 && cookieWrites[0].startsWith('201=') &&
    cookieWrites[0].endsWith(';path=/MMM/game/1/board/1/'));
const stagedPayload = JSON.parse(
    decodeURIComponent(cookieWrites[0].split(';')[0].split('=').slice(1).join('=')),
);
assert('the staged payload preserves lane, source and flip fields',
    stagedPayload.laneValue === '2' && stagedPayload.sourceLane === '0' &&
    stagedPayload.sourceOrdinal === '0' && stagedPayload.flipFaceUp === false);
assert('staging consumed one play allowance without submitting the turn',
    system.staged.plays === 1 && system.remainingAllowances().plays === 1 &&
    endTurnSubmissions === 0 && endTurnClicks === 0);
assert('the remaining hand cards keep their playable state',
    !handB.classList.contains('ghost') && !handC.classList.contains('ghost') &&
    handB.getAttribute('draggable') === 'true' &&
    handC.getAttribute('draggable') === 'true');

(handA.eventHandlers['mouseenter'] ?? []).forEach((handler) => handler({}));
assert('hovering the staged ghost still raises the arrow hover state',
    handA.classList.contains('hover') && stagedHologram.classList.contains('hover'));
handA.classList.add('card-hover');

collectCssRules(__CARDS_CSS__, 0);
collectCssRules(__DRAG_CSS__, 1);

handA.classList.remove('hover', 'card-hover');
const ghostStates = [
    { label: 'at rest after staging', classes: [], focusWithin: false },
    { label: 'while the cooldown hover is active', classes: ['card-hover'], focusWithin: false },
    { label: 'while the staged-play arrow is active', classes: ['hover'], focusWithin: false },
    { label: 'while hovered and focused', classes: ['card-hover'], focusWithin: true },
    { label: 'while focused for its flip', classes: [], focusWithin: true },
];
for (const state of ghostStates) {
    state.classes.forEach((cls) => handA.classList.add(cls));
    const opacity = effectiveProperty(handA, state, 'opacity');
    const filter = effectiveProperty(handA, state, 'filter');
    const zIndex = effectiveProperty(handA, state, 'z-index');
    state.classes.forEach((cls) => handA.classList.remove(cls));
    assert(`the staged hand ghost stays dimmed and below the hand ${state.label}`,
        opacity === '0.4' && filter === 'grayscale(0.3)' && zIndex === '0');
}

assert('an unplayed hand card keeps its normal hand stack position',
    effectiveProperty(handB, {}, 'opacity') === null &&
    effectiveProperty(handB, {}, 'z-index') === '1');
handB.classList.add('card-hover');
assert('an unplayed hand card still rises over the hand when hovered',
    effectiveProperty(handB, {}, 'opacity') === '1' &&
    effectiveProperty(handB, {}, 'z-index') === '1000');
handB.classList.remove('card-hover');
assert('the staged ghost renders below every unplayed hand card',
    Number(effectiveProperty(handA, {}, 'z-index')) <
    Number(effectiveProperty(handB, {}, 'z-index')));

console.log('staged hand ghost timing ok');
""".replace('__DRAG_JS__', repr(drag_js)).replace('__CARDS_CSS__', repr(cards_css)).replace('__DRAG_CSS__', repr(drag_css))

        self.assertIn(
            'staged hand ghost timing ok',
            _run_node_harness(harness, 'staged hand ghost timing DOM test'),
        )

    def test_focused_board_card_paints_above_every_region_via_dom(self):
        """Keyboard focus keeps the focused board card above every other card.

        User story: tab through the hand, the player field and an enemy field
        card and check the composed paint order against the real stylesheets.
        The focused card must rise above overlapping cards in its own row,
        above the cards of the other board regions, and above hover or
        blocked states on any other card, while the enemy region stays below
        the player's fixed board at rest and the zoom stage keeps displaying
        its clone above everything. On the zoomed screen the focused field
        card itself rests in place — its zoom stage is the focus response.
        """
        static_dir = os.path.join(os.path.dirname(__file__), '..', 'var', 'www', 'static')
        with open(os.path.join(static_dir, 'cards.css')) as css_file:
            cards_css = css_file.read()
        with open(os.path.join(static_dir, 'cardDragDrop.css')) as css_file:
            drag_css = css_file.read()
        with open(os.path.join(static_dir, 'cardZoom.css')) as css_file:
            zoom_css = css_file.read()

        harness = FAKE_ELEMENT_DATASET_CORE + CSS_CASCADE_ENGINE_JS + r"""
const focusLayerMatch = __CARDS_CSS__.match(/--card-focus-z-index:\s*([0-9]+)/);
if (!focusLayerMatch) throw new Error('FAILED: cards.css must define --card-focus-z-index');
const focusLayer = Number(focusLayerMatch[1]);
const resolveFocusLayer = (cssText) => cssText.replace(/var\(--card-focus-z-index\)/g, String(focusLayer));
collectCssRules(resolveFocusLayer(__CARDS_CSS__), 0);
collectCssRules(resolveFocusLayer(__DRAG_CSS__), 1);
collectCssRules(__ZOOM_CSS__, 2);

const assert = (label, condition) => {
    if (!condition) throw new Error('FAILED: ' + label);
    console.log('ok: ' + label);
};

assert('the focus layer rises above every hover layer and stays below the zoom stage',
    focusLayer > 1000 && focusLayer < 2000);

const body = new FakeElement('body');
const playerScreen = new FakeElement('div', 'playerScreen playingCards rotateHand zoomCards');
body.appendChild(playerScreen);

const enemyBoards = new FakeElement('ul', 'enemyBoards basic-mat table');
playerScreen.appendChild(enemyBoards);
const enemyBoard = new FakeElement('li', 'enemyBoard');
enemyBoards.appendChild(enemyBoard);
const enemyLanes = new FakeElement('ul', 'lanes');
enemyBoard.appendChild(enemyLanes);
const enemyLane = new FakeElement('li', 'lane Resolve');
enemyLanes.appendChild(enemyLane);
const enemyRow = new FakeElement('ul', 'cardRow');
enemyRow.setAttribute('title', 'cards');
enemyLane.appendChild(enemyRow);

const matTable = new FakeElement('ul', 'basic-mat table');
playerScreen.appendChild(matTable);
const playerBoard = new FakeElement('li', 'playerBoard');
matTable.appendChild(playerBoard);
const lanes = new FakeElement('ul', 'lanes');
playerBoard.appendChild(lanes);
const lane = new FakeElement('li', 'lane Resolve');
lanes.appendChild(lane);
const hologramRow = new FakeElement('ul', 'hologramRow');
lane.appendChild(hologramRow);
const hologram = new FakeElement('div', 'hologram');
hologramRow.appendChild(hologram);
const playerRow = new FakeElement('ul', 'cardRow');
playerRow.setAttribute('title', 'cards');
lane.appendChild(playerRow);
const deckHand = new FakeElement('div', 'deckHand handContainer');
matTable.appendChild(deckHand);
const handScroll = new FakeElement('div', 'hand-scroll');
deckHand.appendChild(handScroll);
const handList = new FakeElement('ul', 'hand hand-fan');
handScroll.appendChild(handList);
const zoomStage = new FakeElement('div', 'cardZoomStage');
playerScreen.appendChild(zoomStage);

const makeCard = (parent, extraClasses = '') => {
    const card = new FakeElement('li', ('cardContainer ' + extraClasses).trim());
    parent.appendChild(card);
    return card;
};

const enemyA = makeCard(enemyRow);
const enemyB = makeCard(enemyRow);
const enemyC = makeCard(enemyRow);
const holoCard = makeCard(hologram);
holoCard.setAttribute('tabindex', '0');
const fieldA = makeCard(playerRow);
const fieldB = makeCard(playerRow, 'faceDown blocked');
fieldB.setAttribute('tabindex', '0');
const fieldC = makeCard(playerRow);
const handA = makeCard(handList);
handA.setAttribute('tabindex', '0');
const handB = makeCard(handList);
const handC = makeCard(handList, 'blocked');
const zoomedClone = makeCard(zoomStage);

const orderedNodes = [body, ...descendantsInOrder(body)];
const orderOf = (el) => orderedNodes.indexOf(el);

const zIndexOf = (el, states) => {
    const value = effectiveProperty(el, states, 'z-index');
    if (value === null) return null;
    const parsed = Number(value);
    if (!Number.isFinite(parsed)) throw new Error('FAILED: unresolvable z-index ' + value);
    return parsed;
};

const isStackingContext = (el, states) => {
    if (!el.parentNode) return true;
    const position = effectiveProperty(el, states, 'position');
    if (position === 'fixed' || position === 'sticky') return true;
    const zIndex = zIndexOf(el, states);
    if (zIndex !== null && (position === 'absolute' || position === 'relative')) return true;
    const parentDisplay = el.parentNode
        ? String(effectiveProperty(el.parentNode, states, 'display') || '') : '';
    if (zIndex !== null && /flex|grid/.test(parentDisplay)) return true;
    const opacityValue = effectiveProperty(el, states, 'opacity');
    const opacity = opacityValue === null ? 1 : Number(opacityValue);
    if (Number.isFinite(opacity) && opacity < 1) return true;
    return false;
};

const stackingChain = (el, states) => {
    const chain = [];
    let participant = el;
    while (participant && participant.parentNode) {
        let boundary = participant.parentNode;
        while (boundary && !isStackingContext(boundary, states)) boundary = boundary.parentNode;
        const position = effectiveProperty(participant, states, 'position');
        chain.unshift({
            node: participant,
            context: boundary,
            z: zIndexOf(participant, states),
            positioned: position !== null,
            order: orderOf(participant),
        });
        participant = boundary;
    }
    return chain;
};

const levelOf = (entry) => (entry.positioned || entry.z !== null) ? (entry.z ?? 0) : -1;

const paintsAbove = (upper, lower, states) => {
    const upperChain = stackingChain(upper, states);
    const lowerChain = stackingChain(lower, states);
    let step = 0;
    while (step < upperChain.length && step < lowerChain.length) {
        const upperEntry = upperChain[step];
        const lowerEntry = lowerChain[step];
        if (upperEntry.context !== lowerEntry.context) {
            throw new Error('FAILED: compared elements sit in different stacking trees');
        }
        if (upperEntry.node === lowerEntry.node) {
            step += 1;
            continue;
        }
        const upperLevel = levelOf(upperEntry);
        const lowerLevel = levelOf(lowerEntry);
        if (upperLevel !== lowerLevel) return upperLevel > lowerLevel;
        if (upperEntry.positioned !== lowerEntry.positioned) return upperEntry.positioned;
        return upperEntry.order > lowerEntry.order;
    }
    return step >= lowerChain.length && step < upperChain.length;
};

const rest = {};
const focusedHand = { focusElement: handA };
const focusedField = { focusElement: fieldA };
const focusedBlockedField = { focusElement: fieldB };
const focusedHologram = { focusElement: holoCard };
const focusedEnemy = { focusElement: enemyA };

assert("the player's fixed board region paints above the enemy region at rest",
    paintsAbove(handB, enemyB, rest) && paintsAbove(fieldC, enemyC, rest));
handB.classList.add('card-hover');
handC.classList.add('card-hover');
enemyB.classList.add('card-hover');
assert('a hovered enemy card stays inside its region below the player board',
    !paintsAbove(enemyB, handA, rest) && !paintsAbove(enemyB, fieldA, rest));
assert('unfocused row cards keep their positional stacking',
    paintsAbove(fieldC, fieldA, rest) && !paintsAbove(fieldA, fieldC, rest));

assert('a focused hand card paints above hovered and blocked hand neighbours',
    paintsAbove(handA, handB, focusedHand) && paintsAbove(handA, handC, focusedHand));
assert('a focused hand card paints above the player field row',
    paintsAbove(handA, fieldA, focusedHand) && paintsAbove(handA, fieldC, focusedHand));
assert('a focused hand card paints above every enemy field card',
    paintsAbove(handA, enemyA, focusedHand) && paintsAbove(handA, enemyB, focusedHand) &&
    paintsAbove(handA, enemyC, focusedHand));
assert('a focused hand card stays below the zoom stage clone',
    !paintsAbove(handA, zoomedClone, focusedHand) && paintsAbove(zoomedClone, handA, focusedHand));

fieldC.classList.add('card-hover');
assert('a focused field card paints above its hovered row neighbours and the hand',
    paintsAbove(fieldA, fieldC, focusedField) && paintsAbove(fieldA, handB, focusedField));
assert('a focused field card paints above the enemy boards',
    paintsAbove(fieldA, enemyA, focusedField) && paintsAbove(fieldA, enemyB, focusedField));
assert('the focused field card rests in place on the zoomed screen — its zoom stage is the focus response',
    !String(effectiveProperty(fieldA, focusedField, 'transform')).includes('- 1.5em'));

assert('a flip-blocked face-down field card focused by keyboard paints above hovered neighbours',
    paintsAbove(fieldB, fieldC, focusedBlockedField));
assert('the blocked focused field card keeps its resting position without the lift',
    !String(effectiveProperty(fieldB, focusedBlockedField, 'transform')).includes('- 1.5em'));

assert('a focused staged hologram paints above hovered field cards',
    paintsAbove(holoCard, fieldC, focusedHologram));

assert('a focused enemy field card paints above its own hovered row neighbours',
    paintsAbove(enemyA, enemyB, focusedEnemy) && paintsAbove(enemyA, enemyC, focusedEnemy));
assert('a focused enemy field card paints above the whole player board and hand',
    paintsAbove(enemyA, fieldA, focusedEnemy) && paintsAbove(enemyA, fieldC, focusedEnemy) &&
    paintsAbove(enemyA, handA, focusedEnemy) && paintsAbove(enemyA, handB, focusedEnemy));
assert('the zoom stage clone still paints above a focused enemy card',
    paintsAbove(zoomedClone, enemyA, focusedEnemy) && !paintsAbove(enemyA, zoomedClone, focusedEnemy));

console.log('focused board card stacking ok');
""".replace('__CARDS_CSS__', repr(cards_css)).replace('__DRAG_CSS__', repr(drag_css)).replace('__ZOOM_CSS__', repr(zoom_css))

        self.assertIn(
            'focused board card stacking ok',
            _run_node_harness(harness, 'focused board card stacking DOM test'),
        )

    def test_end_turn_hold_keeps_existing_form_hook(self):
        self.client.post(reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id]))
        response = self.client.get(reverse("MMM:viewBoard", args=[self.game.id, self.human.id]))

        self.assertContains(response, 'class="end-turn"')
        self.assertContains(response, 'name="action" value="end_turn"')
        self.assertContains(response, 'class="cardActionForm"')

    def test_focused_end_turn_button_activation_keeps_native_submit_button(self):
        self.client.post(reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id]))
        response = self.client.get(reverse("MMM:viewBoard", args=[self.game.id, self.human.id]))

        self.assertContains(response, '<button type="submit" class="end-turn" title="End turn"')
        self.assertContains(response, 'autofocus')

    def test_enter_and_space_on_focused_end_turn_button_start_the_loading_hold_via_dom(self):
        import os
        import subprocess
        import tempfile

        static_dir = os.path.join(os.path.dirname(__file__), '..', 'var', 'www', 'static')
        with open(os.path.join(static_dir, 'cardDragDrop.js')) as js_file:
            drag_js = js_file.read()

        harness = r"""
const matchPart = (el, part) => {
    if (!el || !el.tagName) return false;
    const tagMatch = part.match(/^[a-zA-Z][\w-]*/);
    if (tagMatch && el.tagName.toLowerCase() !== tagMatch[0].toLowerCase()) return false;
    const idMatch = part.match(/#([\w-]+)/);
    if (idMatch && (el.id || '') !== idMatch[1]) return false;
    for (const cls of part.match(/\.([\w-]+)/g) || []) {
        if (!el.classList || !el.classList.contains(cls.slice(1))) return false;
    }
    const attrRe = /\[([\w-]+)(?:="([^"]*)")?\]/g;
    let match;
    while ((match = attrRe.exec(part))) {
        const value = el.getAttribute ? el.getAttribute(match[1]) : null;
        if (match[2] === undefined) {
            if (value === null) return false;
        } else if (String(value) !== match[2]) return false;
    }
    const notRe = /:not\(\.([\w-]+)\)/g;
    while ((match = notRe.exec(part))) {
        if (el.classList && el.classList.contains(match[1])) return false;
    }
    if (part.replace(/:not\([^)]*\)/g, '').includes(':')) return false;
    return true;
};

const matchChainFrom = (el, tokens) => {
    const last = tokens[tokens.length - 1];
    if (!matchPart(el, last.part)) return false;
    if (tokens.length === 1) return true;
    const rest = tokens.slice(0, -1);
    if (last.combinator === '>') {
        return Boolean(el.parentNode) && matchChainFrom(el.parentNode, rest);
    }
    let node = el.parentNode;
    while (node) {
        if (matchChainFrom(node, rest)) return true;
        node = node.parentNode;
    }
    return false;
};

const tokenizeChain = (chain) => {
    const tokens = [];
    const re = /(\s*>\s*|\s+)?([^>\s]+)/g;
    let match;
    while ((match = re.exec(chain)) !== null) {
        let combinator = null;
        if (match[1] && match[1].includes('>')) combinator = '>';
        else if (match[1] && match[1].trim() !== '') combinator = ' ';
        tokens.push({ part: match[2], combinator });
    }
    if (tokens.length > 0 && tokens[0].part === ':scope') {
        const [head, ...rest] = tokens;
        rest[0].combinator = '>';
        return rest;
    }
    return tokens;
};

const descendantsInOrder = (root) => {
    const result = [];
    const stack = [...root.children];
    while (stack.length) {
        const node = stack.shift();
        result.push(node);
        stack.unshift(...node.children);
    }
    return result;
};

class FakeElement {
    constructor(tag, className = '') {
        this.tagName = String(tag).toUpperCase();
        this.classes = new Set(String(className).split(/\s+/).filter(Boolean));
        this.attributes = new Map();
        this.dataset = {};
        this.children = [];
        this.parentNode = null;
        this.removed = false;
        this.id = '';
        this.title = '';
        this.eventHandlers = {};
        this.classList = {
            add: (...names) => names.forEach((name) => this.classes.add(name)),
            remove: (...names) => names.forEach((name) => this.classes.delete(name)),
            contains: (name) => this.classes.has(name),
            toggle: (name) => {
                if (this.classes.has(name)) this.classes.delete(name);
                else this.classes.add(name);
            },
        };
        this.style = {
            setProperty: () => {},
            getPropertyValue: () => '',
            getPropertyPriority: () => '',
            removeProperty: () => {},
        };
        this.getBoundingClientRect = () => ({ left: 0, top: 0, width: 10, height: 10 });
    }

    matches(selector) {
        return String(selector).split(',').some((part) => part.trim() &&
            matchChainFrom(this, tokenizeChain(part.trim())));
    }

    closest(selector) {
        let node = this;
        while (node) {
            if (node.matches(selector)) return node;
            node = node.parentNode;
        }
        return null;
    }

    querySelector(selector) {
        return this.querySelectorAll(selector)[0] ?? null;
    }

    querySelectorAll(selector) {
        const alternatives = String(selector).split(',').map(
            (part) => tokenizeChain(part.trim()),
        );
        return descendantsInOrder(this).filter((candidate) =>
            alternatives.some((tokens) => matchChainFrom(candidate, tokens)));
    }

    appendChild(child) {
        this.children.push(child);
        child.parentNode = this;
        return child;
    }

    insertBefore(newNode, reference) {
        let index = reference ? this.children.indexOf(reference) : this.children.length;
        if (index === -1) index = this.children.length;
        this.children.splice(index, 0, newNode);
        newNode.parentNode = this;
        return newNode;
    }

    get firstChild() {
        return this.children[0] ?? null;
    }

    contains(other) {
        let node = other;
        while (node) {
            if (node === this) return true;
            node = node.parentNode;
        }
        return false;
    }

    remove() {
        if (this.parentNode) {
            const index = this.parentNode.children.indexOf(this);
            if (index !== -1) this.parentNode.children.splice(index, 1);
        }
        this.parentNode = null;
        this.removed = true;
    }

    cloneNode(deep) {
        const clone = new FakeElement(this.tagName, [...this.classes].join(' '));
        this.attributes.forEach((value, name) => clone.setAttribute(name, value));
        if (this.id) clone.id = this.id;
        Object.assign(clone.dataset, this.dataset);
        if (deep) this.children.forEach((child) => clone.appendChild(child.cloneNode(true)));
        return clone;
    }

    setAttribute(name, value) {
        this.attributes.set(name, String(value));
        if (name === 'id') this.id = String(value);
        if (/^[a-zA-Z][\w-]*$/.test(name)) this[name] = String(value);
        if (name === 'hidden') this.hidden = true;
    }

    getAttribute(name) {
        return this.attributes.has(name) ? this.attributes.get(name) : null;
    }

    removeAttribute(name) {
        this.attributes.delete(name);
    }

    hasAttribute(name) {
        return this.attributes.has(name);
    }

    addEventListener(name, handler) {
        (this.eventHandlers[name] ??= []).push(handler);
    }

    removeEventListener(name, handler) {
        this.eventHandlers[name] = (this.eventHandlers[name] ?? []).filter((h) => h !== handler);
    }
}

const documentListeners = {};
const body = new FakeElement('body');
const playerScreen = new FakeElement('div', 'playerScreen');
body.appendChild(playerScreen);
const matTable = new FakeElement('ul', 'basic-mat table');
playerScreen.appendChild(matTable);
const playerBoard = new FakeElement('div', 'playerBoard');
matTable.appendChild(playerBoard);

const lanesEl = new FakeElement('ul', 'lanes');
playerBoard.appendChild(lanesEl);
const holoRows = [];
 ['', '', '', ''].forEach((unused, laneIndex) => {
    const lane = new FakeElement('li', 'lane');
    lane.classList.add(['Intelligence', 'Speed', 'Visciousness', 'Resolve'][laneIndex]);
    lanesEl.appendChild(lane);
    const holoRow = new FakeElement('ul', 'hologramRow');
    lane.appendChild(holoRow);
    holoRows.push(holoRow);
});

const deckHand = new FakeElement('div', 'deckHand handContainer');
matTable.appendChild(deckHand);
const handScroll = new FakeElement('div', 'hand-scroll');
deckHand.appendChild(handScroll);
const handList = new FakeElement('ul', 'hand');
handScroll.appendChild(handList);

const makeHandCard = (cardId, cardLane, sourceOrdinal) => {
    const card = new FakeElement('li', 'cardContainer');
    card.setAttribute('tabindex', '0');
    card.setAttribute('draggable', 'true');
    card.dataset.cardLane = String(cardLane);
    card.dataset.sourceLane = '0';
    card.dataset.sourceOrdinal = String(sourceOrdinal);
    const input = new FakeElement('input');
    input.setAttribute('type', 'hidden');
    input.setAttribute('name', 'card_id');
    input.setAttribute('value', String(cardId));
    card.appendChild(input);
    handList.appendChild(card);
    return card;
};
const handA = makeHandCard(301, 1, 1);
const handB = makeHandCard(302, 3, 2);
const handC = makeHandCard(303, 2, 3);
const handCards = [handA, handB, handC];

const endTurnForm = new FakeElement('form', 'cardActionForm');
playerScreen.appendChild(endTurnForm);
const endTurnButton = new FakeElement('button', 'end-turn');
endTurnForm.appendChild(endTurnButton);
const focusedHandCardInput = new FakeElement('input');
focusedHandCardInput.setAttribute('type', 'hidden');
focusedHandCardInput.setAttribute('name', 'focused_hand_card');
focusedHandCardInput.setAttribute('value', '1');
endTurnForm.appendChild(focusedHandCardInput);

const fakeDocument = {
    documentElement: { contains: () => true },
    querySelector(selector) {
        return body.querySelector(selector);
    },
    querySelectorAll(selector) {
        return body.querySelectorAll(selector);
    },
    getElementById(id) {
        for (const el of descendantsInOrder(body)) {
            if (el.id === id) return el;
        }
        return null;
    },
    createElement: (tag) => new FakeElement(tag),
    createElementNS: () => new FakeElement('svg'),
    addEventListener(event, handler) {
        (documentListeners[event] ??= []).push(handler);
    },
    removeEventListener(event, handler) {
        documentListeners[event] = (documentListeners[event] ?? []).filter((h) => h !== handler);
    },
    hidden: false,
    visibilityState: 'visible',
    body,
    activeElement: null,
};
const turnLimits = new FakeElement('div');
turnLimits.id = 'turnLimits';
turnLimits.dataset = {
    intCount: '2', spdCount: '0', tactics: '0',
    drawn: '0', played: '0', flipped: '0',
    focusedHandCard: '1',
    drawBlockedTitle: 'draw blocked',
    playBlockedTitle: 'play blocked',
    flipBlockedTitle: 'flip blocked',
};
fakeDocument.getElementById = (id) => {
    if (id === 'turnLimits') return turnLimits;
    for (const el of descendantsInOrder(body)) {
        if (el.id === id) return el;
    }
    return null;
};

const cookieWrites = [];
Object.defineProperty(fakeDocument, 'cookie', {
    set(value) { cookieWrites.push(value); },
    get() { return cookieWrites.join('; '); },
});

for (const el of [body, playerScreen, playerBoard, endTurnForm, endTurnButton, ...handCards, ...holoRows]) {
    el.focus = () => { fakeDocument.activeElement = el; };
    el.blur = () => { if (fakeDocument.activeElement === el) fakeDocument.activeElement = body; };
}

global.document = fakeDocument;
const holdTimers = [];
let nextTimerId = 1;
global.window = {
    addEventListener() {},
    removeEventListener() {},
    cardDragDrop: null,
    location: { pathname: '/MMM/game/1/board/1/action/' },
    setTimeout(callback) {
        const id = nextTimerId++;
        holdTimers.push({ id, callback });
        return id;
    },
    clearTimeout(id) {
        const index = holdTimers.findIndex((task) => task.id === id);
        if (index !== -1) holdTimers.splice(index, 1);
    },
};
global.CSS = { escape: (value) => String(value) };
global.Element = function Element() {};
global.MutationObserver = function (handler) {
    this.observe = () => {};
    this.disconnect = () => {};
};

const endTurnSubmits = { count: 0 };
endTurnButton.click = () => { endTurnSubmits.count += 1; };

const dragCode = __DRAG_JS__;
eval(dragCode);

(documentListeners['DOMContentLoaded'] || []).forEach((entry) => entry());
const system = global.window.cardDragDrop;
if (!system) throw new Error('cardDragDrop not instantiated');

const keyboardHandlers = documentListeners['keydown'] ?? [];
const keyupHandlers = documentListeners['keyup'] ?? [];

const pressKey = (key, options = {}) => {
    let prevented = false;
    const event = {
        key,
        repeat: options.repeat ?? false,
        target: options.target ?? fakeDocument.activeElement,
        ctrlKey: false,
        altKey: false,
        metaKey: false,
        shiftKey: false,
        preventDefault() { prevented = true; },
    };
    keyboardHandlers.forEach((entry) => entry(event));
    return prevented;
};
const releaseKey = (key) => {
    let prevented = false;
    const event = {
        key,
        repeat: false,
        target: fakeDocument.activeElement,
        preventDefault() { prevented = true; },
    };
    keyupHandlers.forEach((entry) => entry(event));
    return prevented;
};
const assert = (label, condition) => {
    if (!condition) throw new Error('FAILED: ' + label);
    console.log('ok: ' + label);
};

const state = () => system.keyboardSelection;
const activeIs = (element) => fakeDocument.activeElement === element;
const holdLoading = () => endTurnButton.classList.contains('shortcut-hold-loading');
const submits = () => endTurnSubmits.count;
const queuedTimers = () => holdTimers.length;
const flushTimers = () => {
    for (const task of holdTimers.splice(0)) task.callback();
};

fakeDocument.activeElement = handA;

assert('Enter on the focused hand card keeps selecting the card',
    pressKey('Enter') && state().selectedCard === handA && activeIs(handA) &&
    submits() === 0 && !holdLoading());
pressKey('0');
assert('cancel clears that selection without touching the end turn hold',
    state().selectedCard === null && submits() === 0 && !holdLoading());

fakeDocument.activeElement = endTurnButton;

assert('Enter on the focused end turn button starts the loading hold instead of submitting',
    pressKey('Enter') && holdLoading() && endTurnButton.getAttribute('aria-busy') === 'true' &&
    submits() === 0);
assert('the held end turn keeps exactly one scheduled submit',
    queuedTimers() === 1);

assert('repeated Enter while the hold runs stays suppressed and schedules nothing more',
    pressKey('Enter', { repeat: true }) && submits() === 0 && queuedTimers() === 1);

flushTimers();
assert('the loading hold ends by submitting the end turn form exactly once',
    submits() === 1 && !holdLoading() && endTurnButton.getAttribute('aria-busy') === null);

assert('Enter after that submit is suppressed so the request stays single',
    pressKey('Enter') && submits() === 1 && queuedTimers() === 0);

assert('releasing the end turn key resets the protected hold',
    releaseKey('e') && holdLoading() === false && queuedTimers() === 0);

assert('Space on the focused end turn button starts the same loading hold',
    pressKey(' ') && holdLoading() && endTurnButton.getAttribute('aria-busy') === 'true' &&
    submits() === 1);
flushTimers();
assert('the Space hold also submits exactly once',
    submits() === 2 && !holdLoading());

assert('releasing the end turn key resets the protected hold', releaseKey('e'));

assert('the E end turn shortcut still starts its loading hold',
    pressKey('e') && holdLoading() && submits() === 2);
flushTimers();
assert('the E shortcut again submits exactly once',
    submits() === 3 && !holdLoading());
assert('releasing the end turn key resets the protected hold', releaseKey('e'));

const turnPhaseEl = new FakeElement('div');
turnPhaseEl.setAttribute('id', 'turnPhase');
turnPhaseEl.setAttribute('data-phase', 'enemy');
body.appendChild(turnPhaseEl);

assert('during running enemy animations Enter on the end turn button stays native',
    !pressKey('Enter') && !holdLoading() && submits() === 3);

console.log('focused end turn keyboard loading ok');
""".replace('__DRAG_JS__', repr(drag_js))

        try:
            node_binary = subprocess.run(
                ['node', '--version'],
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            self.skipTest('node binary unavailable; skipping focused end turn loading DOM test')
        if node_binary.returncode != 0:
            self.skipTest('node binary unavailable; skipping focused end turn loading DOM test')

        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as handle:
            handle.write(harness)
            temp_path = handle.name
        try:
            completed = subprocess.run(
                ['node', temp_path],
                capture_output=True,
                text=True,
                check=False,
            )
        finally:
            os.unlink(temp_path)
        if completed.returncode != 0:
            self.fail(
                'focused end turn loading harness failed:\n'
                f'stdout={completed.stdout}\nstderr={completed.stderr}'
            )
        self.assertIn('focused end turn keyboard loading ok', completed.stdout)

    def test_space_draw_stages_and_restores_draw_button_focus_via_dom(self):
        import os
        import subprocess
        import tempfile

        static_dir = os.path.join(os.path.dirname(__file__), '..', 'var', 'www', 'static')
        with open(os.path.join(static_dir, 'cardDragDrop.js')) as js_file:
            drag_js = js_file.read()
        with open(os.path.join(static_dir, 'loadingAnimations.js')) as js_file:
            loading_js = js_file.read()

        harness = FAKE_ELEMENT_NAVIGATION_CORE + r"""
const documentListeners = {};
const storage = new Map();
const rafCallbacks = [];
const holdTimers = [];

const body = new FakeElement('body');
const playerScreen = new FakeElement('div', 'playerScreen');
body.appendChild(playerScreen);
const matTable = new FakeElement('ul', 'basic-mat table');
playerScreen.appendChild(matTable);
const playerBoard = new FakeElement('div', 'playerBoard');
matTable.appendChild(playerBoard);

const lanesEl = new FakeElement('ul', 'lanes');
playerBoard.appendChild(lanesEl);
const lane = new FakeElement('li', 'lane Intelligence');
lanesEl.appendChild(lane);
lane.appendChild(new FakeElement('ul', 'hologramRow'));

const deckHand = new FakeElement('div', 'deckHand handContainer');
matTable.appendChild(deckHand);
const handScroll = new FakeElement('div', 'hand-scroll');
deckHand.appendChild(handScroll);
deckHand.scrollIntoView = () => {};

const endTurnForm = new FakeElement('form', 'cardActionForm');
playerScreen.appendChild(endTurnForm);
const endTurnButton = new FakeElement('button', 'end-turn');
endTurnForm.appendChild(endTurnButton);
endTurnButton.focus = () => { fakeDocument.activeElement = endTurnButton; };

const turnLimits = new FakeElement('div');
turnLimits.id = 'turnLimits';
turnLimits.dataset = {
    intCount: '2', spdCount: '0', tactics: '0',
    drawn: '0', played: '0', flipped: '0',
    focusedHandCard: '1',
    drawBlockedTitle: 'draw blocked',
    playBlockedTitle: 'play blocked',
    flipBlockedTitle: 'flip blocked',
};

const fakeDocument = {
    documentElement: { contains: () => true },
    querySelector(selector) { return body.querySelector(selector); },
    querySelectorAll(selector) { return body.querySelectorAll(selector); },
    getElementsByClassName(className) {
        const names = String(className).split(/\s+/).filter(Boolean);
        return descendantsInOrder(body).filter((el) =>
            names.every((name) => el.classList && el.classList.contains(name)));
    },
    createElement: (tag) => new FakeElement(tag),
    createElementNS: () => new FakeElement('svg'),
    addEventListener(event, handler) { (documentListeners[event] ??= []).push(handler); },
    removeEventListener(event, handler) {
        documentListeners[event] = (documentListeners[event] ?? []).filter((h) => h !== handler);
    },
    hidden: false,
    visibilityState: 'visible',
    readyState: 'complete',
    body,
    activeElement: null,
};
fakeDocument.getElementById = (id) => {
    if (id === 'turnLimits') return turnLimits;
    for (const el of descendantsInOrder(body)) {
        if (el.id === id) return el;
    }
    return null;
};

const cookieWrites = [];
Object.defineProperty(fakeDocument, 'cookie', {
    set(value) { cookieWrites.push(value); },
    get() { return cookieWrites.join('; '); },
});

global.document = fakeDocument;
global.window = {
    addEventListener() {},
    removeEventListener() {},
    cardDragDrop: null,
    loadingAnimations: null,
    location: { pathname: '/MMM/game/1/board/2/' },
    setTimeout(callback) {
        const id = 1000 + holdTimers.length;
        holdTimers.push({ id, callback });
        return id;
    },
    clearTimeout(id) {
        const index = holdTimers.findIndex((task) => task.id === id);
        if (index !== -1) holdTimers.splice(index, 1);
    },
};
global.CSS = { escape: (value) => String(value) };
global.Element = function Element() {};
global.MutationObserver = function () {
    this.observe = () => {};
    this.disconnect = () => {};
};
global.sessionStorage = {
    getItem: (key) => (storage.has(key) ? storage.get(key) : null),
    setItem: (key, value) => storage.set(key, String(value)),
    removeItem: (key) => { storage.delete(key); },
};
global.requestAnimationFrame = (callback) => {
    rafCallbacks.push(callback);
    return rafCallbacks.length;
};

const drawFocusStored = () => (sessionStorage.getItem(drawFocusKey) ?? null);

const dragCode = __DRAG_JS__;
const loadingCode = __LOADING_JS__;
eval(dragCode);
eval(loadingCode);
(documentListeners['DOMContentLoaded'] || []).forEach((entry) => entry());
const system = global.window.cardDragDrop;
if (!system) throw new Error('cardDragDrop not instantiated');
if (!global.window.loadingAnimations) throw new Error('loadingAnimations not instantiated');

const keyboardHandlers = documentListeners['keydown'] ?? [];
const pressKey = (key, options = {}) => {
    let prevented = false;
    const event = {
        key,
        repeat: options.repeat ?? false,
        target: options.target ?? fakeDocument.activeElement,
        ctrlKey: false,
        altKey: false,
        metaKey: false,
        shiftKey: false,
        preventDefault() { prevented = true; },
    };
    keyboardHandlers.forEach((entry) => entry(event));
    return prevented;
};
const assert = (label, condition) => {
    if (!condition) throw new Error('FAILED: ' + label);
    console.log('ok: ' + label);
};
const focusIs = (element) => fakeDocument.activeElement === element;

const buildDeckArea = (variant) => {
    const deckStack = new FakeElement('div', 'deck-stack own-deck-stack');
    playerBoard.appendChild(deckStack);
    const deck = new FakeElement('ul', 'deck active-deck');
    deckStack.appendChild(deck);
    if (variant === 'empty') {
        deck.appendChild(new FakeElement('div', 'card back emptyDeck'));
        return null;
    }
    const form = new FakeElement('form', 'cardActionForm');
    deck.appendChild(form);
    const drawButton = new FakeElement('button', 'card back draw');
    form.appendChild(drawButton);
    drawButton.focus = () => { fakeDocument.activeElement = drawButton; };
    if (variant === 'blocked') {
        deck.classList.add('blocked');
        drawButton.classList.add('blocked');
        drawButton.setAttribute('disabled', 'disabled');
    }
    return drawButton;
};
const resetActiveFocus = () => { fakeDocument.activeElement = null; rafCallbacks.length = 0; };
const clearBoardAreas = () => {
    deckHand.children = deckHand.children.filter((child) => child === handScroll);
    playerBoard.children = playerBoard.children.filter((child) => child === lanesEl);
};
const flushTick = () => {
    for (const callback of rafCallbacks.splice(0)) callback();
};

const boardPath = '/MMM/game/1/board/2/';
const drawFocusKey = 'mmmDrawFocusReturn';

resetActiveFocus();
flushTick();
assert('a plain board without a staged draw leaves focus untouched', focusIs(null) && drawFocusStored() === null);

const drawButton = buildDeckArea('open');
fakeDocument.activeElement = drawButton;

assert('Space on the focused draw button stays a native submit (no hold, no prevention)',
    !pressKey(' ') && holdTimers.length === 0 &&
    !drawButton.classList.contains('shortcut-hold-loading') &&
    system.keyboardSelection.selectedCard === null);
assert('the Space draw stages the focus return on this board path',
    drawFocusStored() === boardPath);

assert('repeating the draw key press re-stages the same focus return without holding',
    !pressKey('Enter') && drawFocusStored() === boardPath && holdTimers.length === 0);

const instantiateLoading = () => {
    window.loadingAnimations = new window.loadingAnimations.constructor();
};

clearBoardAreas();
resetActiveFocus();
window.location.pathname = '/MMM/game/1/board/2/action/';
const flightCard = new FakeElement('li', 'cardContainer loading');
flightCard.setAttribute('data-source-lane', '-2');
flightCard.setAttribute('data-source-ordinal', '0');
const actionDeckButton = buildDeckArea('open');
deckHand.appendChild(flightCard);
instantiateLoading();

assert('the draw animation page keeps the staged focus return while flights run',
    drawFocusStored() === boardPath);
assert('the draw animation page does not grab the draw button focus yet',
    !focusIs(actionDeckButton) && fakeDocument.activeElement === null);

const sweepFlightDuplicates = () => {
    for (const element of [...document.body.children]) {
        if (element.classList && element.classList.contains('duplicate')) element.remove();
    }
};
sweepFlightDuplicates();

clearBoardAreas();
resetActiveFocus();
window.location.pathname = boardPath;
const refreshedDrawButton = buildDeckArea('open');
instantiateLoading();
flushTick();
assert('the plain board after a Space draw gives focus back to the draw button',
    focusIs(refreshedDrawButton));
assert('the restore consumed the staged focus return',
    drawFocusStored() === null);

clearBoardAreas();
resetActiveFocus();
const exhaustedDrawButton = buildDeckArea('blocked');
sessionStorage.setItem(drawFocusKey, boardPath);
instantiateLoading();
flushTick();
assert('a spent draw button consumes the pending return without throwing',
    !focusIs(exhaustedDrawButton) && drawFocusStored() === null);

clearBoardAreas();
resetActiveFocus();
buildDeckArea('empty');
sessionStorage.setItem(drawFocusKey, boardPath);
instantiateLoading();
assert('a depleted deck consumes the pending return safely',
    !focusIs(fakeDocument.body) && drawFocusStored() === null);

clearBoardAreas();
resetActiveFocus();
window.location.pathname = '/MMM/game/7/board/3/';
const otherGameDrawButton = buildDeckArea('open');
sessionStorage.setItem(drawFocusKey, boardPath);
instantiateLoading();
flushTick();
assert('a focus return staged elsewhere never leaks into another game',
    !focusIs(otherGameDrawButton) && drawFocusStored() === null);

clearBoardAreas();
resetActiveFocus();
window.location.pathname = boardPath;
const mouseDrawButton = buildDeckArea('open');
instantiateLoading();
flushTick();
assert('a mouse draw (no keydown) leaves the end turn autofocus in place',
    !focusIs(mouseDrawButton) && !focusIs(endTurnButton));

console.log('space draw focus round trip ok');
""".replace('__DRAG_JS__', repr(drag_js)).replace('__LOADING_JS__', repr(loading_js))

        try:
            node_binary = subprocess.run(
                ['node', '--version'],
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            self.skipTest('node binary unavailable; skipping space draw focus DOM test')
        if node_binary.returncode != 0:
            self.skipTest('node binary unavailable; skipping space draw focus DOM test')

        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as handle:
            handle.write(harness)
            temp_path = handle.name
        try:
            completed = subprocess.run(
                ['node', temp_path],
                capture_output=True,
                text=True,
                check=False,
            )
        finally:
            os.unlink(temp_path)
        if completed.returncode != 0:
            self.fail(
                'space draw focus harness failed:\n'
                f'stdout={completed.stdout}\nstderr={completed.stderr}'
            )
        self.assertIn('space draw focus round trip ok', completed.stdout)

    def test_draw_hold_keeps_existing_draw_form_hook(self):
        self.client.post(reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id]))
        response = self.client.get(reverse("MMM:viewBoard", args=[self.game.id, self.human.id]))

        self.assertContains(response, 'class="card back draw"')
        self.assertContains(response, 'name="action" value="draw"')
        self.assertContains(response, 'class="cardActionForm"')

    def test_hologram_row_precedes_card_row(self):
        """Each player lane has hologramRow before the first cardRow."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        response = self.client.get(board_url)
        content = response.content.decode()

        player_board = re.search(
            r'<li class="playerBoard[^>]*>.*?(?=<div class="deckHand)',
            content, re.DOTALL
        )
        self.assertIsNotNone(player_board, "Could not find playerBoard section in rendered HTML")
        pb_html = player_board.group(0)

        for lane_name in ('Intelligence', 'Speed', 'Visciousness', 'Resolve'):
            pattern = re.escape(f'<li class="lane {lane_name}">')
            holo_before_card = re.search(
                pattern + r'\s*<ul class="hologramRow"></ul>\s*<ul class="cardRow"',
                pb_html
            )
            self.assertIsNotNone(
                holo_before_card,
                f"Lane {lane_name} missing hologramRow before cardRow"
            )

    def test_short_viewport_board_scroll_runs_only_for_player_views(self):
        """The page-load scroll runs on short viewports for player views only.

        User story: loading the board at 1280x700 lands the player board
        at the top of the window without animation; taller viewports keep
        the browser's own scroll position, and the enemy phase keeps its
        top-of-page view for the enemy move animations.
        """
        scroll_js = _read_static_asset('boardScroll.js')

        harness = r"""
const domListeners = {};
const scrolls = [];
let viewportShort = false;
let turnPhaseElement = null;

const playerBoard = {
    scrollIntoView: (options) => scrolls.push(options),
};

global.document = {
    getElementById: (id) => {
        if (id === 'playerBoard') return playerBoard;
        return turnPhaseElement;
    },
    addEventListener: (event, handler) => { (domListeners[event] ??= []).push(handler); },
};
global.window = {
    matchMedia: (query) => ({ matches: viewportShort, media: query }),
};

eval(__BOARD_SCROLL_JS__);

const assert = (label, condition) => {
    if (!condition) throw new Error('FAILED: ' + label);
    console.log('ok: ' + label);
};

const runLoad = () => {
    for (const handler of domListeners['DOMContentLoaded'] ?? []) handler();
};
const setPhase = (phase) => {
    turnPhaseElement = phase === null ? null : { dataset: { phase } };
};

scrolls.length = 0;
setPhase(null);
viewportShort = true;
runLoad();
assert('a plain load on a short viewport scrolls to the player board',
    scrolls.length === 1 && scrolls[0].block === 'start');

scrolls.length = 0;
viewportShort = false;
runLoad();
assert('a tall viewport keeps the browser scroll position untouched',
    scrolls.length === 0);

scrolls.length = 0;
viewportShort = true;
setPhase('enemy');
runLoad();
assert('the enemy phase keeps its top-of-page view',
    scrolls.length === 0);

scrolls.length = 0;
setPhase('player');
runLoad();
assert('the start of the player turn scrolls to the player board',
    scrolls.length === 1);

scrolls.length = 0;
setPhase('playerMoves');
runLoad();
assert('the player moves phase scrolls to the player board',
    scrolls.length === 1);

console.log('board scroll rehearsal ok');
""".replace('__BOARD_SCROLL_JS__', repr(scroll_js))

        self.assertIn(
            'board scroll rehearsal ok',
            _run_node_harness(harness, 'board page scroll rehearsal'),
        )

    def test_enemy_deck_play_flight_clone_keeps_the_landed_card_face(self):
        """The bot's deck->lane flight clone renders like the landed card.

        User story: end the turn, the bot plays a card, and the card flying
        from the enemy deck to the enemy lane must show the same styled face
        as the landed card. duplicateCard must append the enemy play clone
        inside the .playingCards board (never on the body, where every
        .playingCards card rule is out of scope and the rank and suit collapse
        into one unstyled inline line), must keep the clone's static face
        markup intact, and must leave the enemy deck pile untouched. The
        player's own deck->hand draw keeps hiding its face instead.
        """
        import os
        import subprocess
        import tempfile

        static_dir = os.path.join(os.path.dirname(__file__), '..', 'var', 'www', 'static')
        with open(os.path.join(static_dir, 'loadingAnimations.js')) as js_file:
            loading_js = js_file.read()

        harness = FAKE_ELEMENT_NAVIGATION_CORE + r"""
const body = new FakeElement('body');
const playerScreen = new FakeElement('div', 'playerScreen playingCards rotateHand');
body.appendChild(playerScreen);
const enemyBoards = new FakeElement('ul', 'enemyBoards basic-mat table');
playerScreen.appendChild(enemyBoards);
const enemyBoard = new FakeElement('li', 'enemyBoard');
enemyBoards.appendChild(enemyBoard);
const enemyDeckHand = new FakeElement('div', 'enemyDeckHand');
enemyBoard.appendChild(enemyDeckHand);
const enemyDeckStack = new FakeElement('div', 'deck-stack enemy-deck-stack');
enemyDeckHand.appendChild(enemyDeckStack);
const enemyDeck = new FakeElement('ul', 'deck enemyDeck active-deck');
enemyDeckStack.appendChild(enemyDeck);
const enemyDeckTop = new FakeElement('li', 'cardContainer faceDown');
enemyDeck.appendChild(enemyDeckTop);
enemyDeckTop.appendChild(new FakeElement('div', 'card back smallCard'));

const enemyLanes = new FakeElement('ul', 'lanes');
enemyBoard.appendChild(enemyLanes);
const enemyLane = new FakeElement('li', 'lane Visciousness');
enemyLanes.appendChild(enemyLane);
const enemyCardRow = new FakeElement('ul', 'cardRow');
enemyLane.appendChild(enemyCardRow);
const playedCard = new FakeElement('li', 'cardContainer loading');
playedCard.setAttribute('data-source-lane', '-1');
playedCard.setAttribute('data-source-ordinal', '0');
playedCard.setAttribute('data-card-id', '5');
enemyCardRow.appendChild(playedCard);
const playedFace = new FakeElement('div', 'card smallCard staticCard rank-9 clubs');
playedCard.appendChild(playedFace);
playedFace.appendChild(new FakeElement('span', 'rank'));
playedFace.appendChild(new FakeElement('span', 'suit'));
playedFace.appendChild(new FakeElement('div', 'smallCardInfo'));

const playerBoard = new FakeElement('li', 'playerBoard');
playerScreen.appendChild(playerBoard);
const playerDeckStack = new FakeElement('div', 'deck-stack own-deck-stack');
playerBoard.appendChild(playerDeckStack);
const playerDeck = new FakeElement('ul', 'deck active-deck');
playerDeckStack.appendChild(playerDeck);
const playerDeckTop = new FakeElement('li', 'cardContainer faceDown');
playerDeck.appendChild(playerDeckTop);
playerDeckTop.appendChild(new FakeElement('div', 'card back smallCard'));
const deckHand = new FakeElement('div', 'deckHand handContainer');
playerScreen.appendChild(deckHand);
const handFan = new FakeElement('ul', 'hand hand-fan');
deckHand.appendChild(handFan);
const drawnHandCard = new FakeElement('li', 'cardContainer loading');
drawnHandCard.setAttribute('data-source-lane', '-2');
drawnHandCard.setAttribute('data-source-ordinal', '0');
handFan.appendChild(drawnHandCard);
const drawnFace = new FakeElement('div', 'card smallCard staticCard rank-3 diams');
drawnHandCard.appendChild(drawnFace);
drawnFace.appendChild(new FakeElement('span', 'rank'));
drawnFace.appendChild(new FakeElement('span', 'suit'));

const fakeDocument = {
    querySelector(selector) { return body.querySelector(selector); },
    querySelectorAll(selector) { return body.querySelectorAll(selector); },
    addEventListener() {},
    readyState: 'complete',
    body,
};
global.document = fakeDocument;

eval(__LOADING_JS__);

const assert = (label, condition) => {
    if (!condition) throw new Error('FAILED: ' + label);
    console.log('ok: ' + label);
};

const playedClone = duplicateCard(playedCard, -1, 0);
assert('the enemy play produces a flight clone', playedClone !== null);
assert('the enemy play clone is appended inside the .playingCards board',
    playedClone.closest('.playingCards') === playerScreen &&
    !body.children.includes(playedClone));
assert('the enemy play clone overlays the pile with fixed positioning',
    playedClone.style.position === 'fixed');
assert('the enemy deck pile keeps exactly its own top card',
    enemyDeck.children.length === 1 && enemyDeckTop.parentNode === enemyDeck);
assert('the enemy play clone keeps the landed card face markup',
    playedClone.querySelector('.card.staticCard.rank-9.clubs') !== null &&
    playedClone.querySelector('.rank') !== null &&
    playedClone.querySelector('.suit') !== null &&
    playedClone.querySelector('.smallCardInfo') !== null);
assert('the enemy play clone shows its face instead of a hidden back',
    !playedClone.classList.contains('faceDown') &&
    playedClone.querySelector('.card').classList.contains('back') === false);

const drawnClone = duplicateCard(drawnHandCard, -2, 0);
assert('the player draw produces a flight clone', drawnClone !== null);
assert('the player draw clone is appended inside the .playingCards board',
    drawnClone.closest('.playingCards') === playerScreen);
assert('the player draw clone hides its face as a plain card back',
    drawnClone.classList.contains('faceDown') &&
    drawnClone.querySelector('.card').classList.contains('back') &&
    drawnClone.querySelector('.card').children.length === 0);

console.log('enemy deck play flight face ok');
""".replace('__LOADING_JS__', repr(loading_js))

        try:
            node_binary = subprocess.run(
                ['node', '--version'],
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            self.skipTest('node binary unavailable; skipping enemy deck play flight face DOM test')
        if node_binary.returncode != 0:
            self.skipTest('node binary unavailable; skipping enemy deck play flight face DOM test')

        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as handle:
            handle.write(harness)
            temp_path = handle.name
        try:
            completed = subprocess.run(
                ['node', temp_path],
                capture_output=True,
                text=True,
                check=False,
            )
        finally:
            os.unlink(temp_path)
        if completed.returncode != 0:
            self.fail(
                'enemy deck play flight face harness failed:\n'
                f'stdout={completed.stdout}\nstderr={completed.stderr}'
            )
        self.assertIn('enemy deck play flight face ok', completed.stdout)

    def test_trusted_cards_render_face_up_without_focus_or_drag_hooks(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)
        response = self.client.get(board_url)
        content = response.content.decode()
        own_board = re.search(
            r'<li class="playerBoard.*?(?=<div class="deckHand)',
            content, re.DOTALL,
        )
        self.assertIsNotNone(own_board)
        own_board_markup = own_board.group(0)
        trusted_tags = re.findall(
            r'<ul class="cardRow" title="trustedCards">(.*?)</ul>',
            own_board_markup, re.DOTALL,
        )
        self.assertTrue(trusted_tags)
        for tag in trusted_tags:
            for li_tag in re.findall(r'<li class="cardContainer[^>]*>', tag):
                self.assertNotIn('faceDown', li_tag)
                self.assertNotIn('tabindex', li_tag)
                self.assertNotIn('draggable="true"', li_tag)

    def test_face_down_lane_cards_are_focusable_for_their_flip(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)
        response = self.client.get(board_url)
        content = response.content.decode()
        own_board = re.search(
            r'<li class="playerBoard.*?(?=<div class="deckHand)',
            content, re.DOTALL,
        )
        self.assertIsNotNone(own_board)
        own_board_markup = own_board.group(0)
        flippable_tags = re.findall(
            r'<ul class="cardRow" title="cards">(.*?)</ul>',
            own_board_markup, re.DOTALL,
        )
        self.assertTrue(flippable_tags)
        for row in flippable_tags:
            for li_tag in re.findall(r'<li class="cardContainer[^>]*>', row):
                if 'faceDown' in li_tag:
                    self.assertIn('tabindex="0"', li_tag)

    def test_focus_arrow_targets_own_flipped_clone_in_mixed_hologram_lane_via_dom(self):
        import os
        import subprocess
        import tempfile

        static_dir = os.path.join(os.path.dirname(__file__), '..', 'var', 'www', 'static')
        with open(os.path.join(static_dir, 'cardDragDrop.js')) as js_file:
            drag_js = js_file.read()

        harness = FAKE_ELEMENT_DATASET_CORE + r'''
const documentListeners = {};
const body = new FakeElement('body');
const playerScreen = new FakeElement('div', 'playerScreen');
body.appendChild(playerScreen);

const assert = (label, condition) => {
    if (!condition) throw new Error('FAILED: ' + label);
    console.log('ok: ' + label);
};

const makeHiddenIdInput = (cardId) => {
    const input = new FakeElement('input');
    input.setAttribute('type', 'hidden');
    input.setAttribute('name', 'card_id');
    input.setAttribute('value', String(cardId));
    return input;
};

const playerTable = new FakeElement('ul', 'basic-mat table');
playerScreen.appendChild(playerTable);
const playerBoard = new FakeElement('div', 'playerBoard');
playerTable.appendChild(playerBoard);
const lanesEl = new FakeElement('ul', 'lanes');
playerBoard.appendChild(lanesEl);
const lane = new FakeElement('li', 'lane Speed');
lanesEl.appendChild(lane);
const hologramRow = new FakeElement('ul', 'hologramRow');
lane.appendChild(hologramRow);
const cardRow = new FakeElement('ul', 'cardRow');
cardRow.setAttribute('title', 'cards');
lane.appendChild(cardRow);

const makeFaceDownFieldCard = (cardId) => {
    const card = new FakeElement('li', 'cardContainer faceDown');
    card.setAttribute('tabindex', '0');
    card.dataset.sourceLane = '2';
    card.dataset.sourceOrdinal = '1';
    card.appendChild(makeHiddenIdInput(cardId));
    card.appendChild(new FakeElement('div', 'card back smallCard'));
    cardRow.appendChild(card);
    return card;
};

const makeStagedPlayGhost = (stagedCardId) => {
    const hologram = new FakeElement('div', 'hologram keyboard-staged');
    hologram.dataset.stagedForCardId = String(stagedCardId);
    const clone = new FakeElement('li', 'cardContainer faceDown');
    clone.appendChild(makeHiddenIdInput(stagedCardId));
    clone.appendChild(new FakeElement('div', 'card back smallCard'));
    hologram.appendChild(clone);
    hologramRow.appendChild(hologram);
    return clone;
};

const turnLimits = new FakeElement('div');
turnLimits.id = 'turnLimits';
turnLimits.dataset = {
    intCount: '2', spdCount: '1', tactics: '0',
    drawn: '0', played: '0', flipped: '0',
    focusedHandCard: '1',
    drawBlockedTitle: 'draw blocked',
    playBlockedTitle: 'play blocked',
    flipBlockedTitle: 'flip blocked',
};
body.appendChild(turnLimits);

const fakeDocument = {
    documentElement: { contains: () => true },
    querySelector(selector) { return body.querySelector(selector); },
    querySelectorAll(selector) { return body.querySelectorAll(selector); },
    getElementById(id) {
        for (const el of descendantsInOrder(body)) {
            if (el.id === id) return el;
        }
        return null;
    },
    createElement: (tag) => new FakeElement(tag),
    createElementNS: () => new FakeElement('svg'),
    addEventListener(event, handler) { (documentListeners[event] ??= []).push(handler); },
    removeEventListener(event, handler) {
        documentListeners[event] = (documentListeners[event] ?? []).filter((h) => h !== handler);
    },
    hidden: false,
    visibilityState: 'visible',
    body,
    activeElement: null,
};

global.document = fakeDocument;
global.window = {
    addEventListener() {},
    removeEventListener() {},
    cardDragDrop: null,
    location: { pathname: '/MMM/game/1/action/' },
};
global.CSS = { escape: (value) => String(value) };
global.Element = function Element() {};
global.MutationObserver = function () {
    this.observe = () => {};
    this.disconnect = () => {};
};

const deckHand = new FakeElement('div', 'deckHand handContainer');
playerTable.appendChild(deckHand);
const handScroll = new FakeElement('div', 'hand-scroll');
deckHand.appendChild(handScroll);
const handList = new FakeElement('ul', 'hand');
handScroll.appendChild(handList);

const dragCode = __DRAG_JS__;
eval(dragCode);
(documentListeners['DOMContentLoaded'] || []).forEach((entry) => entry());
const system = global.window.cardDragDrop;
if (!system) throw new Error('cardDragDrop not instantiated');

const flipCardFirst = makeFaceDownFieldCard(561);
const flipCardSecond = makeFaceDownFieldCard(563);
const flipCardUnflipped = makeFaceDownFieldCard(565);
const stagedPlayClone = makeStagedPlayGhost(700);

const handGhost = new FakeElement('li', 'cardContainer ghost');
handGhost.dataset.stagedLane = '2';
handGhost.appendChild(makeHiddenIdInput(700));
handList.appendChild(handGhost);

const flipFaceDownLaneCard = (card, laneValue) => {
    system.onFaceDownCardClick({ currentTarget: card, target: card }, laneValue);
};

flipFaceDownLaneCard(flipCardFirst, 2);
const firstFlipHologram = hologramRow.children.find(
    (el) => el.getAttribute('data-flip-for-card-id') === '561',
);
assert('lane flip tags its ghost hologram with the flipped card id', Boolean(firstFlipHologram));
const firstFlipClone = firstFlipHologram.querySelector('.cardContainer');

flipFaceDownLaneCard(flipCardSecond, 2);
const secondFlipHologram = hologramRow.children.find(
    (el) => el.getAttribute('data-flip-for-card-id') === '563',
);
assert('a second flip gets its own marked hologram', Boolean(secondFlipHologram));
const secondFlipClone = secondFlipHologram.querySelector('.cardContainer');
assert('the lane row now holds three ghosts', hologramRow.children.length === 3);

assert('focus resolves the first flipped card to its own clone',
    system._focusArrowTarget(flipCardFirst) === firstFlipClone);
assert('focus never lands on the earlier staged play ghost of the same lane',
    system._focusArrowTarget(flipCardFirst) !== stagedPlayClone);
assert('focus never lands on the other flipped clone',
    system._focusArrowTarget(flipCardFirst) !== secondFlipClone);
assert('focus resolves the second flipped card to its own clone',
    system._focusArrowTarget(flipCardSecond) === secondFlipClone);
assert('an unflipped face-down card draws no focus arrow target',
    system._focusArrowTarget(flipCardUnflipped) === null);
assert('hand ghosts still pair with their staged play ghost',
    system._focusArrowTarget(handGhost) === stagedPlayClone);

const arrowCalls = [];
system._createCurvedArrow = (source, target) => {
    arrowCalls.push({ source, target });
    return new FakeElement('svg');
};
const dispatchScreenFocus = (type, card) => {
    (playerScreen.eventHandlers[type] ?? []).forEach(
        (handler) => handler({ target: card, type }),
    );
};

dispatchScreenFocus('focusin', flipCardFirst);
let liveArrow = system._keyboardSelectionControl._focusArrow;
assert('the focus arrow originates from the focused field card', liveArrow?.source === flipCardFirst);
assert('the focus arrow ends at that card own flipped ghost', liveArrow?.target === firstFlipClone);
assert('the arrow svg is attached to the document body', body.children.includes(liveArrow.arrow));

dispatchScreenFocus('focusout', flipCardFirst);
assert('focus loss clears the arrow', system._keyboardSelectionControl._focusArrow === null);

dispatchScreenFocus('focusin', flipCardSecond);
liveArrow = system._keyboardSelectionControl._focusArrow;
assert('refocusing the second card repoints the arrow at its own clone',
    liveArrow?.source === flipCardSecond && liveArrow?.target === secondFlipClone);

dispatchScreenFocus('focusout', flipCardSecond);
dispatchScreenFocus('focusin', flipCardUnflipped);
assert('unflipped field focus leaves no arrow',
    system._keyboardSelectionControl._focusArrow === null && arrowCalls.length === 2);

console.log('flipped-clone focus arrow ok');
'''.replace('__DRAG_JS__', repr(drag_js))

        try:
            node_binary = subprocess.run(
                ['node', '--version'],
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            self.skipTest('node binary unavailable; skipping flipped-clone focus arrow test')
        if node_binary.returncode != 0:
            self.skipTest('node binary unavailable; skipping flipped-clone focus arrow test')

        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as handle:
            handle.write(harness)
            temp_path = handle.name
        try:
            completed = subprocess.run(
                ['node', temp_path],
                capture_output=True,
                text=True,
                check=False,
            )
        finally:
            os.unlink(temp_path)
        if completed.returncode != 0:
            self.fail(
                'flipped-clone focus arrow harness failed:\n'
                f'stdout={completed.stdout}\nstderr={completed.stderr}'
            )
        self.assertIn('flipped-clone focus arrow ok', completed.stdout)

    def test_focus_on_played_face_down_clone_arrows_from_original_hand_card(self):
        import os
        import subprocess
        import tempfile

        static_dir = os.path.join(os.path.dirname(__file__), '..', 'var', 'www', 'static')
        with open(os.path.join(static_dir, 'cardDragDrop.js')) as js_file:
            drag_js = js_file.read()

        harness = FAKE_ELEMENT_DATASET_CORE + r'''
const documentListeners = {};
const body = new FakeElement('body');
const playerScreen = new FakeElement('div', 'playerScreen');
body.appendChild(playerScreen);

const assert = (label, condition) => {
    if (!condition) throw new Error('FAILED: ' + label);
    console.log('ok: ' + label);
};

const makeHiddenIdInput = (cardId) => {
    const input = new FakeElement('input');
    input.setAttribute('type', 'hidden');
    input.setAttribute('name', 'card_id');
    input.setAttribute('value', String(cardId));
    return input;
};

const playerTable = new FakeElement('ul', 'basic-mat table');
playerScreen.appendChild(playerTable);
const playerBoard = new FakeElement('div', 'playerBoard');
playerTable.appendChild(playerBoard);
const lanesEl = new FakeElement('ul', 'lanes');
playerBoard.appendChild(lanesEl);
const lane = new FakeElement('li', 'lane Speed');
lanesEl.appendChild(lane);
const hologramRow = new FakeElement('ul', 'hologramRow');
lane.appendChild(hologramRow);
const cardRow = new FakeElement('ul', 'cardRow');
cardRow.setAttribute('title', 'cards');
lane.appendChild(cardRow);

const unrelatedFaceDownCard = new FakeElement('li', 'cardContainer faceDown');
unrelatedFaceDownCard.setAttribute('tabindex', '0');
unrelatedFaceDownCard.dataset.sourceLane = '2';
unrelatedFaceDownCard.dataset.sourceOrdinal = '1';
unrelatedFaceDownCard.appendChild(makeHiddenIdInput(565));
unrelatedFaceDownCard.appendChild(new FakeElement('div', 'card back smallCard'));
cardRow.appendChild(unrelatedFaceDownCard);

const deckHand = new FakeElement('div', 'deckHand handContainer');
playerTable.appendChild(deckHand);
const handScroll = new FakeElement('div', 'hand-scroll');
deckHand.appendChild(handScroll);
const handList = new FakeElement('ul', 'hand');
handScroll.appendChild(handList);
const handCard = new FakeElement('li', 'cardContainer');
handCard.setAttribute('draggable', 'true');
handCard.setAttribute('tabindex', '0');
handCard.dataset.sourceLane = '0';
handCard.dataset.sourceOrdinal = '0';
handCard.appendChild(makeHiddenIdInput(700));
handCard.appendChild(new FakeElement('div', 'card smallCard back'));
handList.appendChild(handCard);

const turnLimits = new FakeElement('div');
turnLimits.id = 'turnLimits';
turnLimits.dataset = {
    intCount: '2', spdCount: '1', tactics: '0',
    drawn: '0', played: '0', flipped: '0',
    focusedHandCard: '1',
    drawBlockedTitle: 'draw blocked',
    playBlockedTitle: 'play blocked',
    flipBlockedTitle: 'flip blocked',
};
body.appendChild(turnLimits);

const fakeDocument = {
    documentElement: { contains: () => true },
    querySelector(selector) { return body.querySelector(selector); },
    querySelectorAll(selector) { return body.querySelectorAll(selector); },
    getElementById(id) {
        for (const el of descendantsInOrder(body)) {
            if (el.id === id) return el;
        }
        return null;
    },
    createElement: (tag) => new FakeElement(tag),
    createElementNS: () => new FakeElement('svg'),
    addEventListener(event, handler) { (documentListeners[event] ??= []).push(handler); },
    removeEventListener(event, handler) {
        documentListeners[event] = (documentListeners[event] ?? []).filter((h) => h !== handler);
    },
    hidden: false,
    visibilityState: 'visible',
    body,
    activeElement: null,
};

global.document = fakeDocument;
global.window = {
    addEventListener() {},
    removeEventListener() {},
    cardDragDrop: null,
    location: { pathname: '/MMM/game/1/action/' },
};
global.CSS = { escape: (value) => String(value) };
global.Element = function Element() {};
global.MutationObserver = function () {
    this.observe = () => {};
    this.disconnect = () => {};
};

const dragCode = __DRAG_JS__;
eval(dragCode);
(documentListeners['DOMContentLoaded'] || []).forEach((entry) => entry());
const system = global.window.cardDragDrop;
if (!system) throw new Error('cardDragDrop not instantiated');

const stagedHologram = system._buildPlayHologram(handCard, 2);
hologramRow.appendChild(stagedHologram);
if (!system._stagePlay(handCard, 2, stagedHologram)) {
    throw new Error('staging the hand card play failed');
}
const stagedClone = stagedHologram.querySelector('.cardContainer');

assert('staging tags the lane clone with the played card id',
    stagedHologram.getAttribute('data-staged-for-card-id') === '700');
assert('staging keeps the lane clone face down and focusable',
    stagedClone.classList.contains('faceDown') && stagedClone.getAttribute('tabindex') === '0');
assert('staging marks the hand card as the played ghost',
    handCard.classList.contains('ghost') && handCard.dataset.stagedLane === '2');

const arrowCalls = [];
system._createCurvedArrow = (source, target) => {
    arrowCalls.push({ source, target });
    return new FakeElement('svg', 'hologram-arrow');
};
const bodyArrows = () => body.children.filter(
    (child) => child.classes && child.classes.has('hologram-arrow'),
);
const dispatchScreenFocus = (type, card) => {
    (playerScreen.eventHandlers[type] ?? []).forEach(
        (handler) => handler({ target: card, type }),
    );
};

dispatchScreenFocus('focusin', stagedClone);
let liveArrow = system._keyboardSelectionControl._focusArrow;
assert('focusing the played clone ties the arrow to the focused clone',
    liveArrow?.source === stagedClone);
assert('focusing the played clone records the original hand card as counterpart',
    liveArrow?.target === handCard);
assert('the played clone arrow is drawn from the original hand card',
    arrowCalls.length === 1 &&
    arrowCalls[0].source === handCard &&
    arrowCalls[0].target === stagedClone);
assert('the played clone arrow svg is attached to the body',
    bodyArrows().length === 1 && bodyArrows()[0] === liveArrow.arrow);
assert('the original card and the clone both highlight for the focus arrow',
    handCard.classes.has('hover') && stagedClone.classes.has('hover'));

dispatchScreenFocus('focusin', stagedClone);
assert('refocusing the same played clone keeps exactly one arrow svg',
    arrowCalls.length === 1 && bodyArrows().length === 1);

dispatchScreenFocus('focusout', stagedClone);
assert('losing focus on the played clone clears the arrow svg',
    system._keyboardSelectionControl._focusArrow === null && bodyArrows().length === 0);

dispatchScreenFocus('focusin', stagedClone);
assert('refocusing the played clone after blur redraws the flight from the hand card',
    arrowCalls.length === 2 &&
    arrowCalls[1].source === handCard &&
    arrowCalls[1].target === stagedClone &&
    system._keyboardSelectionControl._focusArrow.source === stagedClone &&
    system._keyboardSelectionControl._focusArrow.target === handCard);

dispatchScreenFocus('focusout', stagedClone);
dispatchScreenFocus('focusin', handCard);
liveArrow = system._keyboardSelectionControl._focusArrow;
assert('focusing the played hand ghost still ends at its staged clone',
    liveArrow?.source === handCard && liveArrow?.target === stagedClone &&
    arrowCalls[2].source === handCard && arrowCalls[2].target === stagedClone);

dispatchScreenFocus('focusout', handCard);
dispatchScreenFocus('focusin', unrelatedFaceDownCard);
assert('focusing an unrelated face-down field card draws no arrow',
    system._keyboardSelectionControl._focusArrow === null && arrowCalls.length === 3);

system.onFaceDownCardClick({ currentTarget: stagedClone, target: stagedClone }, 2);
assert('flipping the played clone turns it face up without another arrow',
    stagedClone.classList.contains('faceDown') === false && arrowCalls.length === 3);

dispatchScreenFocus('focusin', stagedClone);
assert('focusing the face-up played clone draws no origin arrow',
    system._keyboardSelectionControl._focusArrow === null && arrowCalls.length === 3);

system.onFaceDownCardClick({ currentTarget: unrelatedFaceDownCard, target: unrelatedFaceDownCard }, 2);
dispatchScreenFocus('focusin', unrelatedFaceDownCard);
liveArrow = system._keyboardSelectionControl._focusArrow;
const unrelatedFlipClone = lane.querySelector(
    '[data-flip-for-card-id="565"]'
).querySelector('.cardContainer');
assert('focusing a flipped field ghost still flies to its own clone',
    liveArrow?.source === unrelatedFaceDownCard && liveArrow?.target === unrelatedFlipClone &&
    arrowCalls[3].source === unrelatedFaceDownCard && arrowCalls[3].target === unrelatedFlipClone);

console.log('played-clone focus arrow ok');
'''.replace('__DRAG_JS__', repr(drag_js))

        try:
            node_binary = subprocess.run(
                ['node', '--version'],
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            self.skipTest('node binary unavailable; skipping played-clone focus arrow test')
        if node_binary.returncode != 0:
            self.skipTest('node binary unavailable; skipping played-clone focus arrow test')

        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as handle:
            handle.write(harness)
            temp_path = handle.name
        try:
            completed = subprocess.run(
                ['node', temp_path],
                capture_output=True,
                text=True,
                check=False,
            )
        finally:
            os.unlink(temp_path)
        if completed.returncode != 0:
            self.fail(
                'played-clone focus arrow harness failed:\n'
                f'stdout={completed.stdout}\nstderr={completed.stderr}'
            )
        self.assertIn('played-clone focus arrow ok', completed.stdout)

    def test_hand_click_then_lane_click_stages_zero_based_ordinal_cookie_via_dom(self):
        import os
        import subprocess
        import tempfile

        static_dir = os.path.join(os.path.dirname(__file__), '..', 'var', 'www', 'static')
        with open(os.path.join(static_dir, 'cardDragDrop.js')) as js_file:
            drag_js = js_file.read()

        harness = r'''
const matchPart = (el, part) => {
    if (!el || !el.tagName) return false;
    const tagMatch = part.match(/^[a-zA-Z][\w-]*/);
    if (tagMatch && el.tagName.toLowerCase() !== tagMatch[0].toLowerCase()) return false;
    const idMatch = part.match(/#([\w-]+)/);
    if (idMatch && (el.id || '') !== idMatch[1]) return false;
    for (const cls of part.match(/\.([\w-]+)/g) || []) {
        if (!el.classList || !el.classList.contains(cls.slice(1))) return false;
    }
    const attrRe = /\[([\w-]+)(?:="([^"]*)")?\]/g;
    let match;
    while ((match = attrRe.exec(part))) {
        const value = el.getAttribute ? el.getAttribute(match[1]) : null;
        if (match[2] === undefined) {
            if (value === null) return false;
        } else if (String(value) !== match[2]) return false;
    }
    const notRe = /:not\(\.([\w-]+)\)/g;
    while ((match = notRe.exec(part))) {
        if (el.classList && el.classList.contains(match[1])) return false;
    }
    if (part.replace(/:not\([^)]*\)/g, '').includes(':')) return false;
    return true;
};

const matchChainFrom = (el, tokens) => {
    const last = tokens[tokens.length - 1];
    if (!matchPart(el, last.part)) return false;
    if (tokens.length === 1) return true;
    const rest = tokens.slice(0, -1);
    if (last.combinator === '>') {
        return Boolean(el.parentNode) && matchChainFrom(el.parentNode, rest);
    }
    let node = el.parentNode;
    while (node) {
        if (matchChainFrom(node, rest)) return true;
        node = node.parentNode;
    }
    return false;
};

const tokenizeChain = (chain) => {
    const tokens = [];
    const re = /(\s*>\s*|\s+)?([^>\s]+)/g;
    let match;
    while ((match = re.exec(chain)) !== null) {
        let combinator = null;
        if (match[1] && match[1].includes('>')) combinator = '>';
        else if (match[1] && match[1].trim() !== '') combinator = ' ';
        tokens.push({ part: match[2], combinator });
    }
    if (tokens.length > 0 && tokens[0].part === ':scope') {
        const [head, ...rest] = tokens;
        rest[0].combinator = '>';
        return rest;
    }
    return tokens;
};

const descendantsInOrder = (root) => {
    const result = [];
    const stack = [...root.children];
    while (stack.length) {
        const node = stack.shift();
        result.push(node);
        stack.unshift(...node.children);
    }
    return result;
};

class FakeElement {
    constructor(tag, className = '') {
        this.tagName = String(tag).toUpperCase();
        this.classes = new Set(String(className).split(/\s+/).filter(Boolean));
        this.attributes = new Map();
        this.dataset = {};
        this.children = [];
        this.parentNode = null;
        this.removed = false;
        this.id = '';
        this.title = '';
        this.eventHandlers = {};
        this.classList = {
            add: (...names) => names.forEach((name) => this.classes.add(name)),
            remove: (...names) => names.forEach((name) => this.classes.delete(name)),
            contains: (name) => this.classes.has(name),
            toggle: (name) => {
                if (this.classes.has(name)) this.classes.delete(name);
                else this.classes.add(name);
            },
        };
        this.style = {
            setProperty: () => {},
            getPropertyValue: () => '',
            getPropertyPriority: () => '',
            removeProperty: () => {},
        };
        this.getBoundingClientRect = () => ({ left: 0, top: 0, width: 10, height: 10 });
    }

    matches(selector) {
        return String(selector).split(',').some((part) => part.trim() &&
            matchChainFrom(this, tokenizeChain(part.trim())));
    }

    closest(selector) {
        let node = this;
        while (node) {
            if (node.matches(selector)) return node;
            node = node.parentNode;
        }
        return null;
    }

    querySelector(selector) {
        return this.querySelectorAll(selector)[0] ?? null;
    }

    querySelectorAll(selector) {
        const alternatives = String(selector).split(',').map(
            (part) => tokenizeChain(part.trim()),
        );
        return descendantsInOrder(this).filter((candidate) =>
            alternatives.some((tokens) => matchChainFrom(candidate, tokens)));
    }

    appendChild(child) {
        this.children.push(child);
        child.parentNode = this;
        return child;
    }

    insertBefore(newNode, reference) {
        let index = reference ? this.children.indexOf(reference) : this.children.length;
        if (index === -1) index = this.children.length;
        this.children.splice(index, 0, newNode);
        newNode.parentNode = this;
        return newNode;
    }

    get firstChild() {
        return this.children[0] ?? null;
    }

    contains(other) {
        let node = other;
        while (node) {
            if (node === this) return true;
            node = node.parentNode;
        }
        return false;
    }

    remove() {
        if (this.parentNode) {
            const index = this.parentNode.children.indexOf(this);
            if (index !== -1) this.parentNode.children.splice(index, 1);
        }
        this.parentNode = null;
        this.removed = true;
    }

    cloneNode(deep) {
        const clone = new FakeElement(this.tagName, [...this.classes].join(' '));
        this.attributes.forEach((value, name) => clone.setAttribute(name, value));
        if (this.id) clone.id = this.id;
        Object.assign(clone.dataset, this.dataset);
        if (deep) this.children.forEach((child) => clone.appendChild(child.cloneNode(true)));
        return clone;
    }

    setAttribute(name, value) {
        this.attributes.set(name, String(value));
        if (name === 'id') this.id = String(value);
        if (/^[a-zA-Z][\w-]*$/.test(name)) this[name] = String(value);
        if (name === 'hidden') this.hidden = true;
    }

    getAttribute(name) {
        return this.attributes.has(name) ? this.attributes.get(name) : null;
    }

    removeAttribute(name) {
        this.attributes.delete(name);
    }

    hasAttribute(name) {
        return this.attributes.has(name);
    }

    addEventListener(name, handler) {
        (this.eventHandlers[name] ??= []).push(handler);
    }

    removeEventListener(name, handler) {
        this.eventHandlers[name] = (this.eventHandlers[name] ?? []).filter((h) => h !== handler);
    }
}

const documentListeners = {};
const body = new FakeElement('body');
const playerScreen = new FakeElement('div', 'playerScreen');
body.appendChild(playerScreen);
const matTable = new FakeElement('ul', 'basic-mat table');
playerScreen.appendChild(matTable);
const playerBoard = new FakeElement('div', 'playerBoard');
matTable.appendChild(playerBoard);

const lanesEl = new FakeElement('ul', 'lanes');
playerBoard.appendChild(lanesEl);
const holoRows = [];
 ['', '', '', ''].forEach((unused, laneIndex) => {
    const lane = new FakeElement('li', 'lane');
    lane.classList.add(['Intelligence', 'Speed', 'Visciousness', 'Resolve'][laneIndex]);
    lanesEl.appendChild(lane);
    const holoRow = new FakeElement('ul', 'hologramRow');
    lane.appendChild(holoRow);
    holoRows.push(holoRow);
});

const deckHand = new FakeElement('div', 'deckHand handContainer');
matTable.appendChild(deckHand);
const handScroll = new FakeElement('div', 'hand-scroll');
deckHand.appendChild(handScroll);
const handList = new FakeElement('ul', 'hand');
handScroll.appendChild(handList);

const makeHandCard = (cardId, cardLane, sourceOrdinal) => {
    const card = new FakeElement('li', 'cardContainer');
    card.setAttribute('tabindex', '0');
    card.setAttribute('draggable', 'true');
    card.dataset.cardLane = String(cardLane);
    card.dataset.sourceLane = '0';
    card.dataset.sourceOrdinal = String(sourceOrdinal);
    const input = new FakeElement('input');
    input.setAttribute('type', 'hidden');
    input.setAttribute('name', 'card_id');
    input.setAttribute('value', String(cardId));
    card.appendChild(input);
    handList.appendChild(card);
    return card;
};
const handA = makeHandCard(301, 1, 1);
const handB = makeHandCard(302, 3, 2);
const handC = makeHandCard(303, 2, 3);
const handCards = [handA, handB, handC];

const endTurnForm = new FakeElement('form', 'cardActionForm end-turn');
playerScreen.appendChild(endTurnForm);
const endTurnButton = new FakeElement('button', 'end-turn');
endTurnForm.appendChild(endTurnButton);
const focusedHandCardInput = new FakeElement('input');
focusedHandCardInput.setAttribute('type', 'hidden');
focusedHandCardInput.setAttribute('name', 'focused_hand_card');
focusedHandCardInput.setAttribute('value', '1');
endTurnForm.appendChild(focusedHandCardInput);

const fakeDocument = {
    documentElement: { contains: () => true },
    querySelector(selector) {
        return body.querySelector(selector);
    },
    querySelectorAll(selector) {
        return body.querySelectorAll(selector);
    },
    getElementById(id) {
        for (const el of descendantsInOrder(body)) {
            if (el.id === id) return el;
        }
        return null;
    },
    createElement: (tag) => new FakeElement(tag),
    createElementNS: () => new FakeElement('svg'),
    addEventListener(event, handler) {
        (documentListeners[event] ??= []).push(handler);
    },
    removeEventListener(event, handler) {
        documentListeners[event] = (documentListeners[event] ?? []).filter((h) => h !== handler);
    },
    hidden: false,
    visibilityState: 'visible',
    body,
    activeElement: null,
};
const turnLimits = new FakeElement('div');
turnLimits.id = 'turnLimits';
turnLimits.dataset = {
    intCount: '2', spdCount: '0', tactics: '0',
    drawn: '0', played: '0', flipped: '0',
    focusedHandCard: '1',
    drawBlockedTitle: 'draw blocked',
    playBlockedTitle: 'play blocked',
    flipBlockedTitle: 'flip blocked',
};
fakeDocument.getElementById = (id) => {
    if (id === 'turnLimits') return turnLimits;
    for (const el of descendantsInOrder(body)) {
        if (el.id === id) return el;
    }
    return null;
};

const cookieWrites = [];
Object.defineProperty(fakeDocument, 'cookie', {
    set(value) { cookieWrites.push(value); },
    get() { return cookieWrites.join('; '); },
});

for (const el of [body, playerScreen, playerBoard, endTurnForm, endTurnButton, ...handCards, ...holoRows]) {
    el.focus = () => { fakeDocument.activeElement = el; };
    el.blur = () => { if (fakeDocument.activeElement === el) fakeDocument.activeElement = body; };
}

global.document = fakeDocument;
global.window = {
    addEventListener() {},
    removeEventListener() {},
    cardDragDrop: null,
    location: { pathname: '/MMM/game/1/board/1/action/' },
};
global.CSS = { escape: (value) => String(value) };
global.MutationObserver = function (handler) {
    this.observe = () => {};
    this.disconnect = () => {};
};

const dragCode = __DRAG_JS__;
eval(dragCode);

(documentListeners['DOMContentLoaded'] || []).forEach((entry) => entry());
const system = global.window.cardDragDrop;
if (!system) throw new Error('cardDragDrop not instantiated');

const keyboardHandlers = documentListeners['keydown'] ?? [];
const clickHandlers = documentListeners['click'] ?? [];

const pressKey = (key, options = {}) => {
    let prevented = false;
    const event = {
        key,
        repeat: options.repeat ?? false,
        target: options.target ?? fakeDocument.activeElement,
        ctrlKey: false,
        altKey: false,
        metaKey: false,
        shiftKey: false,
        preventDefault() { prevented = true; },
    };
    keyboardHandlers.forEach((entry) => entry(event));
    return prevented;
};
const clickCard = (card) => {
    clickHandlers.forEach((entry) => entry({
        type: 'click', button: 0, target: card, clientX: 5, clientY: 5,
    }));
};
const clickDropZone = (laneValue) => {
    const zone = system.dropZones.get(laneValue)?.element;
    (zone?.eventHandlers['click'] ?? []).forEach((handler) => handler({
        type: 'click', button: 0, target: zone, currentTarget: zone,
        clientX: 5, clientY: 5,
        ctrlKey: false, altKey: false, metaKey: false, shiftKey: false,
        preventDefault() {}, stopPropagation() {},
    }));
};
const assert = (label, condition) => {
    if (!condition) throw new Error('FAILED: ' + label);
    console.log('ok: ' + label);
};

const state = () => system.keyboardSelection;
const activeIs = (element) => fakeDocument.activeElement === element;
const parsePlayPayload = (write) => {
    const nameValue = write.split(';', 1)[0];
    const equalsAt = nameValue.indexOf('=');
    return JSON.parse(decodeURIComponent(nameValue.slice(equalsAt + 1)));
};
const playCookieCardId = (write) => write.split(';', 1)[0].split('=')[0];

fakeDocument.activeElement = body;

assert('typing 1 selects the first hand card with a lane preview',
    pressKey('1') && state().selectedCard === handA && state().lanePreviewActive === true && activeIs(handA));
assert('Enter stages the typed selection in its default lane',
    pressKey('Enter') && handA.classList.contains('ghost') && system.staged.plays === 1 && cookieWrites.length === 1);
const typedPayload = parsePlayPayload(cookieWrites[0]);
assert('typed play keeps the 1-based dataset hand ordinal in the cookie',
    playCookieCardId(cookieWrites[0]) === '301' && typedPayload.laneValue === '1' &&
    typedPayload.sourceLane === '0' && typedPayload.sourceOrdinal === '1' &&
    typedPayload.flipFaceUp === false);
assert('the staged play cookie is scoped to the prefixed board path',
    cookieWrites[0].includes(';path=/MMM/game/1/board/1/'));
assert('typed staging kept the 1-based focused input', focusedHandCardInput.value === '1');

fakeDocument.activeElement = body;
clickCard(handC);
assert('mouse click selects the third hand card',
    state().selectedCard === handC && state().mouseSelecting === true && activeIs(handC));
assert('mouse selection hands the focused input the 1-based clicked ordinal',
    focusedHandCardInput.value === '3' && state().digitBuffer === '3');
assert('mouse selection stores the zero-based hand ordinal',
    state().sourceOrdinal === '2' && state().sourceLane === '0');
assert('the hand click alone stages nothing', cookieWrites.length === 1 && handC.classList.contains('ghost') === false);

clickDropZone(1);
assert('lane click stages the mouse play',
    handC.classList.contains('ghost') && handC.dataset.stagedLane === '1' &&
    system.staged.plays === 2 && cookieWrites.length === 2);
const mousePayload = parsePlayPayload(cookieWrites[1]);
assert('lane click after a hand click writes the zero-based hand ordinal',
    playCookieCardId(cookieWrites[1]) === '303' && mousePayload.laneValue === '1' &&
    mousePayload.sourceLane === '0' && mousePayload.sourceOrdinal === '2' &&
    mousePayload.flipFaceUp === false);
assert('staged mouse play clears the selection', state().selectedCard === null);

console.log('hand click then lane click ordinal flow ok');
'''.replace('__DRAG_JS__', repr(drag_js))

        try:
            node_binary = subprocess.run(
                ['node', '--version'],
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            self.skipTest('node binary unavailable; skipping hand click lane click DOM test')
        if node_binary.returncode != 0:
            self.skipTest('node binary unavailable; skipping hand click lane click DOM test')

        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as handle:
            handle.write(harness)
            temp_path = handle.name
        try:
            completed = subprocess.run(
                ['node', temp_path],
                capture_output=True,
                text=True,
                check=False,
            )
        finally:
            os.unlink(temp_path)
        if completed.returncode != 0:
            self.fail(
                'hand click then lane click ordinal harness failed:\n'
                f'stdout={completed.stdout}\nstderr={completed.stderr}'
            )
        self.assertIn('hand click then lane click ordinal flow ok', completed.stdout)

    def test_focus_arrow_lifecycle_via_dom(self):
        import os
        import subprocess
        import tempfile

        static_dir = os.path.join(os.path.dirname(__file__), '..', 'var', 'www', 'static')
        with open(os.path.join(static_dir, 'cardDragDrop.js')) as js_file:
            drag_js = js_file.read()

        harness_parts = [
            'const makeElement = (tag) => ({',
            '    tagName: tag,',
            '    classList: { add() {}, remove() {}, contains() { return false; } },',
            '    children: [],',
            '    parentNode: null,',
            '    setAttribute() {},',
            '    removeAttribute() {},',
            '    appendChild(child) { this.children.push(child); child.parentNode = this; return child; },',
            '    remove() { this.removed = true; },',
            '    querySelector() { return null; },',
            '    querySelectorAll() { return []; },',
            '    addEventListener() {},',
            '    removeEventListener() {},',
            '    focus() {},',
            '    getBoundingClientRect() { return { left: 0, top: 0, width: 10, height: 10 }; },',
            '    contains() { return true; },',
            '});',
            '',
            'const fakePlayerBoard = makeElement("div");',
            'fakePlayerBoard.querySelectorAll = () => [];',
            'fakePlayerBoard.querySelector = () => null;',
            '',
            'const fakePlayerScreen = makeElement("div");',
            'const listeners = {};',
            'fakePlayerScreen.addEventListener = (event, handler, capture) => {',
            '    if (!listeners[event]) listeners[event] = [];',
            '    listeners[event].push({ handler, capture: !!capture });',
            '};',
            'fakePlayerScreen.removeEventListener = (event, handler, capture) => {',
            '    if (!listeners[event]) return;',
            '    listeners[event] = listeners[event].filter(',
            '        (entry) => entry.handler !== handler || entry.capture !== !!capture',
            '    );',
            '};',
            '',
            'const documentListeners = {};',
            'const fakeDocument = {',
            '    listeners: documentListeners,',
            '    documentElement: { contains: () => true },',
            '    querySelector(selector) {',
            "        if (selector === '.playerBoard') return fakePlayerBoard;",
            "        if (selector === '.playerScreen') return fakePlayerScreen;",
            "        if (selector === '.basic-mat.table > .deckHand.handContainer .hand-scroll') return makeElement(\"div\");",
            '        return null;',
            '    },',
            '    querySelectorAll() { return []; },',
            '    getElementById() { return null; },',
            '    createElement: (tag) => makeElement(tag),',
            '    createElementNS: () => makeElement("svg"),',
            '    addEventListener(event, handler, capture) {',
            '        if (!documentListeners[event]) documentListeners[event] = [];',
            '        documentListeners[event].push({ handler, capture: !!capture });',
            '    },',
            '    removeEventListener(event, handler, capture) {',
            '        if (!documentListeners[event]) return;',
            '        documentListeners[event] = documentListeners[event].filter(',
            '            (entry) => entry.handler !== handler || entry.capture !== !!capture',
            '        );',
            '    },',
            '    hidden: false,',
            '    visibilityState: "visible",',
            '    body: makeElement("body"),',
            '    activeElement: null,',
            '};',
            '',
            'const fakeWindow = { addEventListener() {}, removeEventListener() {}, cardDragDrop: null };',
            '',
            'global.document = fakeDocument;',
            'global.window = fakeWindow;',
            'global.MutationObserver = function(handler) { this.observe = () => {}; this.disconnect = () => {}; };',
            '',
            'const dragCode = ' + repr(drag_js) + ';',
            'eval(dragCode);',
            '',
            'const domReadyHandlers = documentListeners["DOMContentLoaded"] || [];',
            'if (domReadyHandlers.length === 0) throw new Error("DOMContentLoaded handler missing");',
            'domReadyHandlers.forEach((entry) => entry.handler());',
            '',
            'const system = global.window.cardDragDrop;',
            'if (!system) throw new Error("cardDragDrop not instantiated");',
            '',
            'const arrowCreated = [];',
            'system._createCurvedArrow = function(source, target) {',
            '    arrowCreated.push({ source, target });',
            '    return makeElement("svg");',
            '};',
            'system._createFocusArrow = function(source, target) {',
            '    const arrow = system._createCurvedArrow(source, target);',
            '    fakeDocument.body.appendChild(arrow);',
            '    source.classList.add("hover");',
            '    target.classList.add("hover");',
            '    return arrow;',
            '};',
            '',
            'const fakeTarget = makeElement("div");',
            'system._focusArrowTarget = () => fakeTarget;',
            '',
            'const fakeCard = makeElement("li");',
            'fakeCard.closest = (selector) => {',
            "    if (selector === '.cardContainer') return fakeCard;",
            "    if (selector === '.playerScreen') return fakePlayerScreen;",
            "    if (selector === '.playerScreen ul.cardRow[title=\"trustedCards\"]') return null;",
            '    return null;',
            '};',
            '',
            'const focusinEntries = listeners["focusin"] || [];',
            'const focusoutEntries = listeners["focusout"] || [];',
            'if (focusinEntries.length === 0) throw new Error("focus delegation not registered");',
            'if (focusinEntries.some((entry) => entry.capture !== true)) throw new Error("focus delegation missing capture phase");',
            '',
            'focusinEntries.forEach((entry) => entry.handler({ type: "focusin", target: fakeCard }));',
            'focusinEntries.forEach((entry) => entry.handler({ type: "focusin", target: fakeCard }));',
            'if (arrowCreated.length !== 1) throw new Error("expected exactly one arrow after duplicate focus, got " + arrowCreated.length);',
            '',
            'focusoutEntries.forEach((entry) => entry.handler({ type: "focusout", target: fakeCard }));',
            'if (system._keyboardSelectionControl._focusArrow !== null) throw new Error("focus arrow should be cleared on focusout");',
            '',
            'focusinEntries.forEach((entry) => entry.handler({ type: "focusin", target: fakeCard }));',
            'if (arrowCreated.length !== 2) throw new Error("expected second arrow after fresh focus, got " + arrowCreated.length);',
            '',
            'focusoutEntries.forEach((entry) => entry.handler({ type: "focusout", target: { closest: () => null } }));',
            'if (arrowCreated.length !== 2) throw new Error("focusout on non-matching source should not affect arrow count");',
            '',
            'system.destroy();',
            'if (listeners["focusin"] && listeners["focusin"].length > 0) throw new Error("destroy did not remove focusin listener");',
            'if (listeners["focusout"] && listeners["focusout"].length > 0) throw new Error("destroy did not remove focusout listener");',
            '',
            'console.log("focus-arrow lifecycle ok");',
            '',
        ]
        harness = '\n'.join(harness_parts)

        try:
            node_binary = subprocess.run(
                ['node', '--version'],
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            self.skipTest('node binary unavailable; skipping focus-arrow lifecycle test')
        if node_binary.returncode != 0:
            self.skipTest('node binary unavailable; skipping focus-arrow lifecycle test')

        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as handle:
            handle.write(harness)
            temp_path = handle.name
        try:
            completed = subprocess.run(
                ['node', temp_path],
                capture_output=True,
                text=True,
                check=False,
            )
        finally:
            os.unlink(temp_path)
        if completed.returncode != 0:
            self.fail(
                'focus arrow lifecycle harness failed:\n'
                f'stdout={completed.stdout}\nstderr={completed.stderr}'
            )
        self.assertIn('focus-arrow lifecycle ok', completed.stdout)

    def test_move_keyboard_selection_refreshes_focus_arrow_via_dom(self):
        import os
        import subprocess
        import tempfile

        static_dir = os.path.join(os.path.dirname(__file__), '..', 'var', 'www', 'static')
        with open(os.path.join(static_dir, 'cardDragDrop.js')) as js_file:
            drag_js = js_file.read()

        harness = r'''
const makeElement = (tag) => {
    const classes = new Set();
    const attributes = new Map();
    const element = {
        tagName: tag,
        classes,
        attributes,
        children: [],
        parentNode: null,
        dataset: {},
        removed: false,
        style: {
            setProperty() {},
            getPropertyValue() { return ''; },
            removeProperty() {},
        },
        classList: {
            add: (...names) => names.forEach((name) => classes.add(name)),
            remove: (...names) => names.forEach((name) => classes.delete(name)),
            contains: (name) => classes.has(name),
        },
        setAttribute(name, value) { attributes.set(name, String(value)); },
        getAttribute(name) { return attributes.has(name) ? attributes.get(name) : null; },
        removeAttribute(name) { attributes.delete(name); },
        hasAttribute(name) { return attributes.has(name); },
        appendChild(child) { element.children.push(child); child.parentNode = element; return child; },
        remove() {
            if (element.parentNode) {
                const index = element.parentNode.children.indexOf(element);
                if (index !== -1) element.parentNode.children.splice(index, 1);
            }
            element.parentNode = null;
            element.removed = true;
        },
        closest(selector) {
            const tagMatch = selector.match(/^[a-zA-Z]+/);
            const wantedClasses = (selector.match(/\.([a-zA-Z-]+)/g) || []).map((cls) => cls.slice(1));
            let node = element;
            while (node) {
                const tagOk = !tagMatch || node.tagName.toLowerCase() === tagMatch[0].toLowerCase();
                const classesOk = wantedClasses.every(
                    (name) => node.classList && node.classList.contains(name)
                );
                if (tagOk && classesOk) return node;
                node = node.parentNode;
            }
            return null;
        },
        querySelector(selector) {
            if (!selector.startsWith('.')) return null;
            const wanted = selector.slice(1).trim();
            const stack = [...element.children];
            while (stack.length) {
                const node = stack.shift();
                if (node.classList && node.classList.contains(wanted)) return node;
                stack.push(...node.children);
            }
            return null;
        },
        querySelectorAll(selector) {
            const wanted = selector.split(',').map((part) => part.trim().split('[')[0]);
            const results = [];
            const stack = [...element.children];
            while (stack.length) {
                const node = stack.shift();
                if (wanted.some((w) => w === node.tagName ||
                    (w.startsWith('.') && node.classList.contains(w.slice(1))))) results.push(node);
                stack.push(...node.children);
            }
            return results;
        },
        addEventListener() {},
        removeEventListener() {},
        focus() {},
        getBoundingClientRect() { return { left: 0, top: 0, width: 10, height: 10 }; },
        contains() { return true; },
        cloneNode(deep) {
            const clone = makeElement(element.tagName);
            classes.forEach((name) => clone.classList.add(name));
            attributes.forEach((value, name) => clone.setAttribute(name, value));
            Object.assign(clone.dataset, element.dataset);
            if (deep) element.children.forEach((child) => clone.appendChild(child.cloneNode(true)));
            return clone;
        },
    };
    return element;
};

const fakePlayerBoard = makeElement('div');
const fakePlayerScreen = makeElement('div');
const listeners = {};
fakePlayerScreen.addEventListener = (event, handler, capture) => {
    if (!listeners[event]) listeners[event] = [];
    listeners[event].push({ handler, capture: !!capture });
};
fakePlayerScreen.removeEventListener = (event, handler, capture) => {
    if (!listeners[event]) return;
    listeners[event] = listeners[event].filter(
        (entry) => entry.handler !== handler || entry.capture !== !!capture
    );
};

const lanes = [1, 2, 3, 4].map(() => {
    const lane = makeElement('li');
    lane.classList.add('lane');
    return lane;
});
const holoRows = lanes.map((lane) => {
    const row = makeElement('ul');
    row.classList.add('hologramRow');
    lane.appendChild(row);
    return row;
});
fakePlayerBoard.querySelectorAll = (selector) => {
    if (selector === ':scope > ul.lanes > li.lane') return lanes;
    return [];
};

const handCard = makeElement('li');
handCard.classList.add('cardContainer');
handCard.setAttribute('draggable', 'true');
handCard.dataset.cardLane = '1';
const cardIdInput = makeElement('input');
cardIdInput.type = 'hidden';
cardIdInput.value = '101';
handCard.appendChild(cardIdInput);
handCard.closest = (selector) => {
    if (selector === '.cardContainer') return handCard;
    if (selector === '.playerScreen .deckHand') return makeElement('div');
    return null;
};
handCard.matches = (selector) => selector === 'li.cardContainer';

const documentListeners = {};
const fakeDocument = {
    listeners: documentListeners,
    documentElement: { contains: () => true },
    querySelector(selector) {
        if (selector === '.playerBoard') return fakePlayerBoard;
        if (selector === '.playerScreen') return fakePlayerScreen;
        if (selector === '.basic-mat.table > .deckHand.handContainer .hand-scroll') return makeElement('div');
        const sourceMatch = selector.match(/data-source-card-id="([^"]+)"/);
        if (sourceMatch) {
            const holograms = holoRows.flatMap((row) => row.children);
            return holograms.find((holo) =>
                holo.classList.contains('keyboard-preview') &&
                holo.dataset.keyboardPreview === 'true' &&
                holo.dataset.sourceCardId === sourceMatch[1]
            ) || null;
        }
        return null;
    },
    querySelectorAll(selector) {
        if (selector.includes('li.cardContainer')) return [handCard];
        return [];
    },
    getElementById() { return null; },
    createElement: (tag) => makeElement(tag),
    createElementNS: () => makeElement('svg'),
    addEventListener(event, handler, capture) {
        if (!documentListeners[event]) documentListeners[event] = [];
        documentListeners[event].push({ handler, capture: !!capture });
    },
    removeEventListener(event, handler, capture) {
        if (!documentListeners[event]) return;
        documentListeners[event] = documentListeners[event].filter(
            (entry) => entry.handler !== handler || entry.capture !== !!capture
        );
    },
    hidden: false,
    visibilityState: 'visible',
    body: makeElement('body'),
    activeElement: null,
};

const fakeWindow = { addEventListener() {}, removeEventListener() {}, cardDragDrop: null };

global.document = fakeDocument;
global.window = fakeWindow;
global.CSS = { escape: (value) => String(value).replace(/"/g, '\\"') };
global.MutationObserver = function (handler) { this.observe = () => {}; this.disconnect = () => {}; };

const dragCode = __DRAG_JS__;
eval(dragCode);

const domReadyHandlers = documentListeners['DOMContentLoaded'] || [];
if (domReadyHandlers.length === 0) throw new Error('DOMContentLoaded handler missing');
domReadyHandlers.forEach((entry) => entry.handler());

const system = global.window.cardDragDrop;
if (!system) throw new Error('cardDragDrop not instantiated');

const arrowTargets = [];
const realCreateCurvedArrow = system._createCurvedArrow.bind(system);
system._createCurvedArrow = (source, target) => {
    arrowTargets.push(target);
    return realCreateCurvedArrow(source, target);
};

const bodyArrows = () => fakeDocument.body.children.filter(
    (child) => child.classList && child.classList.contains('hologram-arrow')
);

const pressKey = (key) => {
    let prevented = false;
    const event = { key, repeat: false, target: handCard, preventDefault() { prevented = true; } };
    (documentListeners['keydown'] || []).forEach((entry) => entry.handler(event));
    return prevented;
};

const fireFocusIn = () => {
    (listeners['focusin'] || []).forEach((entry) => entry.handler({ type: 'focusin', target: handCard }));
};

if (!pressKey('1')) throw new Error('digit selection did not preventDefault');
const selection = system.keyboardSelection;
if (!selection.selectedCard) throw new Error('digit did not select hand card');
if (selection.currentLane !== 1) throw new Error('typed selection landed in lane ' + selection.currentLane);
const oldHologram = selection.hologram;
if (oldHologram.parentNode !== holoRows[0]) throw new Error('hologram not appended to lane 1 row');

fireFocusIn();
if (arrowTargets.length !== 1) throw new Error('expected 1 arrow after focus, got ' + arrowTargets.length);
const initialClone = oldHologram.querySelector('.cardContainer');
if (arrowTargets[0] !== initialClone) throw new Error('initial arrow does not target the clone');
if (bodyArrows().length !== 1) throw new Error('expected exactly 1 arrow svg after focus');
if (!initialClone.classList.contains('hover')) throw new Error('clone missing hover class');

if (!pressKey('ArrowRight')) throw new Error('arrow lane move did not preventDefault');
if (system.keyboardSelection.currentLane !== 2) {
    throw new Error('expected lane 2 after ArrowRight, got ' + system.keyboardSelection.currentLane);
}
let newHologram = system.keyboardSelection.hologram;
if (newHologram === oldHologram) throw new Error('lane move did not rebuild the hologram');
if (newHologram.parentNode !== holoRows[1]) throw new Error('new hologram not in lane 2 row');
if (oldHologram.parentNode !== null || !oldHologram.removed) throw new Error('old hologram still attached');

if (arrowTargets.length !== 2) throw new Error('expected 2 arrows after lane move, got ' + arrowTargets.length);
let newClone = newHologram.querySelector('.cardContainer');
if (arrowTargets[1] !== newClone) throw new Error('refreshed arrow does not target the new clone');
if (system._keyboardSelectionControl._focusArrow.target !== newClone) {
    throw new Error('stored arrow target is not the current clone');
}
if (system._keyboardSelectionControl._focusArrow.source !== handCard) {
    throw new Error('stored arrow source is not the selected hand card');
}
if (bodyArrows().length !== 1) {
    throw new Error('expected exactly 1 arrow svg after lane move, got ' + bodyArrows().length);
}
if (!newClone.classList.contains('hover')) throw new Error('new clone missing hover class');

if (!pressKey('ArrowDown')) throw new Error('second lane move did not preventDefault');
if (system.keyboardSelection.currentLane !== 3) {
    throw new Error('expected lane 3 after ArrowDown, got ' + system.keyboardSelection.currentLane);
}
newHologram = system.keyboardSelection.hologram;
if (newHologram.parentNode !== holoRows[2]) throw new Error('second hologram not in lane 3 row');
if (arrowTargets.length !== 3) throw new Error('expected 3 arrows after second move, got ' + arrowTargets.length);
newClone = newHologram.querySelector('.cardContainer');
if (system._keyboardSelectionControl._focusArrow.target !== newClone) {
    throw new Error('stored arrow target did not follow the second lane move');
}
if (bodyArrows().length !== 1) {
    throw new Error('expected exactly 1 arrow svg after second lane move, got ' + bodyArrows().length);
}

system.destroy();
if (bodyArrows().length !== 0) throw new Error('destroy left an arrow svg in the body');

console.log('move-keyboard-selection arrow refresh ok');
'''.replace('__DRAG_JS__', repr(drag_js))

        try:
            node_binary = subprocess.run(
                ['node', '--version'],
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            self.skipTest('node binary unavailable; skipping keyboard lane-move arrow test')
        if node_binary.returncode != 0:
            self.skipTest('node binary unavailable; skipping keyboard lane-move arrow test')

        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as handle:
            handle.write(harness)
            temp_path = handle.name
        try:
            completed = subprocess.run(
                ['node', temp_path],
                capture_output=True,
                text=True,
                check=False,
            )
        finally:
            os.unlink(temp_path)
        if completed.returncode != 0:
            self.fail(
                'keyboard lane-move arrow harness failed:\n'
                f'stdout={completed.stdout}\nstderr={completed.stderr}'
            )
        self.assertIn('move-keyboard-selection arrow refresh ok', completed.stdout)

    def test_keyboard_flow_after_escape_cancellation_via_dom(self):
        import os
        import subprocess
        import tempfile

        static_dir = os.path.join(os.path.dirname(__file__), '..', 'var', 'www', 'static')
        with open(os.path.join(static_dir, 'cardDragDrop.js')) as js_file:
            drag_js = js_file.read()

        harness = r'''
const matchPart = (el, part) => {
    if (!el || !el.tagName) return false;
    const tagMatch = part.match(/^[a-zA-Z][\w-]*/);
    if (tagMatch && el.tagName.toLowerCase() !== tagMatch[0].toLowerCase()) return false;
    const idMatch = part.match(/#([\w-]+)/);
    if (idMatch && (el.id || '') !== idMatch[1]) return false;
    for (const cls of part.match(/\.([\w-]+)/g) || []) {
        if (!el.classList || !el.classList.contains(cls.slice(1))) return false;
    }
    const attrRe = /\[([\w-]+)(?:="([^"]*)")?\]/g;
    let match;
    while ((match = attrRe.exec(part))) {
        const value = el.getAttribute ? el.getAttribute(match[1]) : null;
        if (match[2] === undefined) {
            if (value === null) return false;
        } else if (String(value) !== match[2]) return false;
    }
    const notRe = /:not\(\.([\w-]+)\)/g;
    while ((match = notRe.exec(part))) {
        if (el.classList && el.classList.contains(match[1])) return false;
    }
    if (part.replace(/:not\([^)]*\)/g, '').includes(':')) return false;
    return true;
};

const matchChainFrom = (el, tokens) => {
    const last = tokens[tokens.length - 1];
    if (!matchPart(el, last.part)) return false;
    if (tokens.length === 1) return true;
    const rest = tokens.slice(0, -1);
    if (last.combinator === '>') {
        return Boolean(el.parentNode) && matchChainFrom(el.parentNode, rest);
    }
    let node = el.parentNode;
    while (node) {
        if (matchChainFrom(node, rest)) return true;
        node = node.parentNode;
    }
    return false;
};

const tokenizeChain = (chain) => {
    const tokens = [];
    const re = /(\s*>\s*|\s+)?([^>\s]+)/g;
    let match;
    while ((match = re.exec(chain)) !== null) {
        let combinator = null;
        if (match[1] && match[1].includes('>')) combinator = '>';
        else if (match[1] && match[1].trim() !== '') combinator = ' ';
        tokens.push({ part: match[2], combinator });
    }
    if (tokens.length > 0 && tokens[0].part === ':scope') {
        const [head, ...rest] = tokens;
        rest[0].combinator = '>';
        return rest;
    }
    return tokens;
};

const descendantsInOrder = (root) => {
    const result = [];
    const stack = [...root.children];
    while (stack.length) {
        const node = stack.shift();
        result.push(node);
        stack.unshift(...node.children);
    }
    return result;
};

class FakeElement {
    constructor(tag, className = '') {
        this.tagName = String(tag).toUpperCase();
        this.classes = new Set(String(className).split(/\s+/).filter(Boolean));
        this.attributes = new Map();
        this.dataset = {};
        this.children = [];
        this.parentNode = null;
        this.removed = false;
        this.id = '';
        this.title = '';
        this.eventHandlers = {};
        this.classList = {
            add: (...names) => names.forEach((name) => this.classes.add(name)),
            remove: (...names) => names.forEach((name) => this.classes.delete(name)),
            contains: (name) => this.classes.has(name),
            toggle: (name) => {
                if (this.classes.has(name)) this.classes.delete(name);
                else this.classes.add(name);
            },
        };
        this.style = {
            setProperty: () => {},
            getPropertyValue: () => '',
            getPropertyPriority: () => '',
            removeProperty: () => {},
        };
        this.getBoundingClientRect = () => ({ left: 0, top: 0, width: 10, height: 10 });
    }

    matches(selector) {
        return String(selector).split(',').some((part) => part.trim() &&
            matchChainFrom(this, tokenizeChain(part.trim())));
    }

    closest(selector) {
        let node = this;
        while (node) {
            if (node.matches(selector)) return node;
            node = node.parentNode;
        }
        return null;
    }

    querySelector(selector) {
        return this.querySelectorAll(selector)[0] ?? null;
    }

    querySelectorAll(selector) {
        const alternatives = String(selector).split(',').map(
            (part) => tokenizeChain(part.trim()),
        );
        return descendantsInOrder(this).filter((candidate) =>
            alternatives.some((tokens) => matchChainFrom(candidate, tokens)));
    }

    appendChild(child) {
        this.children.push(child);
        child.parentNode = this;
        return child;
    }

    insertBefore(newNode, reference) {
        let index = reference ? this.children.indexOf(reference) : this.children.length;
        if (index === -1) index = this.children.length;
        this.children.splice(index, 0, newNode);
        newNode.parentNode = this;
        return newNode;
    }

    get firstChild() {
        return this.children[0] ?? null;
    }

    contains(other) {
        let node = other;
        while (node) {
            if (node === this) return true;
            node = node.parentNode;
        }
        return false;
    }

    remove() {
        if (this.parentNode) {
            const index = this.parentNode.children.indexOf(this);
            if (index !== -1) this.parentNode.children.splice(index, 1);
        }
        this.parentNode = null;
        this.removed = true;
    }

    setAttribute(name, value) {
        this.attributes.set(name, String(value));
        if (name === 'id') this.id = String(value);
        if (/^[a-zA-Z][\w-]*$/.test(name)) this[name] = String(value);
        if (name === 'hidden') this.hidden = true;
    }

    getAttribute(name) {
        return this.attributes.has(name) ? this.attributes.get(name) : null;
    }

    removeAttribute(name) {
        this.attributes.delete(name);
    }

    hasAttribute(name) {
        return this.attributes.has(name);
    }

    addEventListener(name, handler) {
        (this.eventHandlers[name] ??= []).push(handler);
    }

    removeEventListener(name, handler) {
        this.eventHandlers[name] = (this.eventHandlers[name] ?? []).filter((h) => h !== handler);
    }

    cloneNode(deep) {
        const clone = new FakeElement(this.tagName, [...this.classes].join(' '));
        this.attributes.forEach((value, name) => clone.setAttribute(name, value));
        if (this.id) clone.id = this.id;
        Object.assign(clone.dataset, this.dataset);
        if (deep) this.children.forEach((child) => clone.appendChild(child.cloneNode(true)));
        return clone;
    }
}

const documentListeners = {};
const body = new FakeElement('body');
const playerScreen = new FakeElement('div', 'playerScreen');
body.appendChild(playerScreen);
const matTable = new FakeElement('ul', 'basic-mat table');
playerScreen.appendChild(matTable);
const playerBoard = new FakeElement('div', 'playerBoard');
matTable.appendChild(playerBoard);

const lanesEl = new FakeElement('ul', 'lanes');
playerBoard.appendChild(lanesEl);
const holoRows = [];
const fieldCards = [];
 ['', '', '', ''].forEach((unused, laneIndex) => {
    const lane = new FakeElement('li', 'lane');
    lane.classList.add(['Intelligence', 'Speed', 'Visciousness', 'Resolve'][laneIndex]);
    lanesEl.appendChild(lane);
    const fieldCard = new FakeElement('li', 'cardContainer');
    fieldCard.setAttribute('tabindex', '0');
    fieldCard.dataset.cardLane = String(laneIndex + 1);
    const fieldId = new FakeElement('input');
    fieldId.setAttribute('type', 'hidden');
    fieldId.setAttribute('name', 'card_id');
    fieldId.setAttribute('value', `500${laneIndex + 1}`);
    fieldCard.appendChild(fieldId);
    lane.appendChild(fieldCard);
    fieldCards.push(fieldCard);
    const holoRow = new FakeElement('ul', 'hologramRow');
    lane.appendChild(holoRow);
    holoRows.push(holoRow);
});

const deckHand = new FakeElement('div', 'deckHand handContainer');
matTable.appendChild(deckHand);
const handScroll = new FakeElement('div', 'hand-scroll');
deckHand.appendChild(handScroll);
const handList = new FakeElement('ul', 'hand');
handScroll.appendChild(handList);

const makeHandCard = (cardId, lane) => {
    const card = new FakeElement('li', 'cardContainer');
    card.setAttribute('tabindex', '0');
    card.setAttribute('draggable', 'true');
    card.dataset.cardLane = String(lane);
    card.dataset.sourceLane = '0';
    const input = new FakeElement('input');
    input.setAttribute('type', 'hidden');
    input.setAttribute('name', 'card_id');
    input.setAttribute('value', String(cardId));
    card.appendChild(input);
    handList.appendChild(card);
    return card;
};
const handA = makeHandCard(201, 2);
const handB = makeHandCard(202, 3);
const handC = makeHandCard(203, 1);
const handCards = [handA, handB, handC];

const endTurnForm = new FakeElement('form', 'cardActionForm end-turn');
playerScreen.appendChild(endTurnForm);
const endTurnButton = new FakeElement('button', 'end-turn');
endTurnForm.appendChild(endTurnButton);
const focusedHandCardInput = new FakeElement('input');
focusedHandCardInput.setAttribute('type', 'hidden');
focusedHandCardInput.setAttribute('name', 'focused_hand_card');
focusedHandCardInput.setAttribute('value', '1');
endTurnForm.appendChild(focusedHandCardInput);

const fakeDocument = {
    documentElement: { contains: () => true },
    querySelector(selector) {
        return body.querySelector(selector);
    },
    querySelectorAll(selector) {
        return body.querySelectorAll(selector);
    },
    getElementById(id) {
        for (const el of descendantsInOrder(body)) {
            if (el.id === id) return el;
        }
        return null;
    },
    createElement: (tag) => new FakeElement(tag),
    createElementNS: () => new FakeElement('svg'),
    addEventListener(event, handler) {
        (documentListeners[event] ??= []).push(handler);
    },
    removeEventListener(event, handler) {
        documentListeners[event] = (documentListeners[event] ?? []).filter((h) => h !== handler);
    },
    hidden: false,
    visibilityState: 'visible',
    body,
    activeElement: null,
};
const turnLimits = new FakeElement('div');
turnLimits.id = 'turnLimits';
turnLimits.dataset = {
    intCount: '2', spdCount: '0', tactics: '0',
    drawn: '0', played: '0', flipped: '0',
    focusedHandCard: '1',
};
fakeDocument.getElementById = (id) => {
    if (id === 'turnLimits') return turnLimits;
    for (const el of descendantsInOrder(body)) {
        if (el.id === id) return el;
    }
    return null;
};

for (const el of [body, playerScreen, playerBoard, endTurnForm, endTurnButton, ...handCards, ...fieldCards, ...holoRows]) {
    el.focus = () => { fakeDocument.activeElement = el; };
    el.blur = () => { if (fakeDocument.activeElement === el) fakeDocument.activeElement = body; };
}

global.document = fakeDocument;
global.window = {
    addEventListener() {},
    removeEventListener() {},
    cardDragDrop: null,
    location: { pathname: '/x/action' },
    setTimeout() { return 0; },
    clearTimeout() {},
};
global.CSS = { escape: (value) => String(value) };
global.MutationObserver = function (handler) {
    this.observe = () => {};
    this.disconnect = () => {};
};

const dragCode = __DRAG_JS__;
eval(dragCode);

(documentListeners['DOMContentLoaded'] || []).forEach((entry) => entry());
const system = global.window.cardDragDrop;
if (!system) throw new Error('cardDragDrop not instantiated');

const keyboardHandlers = documentListeners['keydown'] ?? [];
const clickHandlers = documentListeners['click'] ?? [];

const pressKey = (key, options = {}) => {
    let prevented = false;
    const event = {
        key,
        repeat: options.repeat ?? false,
        target: options.target ?? fakeDocument.activeElement,
        ctrlKey: false,
        altKey: false,
        metaKey: false,
        shiftKey: false,
        preventDefault() { prevented = true; },
    };
    keyboardHandlers.forEach((entry) => entry(event));
    return prevented;
};
const clickCard = (card) => {
    clickHandlers.forEach((entry) => entry({
        type: 'click', button: 0, target: card, clientX: 5, clientY: 5,
    }));
};
const assert = (label, condition) => {
    if (!condition) throw new Error('FAILED: ' + label);
    console.log('ok: ' + label);
};

const state = () => system.keyboardSelection;
const stagedClones = () => holoRows.flatMap((row) => row.children);
const activeIs = (element) => fakeDocument.activeElement === element;

fakeDocument.activeElement = body;

assert('typing digit 1 selects card A', pressKey('1') && state().selectedCard === handA && activeIs(handA));
assert('hand selection writes clone into lane 2 row', stagedClones().length === 1 && stagedClones()[0].parentNode === holoRows[1]);
assert('selection ordinal lands in hidden input', focusedHandCardInput.value === '1');
pressKey('0');
assert('cancel keeps focus but clears selection', state().selectedCard === null && activeIs(handA));
assert('ArrowUp focuses first field card', pressKey('ArrowUp') && activeIs(fieldCards[0]) && state().selectedCard === null);
assert('ArrowDown from field re-selects persisted hand slot', pressKey('ArrowDown') && state().selectedCard === handA && activeIs(handA));
assert('Escape clears selection and restores focus', pressKey('Escape') && state().selectedCard === null && state().digitBuffer === '' && activeIs(handA));
assert('clone removed after Escape', stagedClones().length === 0);
assert('Enter re-selects the focused hand card', pressKey('Enter') && state().selectedCard === handA);
assert('each selection keeps exactly one clone', stagedClones().length === 1);
assert('Escape again keeps focus', pressKey('Escape') && activeIs(handA));
assert('Space re-selects the focused hand card', pressKey(' ') && state().selectedCard === handA);
pressKey('Escape');
assert('ArrowRight cycles to the next hand card', pressKey('ArrowRight') && state().selectedCard === handB && activeIs(handB));
assert('cycling writes the playable ordinal to the hidden input', focusedHandCardInput.value === '2');
pressKey('Escape');
assert('ArrowLeft cycles back to the previous hand card', pressKey('ArrowLeft') && state().selectedCard === handA && activeIs(handA));
pressKey('Escape');
fakeDocument.activeElement = handC;
assert('ArrowRight from the last hand card focuses the end turn button', pressKey('ArrowRight') && activeIs(endTurnButton) && state().selectedCard === null);
fakeDocument.activeElement = handA;
pressKey('ArrowLeft');
assert('ArrowLeft from the first hand card selects no card without a draw button',
    state().selectedCard === null && activeIs(handA));
assert('ArrowUp from the hand focuses field cards again', pressKey('ArrowUp') && activeIs(fieldCards[0]) && state().selectedCard === null);
fakeDocument.activeElement = handA;
assert('ArrowDown from the hand focuses the end turn button', pressKey('ArrowDown') && activeIs(endTurnButton) && state().selectedCard === null);

clickCard(handA);
assert('mouse click selects card A', state().selectedCard === handA && activeIs(handA));
assert('Escape cancels the mouse selection and keeps focus',
    pressKey('Escape') && state().selectedCard === null && state().mouseSelecting === false && activeIs(handA));
assert('mouse preview cursor removed after Escape',
    fakeDocument.body.querySelectorAll('#mousePreviewCursor').length === 0);
assert('Enter re-selects after mouse Escape', pressKey('Enter') && state().selectedCard === handA);
pressKey('Escape');
assert('ArrowRight resumes the same cycle from the focused card',
    pressKey('ArrowRight') && state().selectedCard === handB);
pressKey('Escape');
fakeDocument.activeElement = endTurnButton;
pressKey('Enter');
assert('focus on the end turn button does not re-select a hand card via Enter', state().selectedCard === null);

console.log('keyboard flow after escape cancellation ok');
'''.replace('__DRAG_JS__', repr(drag_js))

        try:
            node_binary = subprocess.run(
                ['node', '--version'],
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            self.skipTest('node binary unavailable; skipping keyboard flow DOM test')
        if node_binary.returncode != 0:
            self.skipTest('node binary unavailable; skipping keyboard flow DOM test')

        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as handle:
            handle.write(harness)
            temp_path = handle.name
        try:
            completed = subprocess.run(
                ['node', temp_path],
                capture_output=True,
                text=True,
                check=False,
            )
        finally:
            os.unlink(temp_path)
        if completed.returncode != 0:
            self.fail(
                'keyboard flow after escape harness failed:\n'
                f'stdout={completed.stdout}\nstderr={completed.stderr}'
            )
        self.assertIn('keyboard flow after escape cancellation ok', completed.stdout)

    def test_reselection_after_escape_recreates_focus_arrow_via_dom(self):
        import os
        import subprocess
        import tempfile

        static_dir = os.path.join(os.path.dirname(__file__), '..', 'var', 'www', 'static')
        with open(os.path.join(static_dir, 'cardDragDrop.js')) as js_file:
            drag_js = js_file.read()

        harness = r'''
const matchPart = (el, part) => {
    if (!el || !el.tagName) return false;
    const tagMatch = part.match(/^[a-zA-Z][\w-]*/);
    if (tagMatch && el.tagName.toLowerCase() !== tagMatch[0].toLowerCase()) return false;
    const idMatch = part.match(/#([\w-]+)/);
    if (idMatch && (el.id || '') !== idMatch[1]) return false;
    for (const cls of part.match(/\.([\w-]+)/g) || []) {
        if (!el.classList || !el.classList.contains(cls.slice(1))) return false;
    }
    const attrRe = /\[([\w-]+)(?:="([^"]*)")?\]/g;
    let match;
    while ((match = attrRe.exec(part))) {
        const value = el.getAttribute ? el.getAttribute(match[1]) : null;
        if (match[2] === undefined) {
            if (value === null) return false;
        } else if (String(value) !== match[2]) return false;
    }
    if (part.replace(/:not\([^)]*\)/g, '').includes(':')) return false;
    return true;
};

const matchChainFrom = (el, tokens) => {
    const last = tokens[tokens.length - 1];
    if (!matchPart(el, last.part)) return false;
    if (tokens.length === 1) return true;
    const rest = tokens.slice(0, -1);
    if (last.combinator === '>') {
        return Boolean(el.parentNode) && matchChainFrom(el.parentNode, rest);
    }
    let node = el.parentNode;
    while (node) {
        if (matchChainFrom(node, rest)) return true;
        node = node.parentNode;
    }
    return false;
};

const tokenizeChain = (chain) => {
    const tokens = [];
    const re = /(\s*>\s*|\s+)?([^>\s]+)/g;
    let match;
    while ((match = re.exec(chain)) !== null) {
        let combinator = null;
        if (match[1] && match[1].includes('>')) combinator = '>';
        else if (match[1] && match[1].trim() !== '') combinator = ' ';
        tokens.push({ part: match[2], combinator });
    }
    if (tokens.length > 0 && tokens[0].part === ':scope') {
        const [head, ...rest] = tokens;
        rest[0].combinator = '>';
        return rest;
    }
    return tokens;
};

const descendantsInOrder = (root) => {
    const result = [];
    const stack = [...root.children];
    while (stack.length) {
        const node = stack.shift();
        result.push(node);
        stack.unshift(...node.children);
    }
    return result;
};

const kebab = (prop) => String(prop).replace(/[A-Z]/g, (char) => '-' + char.toLowerCase());

class FakeElement {
    constructor(tag, className = '') {
        this.tagName = String(tag).toUpperCase();
        this.classes = new Set(String(className).split(/\s+/).filter(Boolean));
        this.attributes = new Map();
        this.children = [];
        this.parentNode = null;
        this.removed = false;
        this.id = '';
        this.title = '';
        this.eventHandlers = {};
        this.classList = {
            add: (...names) => names.forEach((name) => this.classes.add(name)),
            remove: (...names) => names.forEach((name) => this.classes.delete(name)),
            contains: (name) => this.classes.has(name),
            toggle: (name) => {
                if (this.classes.has(name)) this.classes.delete(name);
                else this.classes.add(name);
            },
        };
        this.style = {
            setProperty: () => {},
            getPropertyValue: () => '',
            getPropertyPriority: () => '',
            removeProperty: () => {},
        };
        this.getBoundingClientRect = () => ({ left: 0, top: 0, width: 10, height: 10 });
        const element = this;
        this.dataset = new Proxy({}, {
            set(target, prop, value) {
                element.setAttribute('data-' + kebab(prop), String(value));
                return true;
            },
            get(target, prop) {
                const value = element.getAttribute('data-' + kebab(prop));
                return value === null ? undefined : value;
            },
            has(target, prop) {
                return element.getAttribute('data-' + kebab(prop)) !== null;
            },
            deleteProperty(target, prop) {
                element.removeAttribute('data-' + kebab(prop));
                return true;
            },
        });
    }

    matches(selector) {
        return String(selector).split(',').some((part) => part.trim() &&
            matchChainFrom(this, tokenizeChain(part.trim())));
    }

    closest(selector) {
        let node = this;
        while (node) {
            if (node.matches(selector)) return node;
            node = node.parentNode;
        }
        return null;
    }

    querySelector(selector) {
        return this.querySelectorAll(selector)[0] ?? null;
    }

    querySelectorAll(selector) {
        const alternatives = String(selector).split(',').map(
            (part) => tokenizeChain(part.trim()),
        );
        return descendantsInOrder(this).filter((candidate) =>
            alternatives.some((tokens) => matchChainFrom(candidate, tokens)));
    }

    appendChild(child) {
        this.children.push(child);
        child.parentNode = this;
        return child;
    }

    get firstChild() {
        return this.children[0] ?? null;
    }

    contains(other) {
        let node = other;
        while (node) {
            if (node === this) return true;
            node = node.parentNode;
        }
        return false;
    }

    remove() {
        if (this.parentNode) {
            const index = this.parentNode.children.indexOf(this);
            if (index !== -1) this.parentNode.children.splice(index, 1);
        }
        this.parentNode = null;
        this.removed = true;
    }

    setAttribute(name, value) {
        this.attributes.set(name, String(value));
        if (name === 'id') this.id = String(value);
        if (name === 'title') this.title = String(value);
        if (/^[a-zA-Z][\w-]*$/.test(name)) this[name] = String(value);
        if (name === 'hidden') this.hidden = true;
    }

    getAttribute(name) {
        return this.attributes.has(name) ? this.attributes.get(name) : null;
    }

    removeAttribute(name) {
        this.attributes.delete(name);
    }

    hasAttribute(name) {
        return this.attributes.has(name);
    }

    addEventListener(name, handler) {
        (this.eventHandlers[name] ??= []).push(handler);
    }

    removeEventListener(name, handler) {
        this.eventHandlers[name] = (this.eventHandlers[name] ?? []).filter((h) => h !== handler);
    }

    cloneNode(deep) {
        const clone = new FakeElement(this.tagName, [...this.classes].join(' '));
        this.attributes.forEach((value, name) => clone.setAttribute(name, value));
        if (this.id) clone.id = this.id;
        if (deep) this.children.forEach((child) => clone.appendChild(child.cloneNode(true)));
        return clone;
    }
}

class FakeSvgElement extends FakeElement {
    constructor() {
        super('svg');
        this.classList.add('hologram-arrow');
        this.children = [];
    }
}

const documentListeners = {};
const body = new FakeElement('body');
const playerScreen = new FakeElement('div', 'playerScreen');
body.appendChild(playerScreen);
const matTable = new FakeElement('ul', 'basic-mat table');
playerScreen.appendChild(matTable);
const playerBoard = new FakeElement('div', 'playerBoard');
matTable.appendChild(playerBoard);

const screenFocusListeners = { focusin: [], focusout: [] };
playerScreen.addEventListener = (name, handler, capture) => {
    if (name === 'focusin' || name === 'focusout') {
        screenFocusListeners[name].push({ handler, capture: !!capture });
        return;
    }
    (playerScreen.eventHandlers[name] ??= []).push(handler);
};
playerScreen.removeEventListener = (name, handler, capture) => {
    if (name === 'focusin' || name === 'focusout') {
        screenFocusListeners[name] = screenFocusListeners[name].filter(
            (entry) => entry.handler !== handler || entry.capture !== !!capture);
        return;
    }
    playerScreen.eventHandlers[name] = (playerScreen.eventHandlers[name] ?? [])
        .filter((h) => h !== handler);
};

const lanesEl = new FakeElement('ul', 'lanes');
playerBoard.appendChild(lanesEl);
const holoRows = [];
 ['', '', '', ''].forEach((unused, laneIndex) => {
    const lane = new FakeElement('li', 'lane');
    lane.classList.add(['Intelligence', 'Speed', 'Visciousness', 'Resolve'][laneIndex]);
    lanesEl.appendChild(lane);
    const holoRow = new FakeElement('ul', 'hologramRow');
    lane.appendChild(holoRow);
    holoRows.push(holoRow);
});

const deckHand = new FakeElement('div', 'deckHand handContainer');
matTable.appendChild(deckHand);
const handScroll = new FakeElement('div', 'hand-scroll');
deckHand.appendChild(handScroll);
const handList = new FakeElement('ul', 'hand');
handScroll.appendChild(handList);

const makeHandCard = (cardId, lane) => {
    const card = new FakeElement('li', 'cardContainer');
    card.setAttribute('tabindex', '0');
    card.setAttribute('draggable', 'true');
    card.dataset.cardLane = String(lane);
    card.dataset.sourceLane = '0';
    const input = new FakeElement('input');
    input.setAttribute('type', 'hidden');
    input.setAttribute('name', 'card_id');
    input.setAttribute('value', String(cardId));
    card.appendChild(input);
    handList.appendChild(card);
    return card;
};
const handA = makeHandCard(201, 2);
const handB = makeHandCard(202, 3);
const handCards = [handA, handB];

const endTurnForm = new FakeElement('form', 'cardActionForm end-turn');
playerScreen.appendChild(endTurnForm);
const focusedHandCardInput = new FakeElement('input');
focusedHandCardInput.setAttribute('type', 'hidden');
focusedHandCardInput.setAttribute('name', 'focused_hand_card');
focusedHandCardInput.setAttribute('value', '1');
endTurnForm.appendChild(focusedHandCardInput);

const fakeDocument = {
    documentElement: { contains: () => true },
    querySelector(selector) {
        return body.querySelector(selector);
    },
    querySelectorAll(selector) {
        return body.querySelectorAll(selector);
    },
    createElement: (tag) => new FakeElement(tag),
    createElementNS: () => new FakeSvgElement(),
    addEventListener(event, handler) {
        (documentListeners[event] ??= []).push(handler);
    },
    removeEventListener(event, handler) {
        documentListeners[event] = (documentListeners[event] ?? []).filter((h) => h !== handler);
    },
    hidden: false,
    visibilityState: 'visible',
    body,
    activeElement: null,
};
const turnLimits = new FakeElement('div');
turnLimits.id = 'turnLimits';
turnLimits.dataset = {
    intCount: '2', spdCount: '0', tactics: '0',
    drawn: '0', played: '0', flipped: '0',
    focusedHandCard: '1',
};
fakeDocument.getElementById = (id) => {
    if (id === 'turnLimits') return turnLimits;
    for (const el of descendantsInOrder(body)) {
        if (el.id === id) return el;
    }
    return null;
};

const fireFocusEvent = (type, target, relatedTarget = null) => {
    const event = { type, target, relatedTarget };
    [...screenFocusListeners[type]].forEach((entry) => entry.handler(event));
};

const wireFocus = (el) => {
    el.focus = () => {
        const previous = fakeDocument.activeElement;
        if (previous === el) return;
        if (previous && typeof previous.blur === 'function') previous.blur();
        fakeDocument.activeElement = el;
        fireFocusEvent('focusin', el, previous);
    };
    el.blur = () => {
        if (fakeDocument.activeElement !== el) return;
        fireFocusEvent('focusout', el, null);
        fakeDocument.activeElement = body;
    };
};

for (const el of [body, playerScreen, playerBoard, endTurnForm, ...handCards]) {
    wireFocus(el);
}

global.document = fakeDocument;
global.window = {
    addEventListener() {},
    removeEventListener() {},
    cardDragDrop: null,
    location: { pathname: '/x/action' },
    setTimeout() { return 0; },
    clearTimeout() {},
};
global.CSS = { escape: (value) => String(value) };
global.MutationObserver = function () {
    this.observe = () => {};
    this.disconnect = () => {};
};

const dragCode = __DRAG_JS__;
eval(dragCode);

(documentListeners['DOMContentLoaded'] || []).forEach((entry) => entry());
const system = global.window.cardDragDrop;
if (!system) throw new Error('cardDragDrop not instantiated');

const keyboardHandlers = documentListeners['keydown'] ?? [];
const pressKey = (key) => {
    let prevented = false;
    keyboardHandlers.forEach((entry) => entry({
        key, repeat: false, target: fakeDocument.activeElement,
        ctrlKey: false, altKey: false, metaKey: false, shiftKey: false,
        preventDefault() { prevented = true; },
    }));
    return prevented;
};

const assert = (label, condition, extra = '') => {
    if (!condition) throw new Error('FAILED: ' + label + ' | ' + extra);
    console.log('ok: ' + label);
};

const state = () => system.keyboardSelection;
const arrows = () => fakeDocument.body.children.filter(
    (child) => child.classList && child.classList.contains('hologram-arrow'));
const activeIs = (element) => fakeDocument.activeElement === element;
const previewCloneFor = (card) => {
    const row = holoRows[Number(card.dataset.cardLane) - 1];
    return row.querySelector('.hologram')?.querySelector('.cardContainer') ?? null;
};
const currentFocusArrow = () => system._keyboardSelectionControl._focusArrow;

fakeDocument.activeElement = body;

pressKey('1');
assert('typing digit 1 selects card A', state().selectedCard === handA);
const firstClone = previewCloneFor(handA);
assert('first selection marks the hand card selected',
    handA.classes.has('keyboard-selected') && handA.dataset.keyboardSelected === 'true');
assert('first selection leaves exactly one arrow on the lane clone',
    arrows().length === 1 && currentFocusArrow() !== null &&
    currentFocusArrow().source === handA &&
    currentFocusArrow().target === firstClone &&
    currentFocusArrow().target.parentNode !== null,
    `arrows=${arrows().length}`);

pressKey('Escape');
assert('Escape cancels selection and keeps focus on the hand card',
    state().selectedCard === null && state().digitBuffer === '' && activeIs(handA));
assert('Escape removes the preview clone', previewCloneFor(handA) === null);
assert('Escape removes the arrow svg', arrows().length === 0, `arrows=${arrows().length}`);

pressKey('1');
assert('typing digit 1 again reselects card A', state().selectedCard === handA && activeIs(handA));
assert('selection styling is reapplied on reselect',
    handA.classes.has('keyboard-selected') && handA.dataset.keyboardSelected === 'true');
const secondClone = previewCloneFor(handA);
assert('reselect rebuilt a fresh clone after Escape', secondClone !== null && secondClone !== firstClone);
assert('reselect after Escape leaves exactly one arrow svg',
    arrows().length === 1, `arrows=${arrows().length}`);
assert('reselect arrow targets the current lane clone',
    currentFocusArrow() !== null && currentFocusArrow().source === handA &&
    currentFocusArrow().target === secondClone &&
    system._focusArrowTarget(handA) === secondClone &&
    secondClone.parentNode !== null &&
    secondClone.parentNode.parentNode !== null,
    'arrow missing or targeting a detached clone');
const isConnectedToBody = (element) => {
    let node = element;
    while (node) {
        if (node === fakeDocument.body) return true;
        node = node.parentNode;
    }
    return false;
};
assert('detached first clone never holds the arrow',
    currentFocusArrow().target !== firstClone && !isConnectedToBody(firstClone));

pressKey('0');
assert('zero cancel also keeps focus on the hand card',
    state().selectedCard === null && activeIs(handA));
pressKey('1');
assert('reselect after zero cancel refreshed the arrow against the new clone',
    state().selectedCard === handA && arrows().length === 1 &&
    currentFocusArrow().target === previewCloneFor(handA) &&
    currentFocusArrow().target !== secondClone,
    `arrows=${arrows().length}`);

pressKey('Escape');
pressKey('2');
assert('reselecting a different card after Escape keeps exactly one arrow on its clone',
    state().selectedCard === handB && activeIs(handB) && arrows().length === 1 &&
    currentFocusArrow().source === handB &&
    currentFocusArrow().target === previewCloneFor(handB),
    `arrows=${arrows().length}`);

console.log('reselection focus arrow after escape ok');
'''.replace('__DRAG_JS__', repr(drag_js))

        try:
            node_binary = subprocess.run(
                ['node', '--version'],
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            self.skipTest('node binary unavailable; skipping reselection arrow DOM test')
        if node_binary.returncode != 0:
            self.skipTest('node binary unavailable; skipping reselection arrow DOM test')

        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as handle:
            handle.write(harness)
            temp_path = handle.name
        try:
            completed = subprocess.run(
                ['node', temp_path],
                capture_output=True,
                text=True,
                check=False,
            )
        finally:
            os.unlink(temp_path)
        if completed.returncode != 0:
            self.fail(
                'reselection focus arrow harness failed:\n'
                f'stdout={completed.stdout}\nstderr={completed.stderr}'
            )
        self.assertIn('reselection focus arrow after escape ok', completed.stdout)

    def test_hand_arrow_boundaries_focus_draw_and_end_turn_via_dom(self):
        import os
        import subprocess
        import tempfile

        static_dir = os.path.join(os.path.dirname(__file__), '..', 'var', 'www', 'static')
        with open(os.path.join(static_dir, 'cardDragDrop.js')) as js_file:
            drag_js = js_file.read()

        harness = r'''
const matchPart = (el, part) => {
    if (!el || !el.tagName) return false;
    const tagMatch = part.match(/^[a-zA-Z][\w-]*/);
    if (tagMatch && el.tagName.toLowerCase() !== tagMatch[0].toLowerCase()) return false;
    const idMatch = part.match(/#([\w-]+)/);
    if (idMatch && (el.id || '') !== idMatch[1]) return false;
    for (const cls of part.match(/\.([\w-]+)/g) || []) {
        if (!el.classList || !el.classList.contains(cls.slice(1))) return false;
    }
    const attrRe = /\[([\w-]+)(?:="([^"]*)")?\]/g;
    let match;
    while ((match = attrRe.exec(part))) {
        const value = el.getAttribute ? el.getAttribute(match[1]) : null;
        if (match[2] === undefined) {
            if (value === null) return false;
        } else if (String(value) !== match[2]) return false;
    }
    const notRe = /:not\(\.([\w-]+)\)/g;
    while ((match = notRe.exec(part))) {
        if (el.classList && el.classList.contains(match[1])) return false;
    }
    if (part.replace(/:not\([^)]*\)/g, '').includes(':')) return false;
    return true;
};

const matchChainFrom = (el, tokens) => {
    const last = tokens[tokens.length - 1];
    if (!matchPart(el, last.part)) return false;
    if (tokens.length === 1) return true;
    const rest = tokens.slice(0, -1);
    if (last.combinator === '>') {
        return Boolean(el.parentNode) && matchChainFrom(el.parentNode, rest);
    }
    let node = el.parentNode;
    while (node) {
        if (matchChainFrom(node, rest)) return true;
        node = node.parentNode;
    }
    return false;
};

const tokenizeChain = (chain) => {
    const tokens = [];
    const re = /(\s*>\s*|\s+)?([^>\s]+)/g;
    let match;
    while ((match = re.exec(chain)) !== null) {
        let combinator = null;
        if (match[1] && match[1].includes('>')) combinator = '>';
        else if (match[1] && match[1].trim() !== '') combinator = ' ';
        tokens.push({ part: match[2], combinator });
    }
    if (tokens.length > 0 && tokens[0].part === ':scope') {
        const [head, ...rest] = tokens;
        rest[0].combinator = '>';
        return rest;
    }
    return tokens;
};

const descendantsInOrder = (root) => {
    const result = [];
    const stack = [...root.children];
    while (stack.length) {
        const node = stack.shift();
        result.push(node);
        stack.unshift(...node.children);
    }
    return result;
};

class FakeElement {
    constructor(tag, className = '') {
        this.tagName = String(tag).toUpperCase();
        this.classes = new Set(String(className).split(/\s+/).filter(Boolean));
        this.attributes = new Map();
        this.dataset = {};
        this.children = [];
        this.parentNode = null;
        this.removed = false;
        this.id = '';
        this.title = '';
        this.eventHandlers = {};
        this.classList = {
            add: (...names) => names.forEach((name) => this.classes.add(name)),
            remove: (...names) => names.forEach((name) => this.classes.delete(name)),
            contains: (name) => this.classes.has(name),
            toggle: (name) => {
                if (this.classes.has(name)) this.classes.delete(name);
                else this.classes.add(name);
            },
        };
        this.style = {
            setProperty: () => {},
            getPropertyValue: () => '',
            getPropertyPriority: () => '',
            removeProperty: () => {},
        };
        this.getBoundingClientRect = () => ({ left: 0, top: 0, width: 10, height: 10 });
    }

    matches(selector) {
        return String(selector).split(',').some((part) => part.trim() &&
            matchChainFrom(this, tokenizeChain(part.trim())));
    }

    closest(selector) {
        let node = this;
        while (node) {
            if (node.matches(selector)) return node;
            node = node.parentNode;
        }
        return null;
    }

    querySelector(selector) {
        return this.querySelectorAll(selector)[0] ?? null;
    }

    querySelectorAll(selector) {
        const alternatives = String(selector).split(',').map(
            (part) => tokenizeChain(part.trim()),
        );
        return descendantsInOrder(this).filter((candidate) =>
            alternatives.some((tokens) => matchChainFrom(candidate, tokens)));
    }

    appendChild(child) {
        this.children.push(child);
        child.parentNode = this;
        return child;
    }

    insertBefore(newNode, reference) {
        let index = reference ? this.children.indexOf(reference) : this.children.length;
        if (index === -1) index = this.children.length;
        this.children.splice(index, 0, newNode);
        newNode.parentNode = this;
        return newNode;
    }

    get firstChild() {
        return this.children[0] ?? null;
    }

    contains(other) {
        let node = other;
        while (node) {
            if (node === this) return true;
            node = node.parentNode;
        }
        return false;
    }

    remove() {
        if (this.parentNode) {
            const index = this.parentNode.children.indexOf(this);
            if (index !== -1) this.parentNode.children.splice(index, 1);
        }
        this.parentNode = null;
        this.removed = true;
    }

    setAttribute(name, value) {
        this.attributes.set(name, String(value));
        if (name === 'id') this.id = String(value);
        if (/^[a-zA-Z][\w-]*$/.test(name)) this[name] = String(value);
        if (name === 'hidden') this.hidden = true;
    }

    getAttribute(name) {
        return this.attributes.has(name) ? this.attributes.get(name) : null;
    }

    removeAttribute(name) {
        this.attributes.delete(name);
    }

    hasAttribute(name) {
        return this.attributes.has(name);
    }

    addEventListener(name, handler) {
        (this.eventHandlers[name] ??= []).push(handler);
    }

    removeEventListener(name, handler) {
        this.eventHandlers[name] = (this.eventHandlers[name] ?? []).filter((h) => h !== handler);
    }

    cloneNode(deep) {
        const clone = new FakeElement(this.tagName, [...this.classes].join(' '));
        this.attributes.forEach((value, name) => clone.setAttribute(name, value));
        if (this.id) clone.id = this.id;
        Object.assign(clone.dataset, this.dataset);
        if (deep) this.children.forEach((child) => clone.appendChild(child.cloneNode(true)));
        return clone;
    }
}

const documentListeners = {};
const body = new FakeElement('body');
const playerScreen = new FakeElement('div', 'playerScreen');
body.appendChild(playerScreen);
const matTable = new FakeElement('ul', 'basic-mat table');
playerScreen.appendChild(matTable);
const playerBoard = new FakeElement('div', 'playerBoard');
matTable.appendChild(playerBoard);

const lanesEl = new FakeElement('ul', 'lanes');
playerBoard.appendChild(lanesEl);
const holoRows = [];
const fieldCards = [];
 ['', '', '', ''].forEach((unused, laneIndex) => {
    const lane = new FakeElement('li', 'lane');
    lane.classList.add(['Intelligence', 'Speed', 'Visciousness', 'Resolve'][laneIndex]);
    lanesEl.appendChild(lane);
    const fieldCard = new FakeElement('li', 'cardContainer');
    fieldCard.setAttribute('tabindex', '0');
    fieldCard.dataset.cardLane = String(laneIndex + 1);
    const fieldId = new FakeElement('input');
    fieldId.setAttribute('type', 'hidden');
    fieldId.setAttribute('name', 'card_id');
    fieldId.setAttribute('value', `500${laneIndex + 1}`);
    fieldCard.appendChild(fieldId);
    lane.appendChild(fieldCard);
    fieldCards.push(fieldCard);
    const holoRow = new FakeElement('ul', 'hologramRow');
    lane.appendChild(holoRow);
    holoRows.push(holoRow);
});

const deckHand = new FakeElement('div', 'deckHand handContainer');
matTable.appendChild(deckHand);
const deckStack = new FakeElement('div', 'deck-stack own-deck-stack');
playerBoard.appendChild(deckStack);
const activeDeck = new FakeElement('ul', 'deck active-deck');
deckStack.appendChild(activeDeck);
const drawForm = new FakeElement('form', 'cardActionForm');
activeDeck.appendChild(drawForm);
const drawActionInput = new FakeElement('input');
drawActionInput.setAttribute('type', 'hidden');
drawActionInput.setAttribute('name', 'action');
drawActionInput.setAttribute('value', 'draw');
drawForm.appendChild(drawActionInput);
const drawButton = new FakeElement('button', 'card back draw');
drawForm.appendChild(drawButton);
const handScroll = new FakeElement('div', 'hand-scroll');
deckHand.appendChild(handScroll);
const handList = new FakeElement('ul', 'hand');
handScroll.appendChild(handList);

const makeHandCard = (cardId, lane) => {
    const card = new FakeElement('li', 'cardContainer');
    card.setAttribute('tabindex', '0');
    card.setAttribute('draggable', 'true');
    card.dataset.cardLane = String(lane);
    card.dataset.sourceLane = '0';
    const input = new FakeElement('input');
    input.setAttribute('type', 'hidden');
    input.setAttribute('name', 'card_id');
    input.setAttribute('value', String(cardId));
    card.appendChild(input);
    handList.appendChild(card);
    return card;
};
const handA = makeHandCard(201, 2);
const handB = makeHandCard(202, 3);
const handC = makeHandCard(203, 1);
const handCards = [handA, handB, handC];

const endTurnForm = new FakeElement('form', 'cardActionForm end-turn');
playerScreen.appendChild(endTurnForm);
const endTurnButton = new FakeElement('button', 'end-turn');
endTurnForm.appendChild(endTurnButton);
const focusedHandCardInput = new FakeElement('input');
focusedHandCardInput.setAttribute('type', 'hidden');
focusedHandCardInput.setAttribute('name', 'focused_hand_card');
focusedHandCardInput.setAttribute('value', '1');
endTurnForm.appendChild(focusedHandCardInput);

const fakeDocument = {
    documentElement: { contains: () => true },
    querySelector(selector) {
        return body.querySelector(selector);
    },
    querySelectorAll(selector) {
        return body.querySelectorAll(selector);
    },
    getElementById(id) {
        for (const el of descendantsInOrder(body)) {
            if (el.id === id) return el;
        }
        return null;
    },
    createElement: (tag) => new FakeElement(tag),
    createElementNS: () => new FakeElement('svg'),
    addEventListener(event, handler) {
        (documentListeners[event] ??= []).push(handler);
    },
    removeEventListener(event, handler) {
        documentListeners[event] = (documentListeners[event] ?? []).filter((h) => h !== handler);
    },
    hidden: false,
    visibilityState: 'visible',
    body,
    activeElement: null,
};
const turnLimits = new FakeElement('div');
turnLimits.id = 'turnLimits';
turnLimits.dataset = {
    intCount: '2', spdCount: '0', tactics: '0',
    drawn: '0', played: '0', flipped: '0',
    focusedHandCard: '1',
};
fakeDocument.getElementById = (id) => {
    if (id === 'turnLimits') return turnLimits;
    for (const el of descendantsInOrder(body)) {
        if (el.id === id) return el;
    }
    return null;
};

for (const el of [
    body, playerScreen, playerBoard, endTurnForm, endTurnButton,
    drawForm, drawButton, activeDeck,
    ...handCards, ...fieldCards, ...holoRows,
]) {
    el.focus = () => { fakeDocument.activeElement = el; };
    el.blur = () => { if (fakeDocument.activeElement === el) fakeDocument.activeElement = body; };
}

global.document = fakeDocument;
global.window = {
    addEventListener() {},
    removeEventListener() {},
    cardDragDrop: null,
    location: { pathname: '/x/action' },
    setTimeout() { return 0; },
    clearTimeout() {},
};
global.CSS = { escape: (value) => String(value) };
global.MutationObserver = function (handler) {
    this.observe = () => {};
    this.disconnect = () => {};
};

const dragCode = __DRAG_JS__;
eval(dragCode);

(documentListeners['DOMContentLoaded'] || []).forEach((entry) => entry());
const system = global.window.cardDragDrop;
if (!system) throw new Error('cardDragDrop not instantiated');

const keyboardHandlers = documentListeners['keydown'] ?? [];

const pressKey = (key) => {
    let prevented = false;
    const event = {
        key,
        repeat: false,
        target: fakeDocument.activeElement,
        ctrlKey: false,
        altKey: false,
        metaKey: false,
        shiftKey: false,
        preventDefault() { prevented = true; },
    };
    keyboardHandlers.forEach((entry) => entry(event));
    return prevented;
};
const assert = (label, condition) => {
    if (!condition) throw new Error('FAILED: ' + label);
    console.log('ok: ' + label);
};

const state = () => system.keyboardSelection;
const stagedClones = () => holoRows.flatMap((row) => row.children);
const activeIs = (element) => fakeDocument.activeElement === element;

fakeDocument.activeElement = handA;
assert('ArrowLeft from the first hand card focuses the draw button',
    pressKey('ArrowLeft') && activeIs(drawButton) && state().selectedCard === null);
assert('boundary exit to the draw button writes no ordinal or preview',
    focusedHandCardInput.value === '1' && stagedClones().length === 0);

fakeDocument.activeElement = handA;
assert('ArrowRight from the first hand card still selects the next card',
    pressKey('ArrowRight') && state().selectedCard === handB && activeIs(handB));
assert('cycling still writes the playable ordinal', focusedHandCardInput.value === '2');
pressKey('Escape');
pressKey('Escape');
assert('ArrowLeft from the middle card selects the first hand card',
    pressKey('ArrowLeft') && state().selectedCard === handA && activeIs(handA));
pressKey('Escape');
assert('the first hand card exits left back to the draw button',
    pressKey('ArrowLeft') && activeIs(drawButton) && state().selectedCard === null && stagedClones().length === 0);

fakeDocument.activeElement = handC;
const ordinalBeforeLastExit = focusedHandCardInput.value;
assert('ArrowRight from the last hand card focuses the end turn button',
    pressKey('ArrowRight') && activeIs(endTurnButton) && state().selectedCard === null);
assert('boundary exit to the end turn button keeps no selection',
    focusedHandCardInput.value === ordinalBeforeLastExit && stagedClones().length === 0);

fakeDocument.activeElement = handC;
assert('ArrowLeft from the last hand card selects the middle card without wraparound',
    pressKey('ArrowLeft') && state().selectedCard === handB && activeIs(handB));
pressKey('Escape');
pressKey('Escape');
assert('ArrowRight from the middle card selects the last hand card',
    pressKey('ArrowRight') && state().selectedCard === handC && activeIs(handC));
pressKey('Escape');
assert('ArrowRight from the last hand card exits again to the end turn button',
    pressKey('ArrowRight') && activeIs(endTurnButton) && state().selectedCard === null && stagedClones().length === 0);
assert('ArrowDown from the last hand card still focuses the end turn button',
    (() => { fakeDocument.activeElement = handC; return true; })() &&
    pressKey('ArrowDown') && activeIs(endTurnButton) && state().selectedCard === null);

console.log('hand arrow boundary exit ok');
'''.replace('__DRAG_JS__', repr(drag_js))

        try:
            node_binary = subprocess.run(
                ['node', '--version'],
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            self.skipTest('node binary unavailable; skipping hand arrow boundary test')
        if node_binary.returncode != 0:
            self.skipTest('node binary unavailable; skipping hand arrow boundary test')

        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as handle:
            handle.write(harness)
            temp_path = handle.name
        try:
            completed = subprocess.run(
                ['node', temp_path],
                capture_output=True,
                text=True,
                check=False,
            )
        finally:
            os.unlink(temp_path)
        if completed.returncode != 0:
            self.fail(
                'hand arrow boundary harness failed:\n'
                f'stdout={completed.stdout}\nstderr={completed.stderr}'
            )
        self.assertIn('hand arrow boundary exit ok', completed.stdout)

    def test_boundary_controls_arrow_into_hand_focus_without_selecting_via_dom(self):
        import os
        import subprocess
        import tempfile

        static_dir = os.path.join(os.path.dirname(__file__), '..', 'var', 'www', 'static')
        with open(os.path.join(static_dir, 'cardDragDrop.js')) as js_file:
            drag_js = js_file.read()

        harness = FAKE_ELEMENT_DATASET_CORE + r'''
const documentListeners = {};
const body = new FakeElement('body');
const playerScreen = new FakeElement('div', 'playerScreen');
body.appendChild(playerScreen);

const makeHiddenInput = (name, value) => {
    const input = new FakeElement('input');
    input.setAttribute('type', 'hidden');
    input.setAttribute('name', name);
    input.setAttribute('value', String(value));
    return input;
};

const matTable = new FakeElement('ul', 'basic-mat table');
playerScreen.appendChild(matTable);
const playerBoard = new FakeElement('div', 'playerBoard');
matTable.appendChild(playerBoard);
const lanesEl = new FakeElement('ul', 'lanes');
playerBoard.appendChild(lanesEl);
const holoRows = [];
['Intelligence', 'Speed', 'Visciousness', 'Resolve'].forEach((laneType) => {
    const lane = new FakeElement('li', 'lane ' + laneType);
    lanesEl.appendChild(lane);
    const holoRow = new FakeElement('ul', 'hologramRow');
    lane.appendChild(holoRow);
    holoRows.push(holoRow);
});

const deckHand = new FakeElement('div', 'deckHand handContainer');
matTable.appendChild(deckHand);
const deckStack = new FakeElement('div', 'deck-stack own-deck-stack');
playerBoard.appendChild(deckStack);
const activeDeck = new FakeElement('ul', 'deck active-deck');
deckStack.appendChild(activeDeck);
const drawForm = new FakeElement('form', 'cardActionForm');
activeDeck.appendChild(drawForm);
drawForm.appendChild(makeHiddenInput('action', 'draw'));
const drawButton = new FakeElement('button', 'card back draw');
drawForm.appendChild(drawButton);

const handScroll = new FakeElement('div', 'hand-scroll');
deckHand.appendChild(handScroll);
const handList = new FakeElement('ul', 'hand');
handScroll.appendChild(handList);
const makeHandCard = (cardId, lane) => {
    const card = new FakeElement('li', 'cardContainer');
    card.setAttribute('tabindex', '0');
    card.setAttribute('draggable', 'true');
    card.dataset.sourceLane = '0';
    card.appendChild(makeHiddenInput('card_id', cardId));
    card.appendChild(makeHiddenInput('lane', lane));
    handList.appendChild(card);
    return card;
};
const handA = makeHandCard(201, 1);
const handB = makeHandCard(202, 2);
const handC = makeHandCard(203, 4);

const endTurnForm = new FakeElement('form', 'cardActionForm end-turn');
playerScreen.appendChild(endTurnForm);
const endTurnButton = new FakeElement('button', 'end-turn');
endTurnForm.appendChild(endTurnButton);
const focusedHandCardInput = makeHiddenInput('focused_hand_card', '1');
endTurnForm.appendChild(focusedHandCardInput);

const fakeDocument = {
    documentElement: { contains: () => true },
    querySelector(selector) { return body.querySelector(selector); },
    querySelectorAll(selector) { return body.querySelectorAll(selector); },
    getElementById(id) {
        if (id === 'turnLimits') return turnLimits;
        for (const el of descendantsInOrder(body)) {
            if (el.id === id) return el;
        }
        return null;
    },
    createElement: (tag) => new FakeElement(tag),
    createElementNS: () => new FakeElement('svg'),
    addEventListener(event, handler) {
        (documentListeners[event] ??= []).push(handler);
    },
    removeEventListener(event, handler) {
        documentListeners[event] = (documentListeners[event] ?? []).filter((h) => h !== handler);
    },
    hidden: false,
    visibilityState: 'visible',
    body,
    activeElement: null,
};
const turnLimits = new FakeElement('div');
turnLimits.id = 'turnLimits';
turnLimits.dataset = {
    intCount: '2', spdCount: '0', tactics: '0',
    drawn: '0', played: '0', flipped: '0',
    focusedHandCard: '1',
    drawBlockedTitle: 'draw blocked',
    playBlockedTitle: 'play blocked',
    flipBlockedTitle: 'flip blocked',
};

let cookieWrites = 0;
Object.defineProperty(fakeDocument, 'cookie', {
    set() { cookieWrites += 1; },
    get() { return `writes:${cookieWrites}`; },
});

for (const el of [
    body, playerScreen, playerBoard, handA, handB, handC,
    activeDeck, drawForm, drawButton, endTurnForm, endTurnButton,
]) {
    el.focus = () => { fakeDocument.activeElement = el; };
    el.blur = () => { if (fakeDocument.activeElement === el) fakeDocument.activeElement = body; };
}

global.document = fakeDocument;
global.window = {
    addEventListener() {},
    removeEventListener() {},
    cardDragDrop: null,
    location: { pathname: '/MMM/game/1/board/1/action/' },
};
global.CSS = { escape: (value) => String(value) };
global.Element = function Element() {};
global.MutationObserver = function () {
    this.observe = () => {};
    this.disconnect = () => {};
};

const dragCode = __DRAG_JS__;
eval(dragCode);

(documentListeners['DOMContentLoaded'] || []).forEach((entry) => entry());
const system = global.window.cardDragDrop;
if (!system) throw new Error('cardDragDrop not instantiated');

const keyboardHandlers = documentListeners['keydown'] ?? [];
const pressKey = (key) => {
    let prevented = false;
    const event = {
        key,
        repeat: false,
        target: fakeDocument.activeElement,
        ctrlKey: false,
        altKey: false,
        metaKey: false,
        shiftKey: false,
        preventDefault() { prevented = true; },
    };
    keyboardHandlers.forEach((entry) => entry(event));
    return prevented;
};
const assert = (label, condition) => {
    if (!condition) throw new Error('FAILED: ' + label);
    console.log('ok: ' + label);
};
const state = () => system.keyboardSelection;
const stagedClones = () => holoRows.flatMap((row) => row.children);
const activeIs = (element) => fakeDocument.activeElement === element;

fakeDocument.activeElement = drawButton;
assert('draw ArrowLeft focuses the first hand card without selecting it',
    pressKey('ArrowLeft') && activeIs(handA) && state().selectedCard === null &&
    state().digitBuffer === '' && state().ghostFlip === false);
assert('draw ArrowLeft leaves the persisted slot and lane rows untouched',
    focusedHandCardInput.value === '1' && system.control.persistedHandSlot === 1 &&
    stagedClones().length === 0);
const guardCookieWrites = cookieWrites;

fakeDocument.activeElement = endTurnButton;
assert('end turn ArrowRight focuses the last hand card without selecting it',
    pressKey('ArrowRight') && activeIs(handC) && state().selectedCard === null &&
    state().digitBuffer === '' && state().ghostFlip === false);
assert('end turn ArrowRight leaves the persisted slot and lane rows untouched',
    focusedHandCardInput.value === '1' && system.control.persistedHandSlot === 1 &&
    stagedClones().length === 0 && cookieWrites === guardCookieWrites);

fakeDocument.activeElement = handA;
assert('typing 1 shows the lane preview for the first hand card',
    pressKey('1') && state().selectedCard === handA && state().lanePreviewActive === true);
assert('Enter stages the first play', pressKey('Enter') && handA.classList.contains('ghost'));
fakeDocument.activeElement = handB;
assert('typing 2 shows the lane preview for the middle hand card',
    pressKey('2') && state().selectedCard === handB);
assert('Enter stages the second play and exhausts the play allowance',
    pressKey('Enter') && handB.classList.contains('ghost') &&
    handC.classList.contains('blocked') && handC.getAttribute('tabindex') === null);
const spentCookieWrites = cookieWrites;

fakeDocument.activeElement = drawButton;
assert('draw ArrowLeft lands on the first still-focusable hand card',
    pressKey('ArrowLeft') && activeIs(handA) && state().selectedCard === null);
fakeDocument.activeElement = endTurnButton;
assert('end turn ArrowRight skips the blocked card to the last focusable hand card',
    pressKey('ArrowRight') && activeIs(handB) && state().selectedCard === null &&
    cookieWrites === spentCookieWrites);

fakeDocument.activeElement = endTurnButton;
assert('end turn ArrowLeft stays unrouted',
    !pressKey('ArrowLeft') && activeIs(endTurnButton) && state().selectedCard === null);
fakeDocument.activeElement = drawButton;
assert('draw ArrowRight stays unrouted',
    !pressKey('ArrowRight') && activeIs(drawButton) && state().selectedCard === null);

console.log('boundary control hand entry ok');
'''.replace('__DRAG_JS__', repr(drag_js))

        try:
            node_binary = subprocess.run(
                ['node', '--version'],
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            self.skipTest('node binary unavailable; skipping boundary hand entry test')
        if node_binary.returncode != 0:
            self.skipTest('node binary unavailable; skipping boundary hand entry test')

        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as handle:
            handle.write(harness)
            temp_path = handle.name
        try:
            completed = subprocess.run(
                ['node', temp_path],
                capture_output=True,
                text=True,
                check=False,
            )
        finally:
            os.unlink(temp_path)
        if completed.returncode != 0:
            self.fail(
                'boundary control hand entry harness failed:\n'
                f'stdout={completed.stdout}\nstderr={completed.stderr}'
            )
        self.assertIn('boundary control hand entry ok', completed.stdout)

    def test_field_arrow_left_right_walks_face_down_cards_via_dom(self):
        import os
        import subprocess
        import tempfile

        static_dir = os.path.join(os.path.dirname(__file__), '..', 'var', 'www', 'static')
        with open(os.path.join(static_dir, 'cardDragDrop.js')) as js_file:
            drag_js = js_file.read()

        harness = FAKE_ELEMENT_NAVIGATION_CORE + r'''
const documentListeners = {};
const body = new FakeElement('body');
const playerScreen = new FakeElement('div', 'playerScreen');
body.appendChild(playerScreen);

const placeCard = (card, left, top) => {
    card.getBoundingClientRect = () => ({ left, top, width: 100, height: 140 });
};
const laneNames = ['Intelligence', 'Speed', 'Visciousness', 'Resolve'];
const buildLane = (container, name) => {
    const lane = new FakeElement('li', 'lane ' + name);
    container.appendChild(lane);
    const hologramRow = new FakeElement('ul', 'hologramRow');
    lane.appendChild(hologramRow);
    const cardRow = new FakeElement('ul', 'cardRow');
    cardRow.setAttribute('title', 'cards');
    lane.appendChild(cardRow);
    return { lane, hologramRow, cardRow };
};
const addFieldCard = (row, className, left, top) => {
    const card = new FakeElement('li', className);
    row.appendChild(card);
    placeCard(card, left, top);
    return card;
};
const addStagedHologram = (hologramRow, left, top) => {
    const wrap = new FakeElement('div', 'hologram keyboard-staged');
    hologramRow.appendChild(wrap);
    const card = new FakeElement('li', 'cardContainer faceDown');
    card.setAttribute('tabindex', '0');
    wrap.appendChild(card);
    placeCard(card, left, top);
    return card;
};
const makeFocusableFieldCard = (card, cardId) => {
    card.setAttribute('tabindex', '0');
    const input = new FakeElement('input');
    input.setAttribute('type', 'hidden');
    input.setAttribute('name', 'card_id');
    input.setAttribute('value', String(cardId));
    card.appendChild(input);
    return card;
};

const enemyTable = new FakeElement('ul', 'enemyBoards basic-mat table');
playerScreen.appendChild(enemyTable);
const enemyBoard = new FakeElement('li', 'enemyBoard');
enemyTable.appendChild(enemyBoard);
const enemyLanes = new FakeElement('ul', 'lanes');
enemyBoard.appendChild(enemyLanes);
const enemyLane = buildLane(enemyLanes, 'Intelligence');
placeCard(
    addFieldCard(enemyLane.cardRow, 'cardContainer faceDown', 170, 50),
    170, 50,
);

const playerTable = new FakeElement('ul', 'basic-mat table');
playerScreen.appendChild(playerTable);
const playerBoard = new FakeElement('div', 'playerBoard');
playerTable.appendChild(playerBoard);
const lanesEl = new FakeElement('ul', 'lanes');
playerBoard.appendChild(lanesEl);
const playerLanes = {};
for (const name of laneNames) {
    playerLanes[name] = buildLane(lanesEl, name);
}

const cardA = makeFocusableFieldCard(
    addFieldCard(playerLanes.Intelligence.cardRow, 'cardContainer faceDown', 10, 100),
    601,
);
const cardC = makeFocusableFieldCard(
    addFieldCard(playerLanes.Intelligence.cardRow, 'cardContainer faceDown', 60, 100),
    603,
);
placeCard(addFieldCard(playerLanes.Intelligence.cardRow, 'cardContainer', 250, 100), 250, 100);
const trustedRow = new FakeElement('ul', 'cardRow');
trustedRow.setAttribute('title', 'trustedCards');
playerLanes.Intelligence.lane.appendChild(trustedRow);
placeCard(addFieldCard(trustedRow, 'cardContainer', 220, 200), 220, 200);

const blockedFieldCard = makeFocusableFieldCard(
    addFieldCard(playerLanes.Speed.cardRow, 'cardContainer faceDown blocked', 30, 100),
    602,
);
const cardH = addStagedHologram(playerLanes.Visciousness.hologramRow, 200, 10);
const cardE = addStagedHologram(playerLanes.Resolve.hologramRow, 290, 10);
const cardD = makeFocusableFieldCard(
    addFieldCard(playerLanes.Resolve.cardRow, 'cardContainer faceDown', 290, 100),
    604,
);

const deckHand = new FakeElement('div', 'deckHand handContainer');
playerTable.appendChild(deckHand);
const handScroll = new FakeElement('div', 'hand-scroll');
deckHand.appendChild(handScroll);
const handList = new FakeElement('ul', 'hand');
handScroll.appendChild(handList);
const makeHandCard = (cardId, lane) => {
    const card = new FakeElement('li', 'cardContainer');
    card.setAttribute('tabindex', '0');
    card.setAttribute('draggable', 'true');
    card.dataset.sourceLane = '0';
    const cardIdInput = new FakeElement('input');
    cardIdInput.setAttribute('type', 'hidden');
    cardIdInput.setAttribute('name', 'card_id');
    cardIdInput.setAttribute('value', String(cardId));
    card.appendChild(cardIdInput);
    const laneInput = new FakeElement('input');
    laneInput.setAttribute('type', 'hidden');
    laneInput.setAttribute('name', 'lane');
    laneInput.setAttribute('value', String(lane));
    card.appendChild(laneInput);
    handList.appendChild(card);
    return card;
};
const handA = makeHandCard(201, 2);

const endTurnForm = new FakeElement('form', 'cardActionForm end-turn');
playerScreen.appendChild(endTurnForm);
const endTurnButton = new FakeElement('button', 'end-turn');
endTurnForm.appendChild(endTurnButton);
const focusedHandCardInput = new FakeElement('input');
focusedHandCardInput.setAttribute('type', 'hidden');
focusedHandCardInput.setAttribute('name', 'focused_hand_card');
focusedHandCardInput.setAttribute('value', '1');
endTurnForm.appendChild(focusedHandCardInput);

const fakeDocument = {
    documentElement: { contains: () => true },
    querySelector(selector) {
        return body.querySelector(selector);
    },
    querySelectorAll(selector) {
        return body.querySelectorAll(selector);
    },
    getElementById(id) {
        for (const el of descendantsInOrder(body)) {
            if (el.id === id) return el;
        }
        return null;
    },
    createElement: (tag) => new FakeElement(tag),
    createElementNS: () => new FakeElement('svg'),
    addEventListener(event, handler) {
        (documentListeners[event] ??= []).push(handler);
    },
    removeEventListener(event, handler) {
        documentListeners[event] = (documentListeners[event] ?? []).filter((h) => h !== handler);
    },
    hidden: false,
    visibilityState: 'visible',
    body,
    activeElement: null,
};
const turnLimits = new FakeElement('div');
turnLimits.id = 'turnLimits';
turnLimits.dataset = {
    intCount: '2', spdCount: '0', tactics: '0',
    drawn: '0', played: '0', flipped: '0',
    focusedHandCard: '1',
};
fakeDocument.getElementById = (id) => {
    if (id === 'turnLimits') return turnLimits;
    for (const el of descendantsInOrder(body)) {
        if (el.id === id) return el;
    }
    return null;
};

for (const el of [
    body, playerScreen, endTurnForm, endTurnButton, handA,
    cardA, cardC, cardD, cardE, cardH, blockedFieldCard,
]) {
    el.focus = () => { fakeDocument.activeElement = el; };
    el.blur = () => { if (fakeDocument.activeElement === el) fakeDocument.activeElement = body; };
}

global.document = fakeDocument;
global.window = {
    addEventListener() {},
    removeEventListener() {},
    cardDragDrop: null,
    location: { pathname: '/x/action' },
    setTimeout() { return 0; },
    clearTimeout() {},
};
global.CSS = { escape: (value) => String(value) };
global.MutationObserver = function () {
    this.observe = () => {};
    this.disconnect =     this.disconnect = () => {};
};

const dragCode = __DRAG_JS__;
eval(dragCode);

(documentListeners['DOMContentLoaded'] || []).forEach((entry) => entry());
const system = global.window.cardDragDrop;
if (!system) throw new Error('cardDragDrop not instantiated');

const keyboardHandlers = documentListeners['keydown'] ?? [];
const pressKey = (key) => {
    let prevented = false;
    const event = {
        key,
        repeat: false,
        target: fakeDocument.activeElement,
        ctrlKey: false,
        altKey: false,
        metaKey: false,
        shiftKey: false,
        preventDefault() { prevented = true; },
    };
    keyboardHandlers.forEach((entry) => entry(event));
    return prevented;
};
const assert = (label, condition) => {
    if (!condition) throw new Error('FAILED: ' + label);
    console.log('ok: ' + label);
};
const state = () => system.keyboardSelection;
const activeIs = (element) => fakeDocument.activeElement === element;
const stagedCloneCount = () => laneNames.reduce(
    (total, name) => total + playerLanes[name].hologramRow.children.length,
    0,
);
const fieldCards = [cardA, blockedFieldCard, cardC, cardH, cardE, cardD];

fakeDocument.activeElement = cardA;
assert('ArrowLeft from the leftmost face-down field card is a boundary no-op',
    !pressKey('ArrowLeft') && activeIs(cardA) && state().selectedCard === null && state().digitBuffer === '');
assert('boundary ArrowLeft writes no ordinal and stages no clones',
    focusedHandCardInput.value === '1' && stagedCloneCount() === 2);

assert('ArrowRight from the leftmost face-down field card reaches the rendered-right neighbour',
    pressKey('ArrowRight') && activeIs(blockedFieldCard) && state().selectedCard === null);
assert('field navigation writes no ordinals and stages no clones',
    focusedHandCardInput.value === '1' && stagedCloneCount() === 2);
assert('field navigation leaves no keyboard-selected marks',
    fieldCards.every((card) => !card.classList.contains('keyboard-selected')));

assert('arrows stay no-ops while a blocked field card keeps focus',
    !pressKey('ArrowLeft') && !pressKey('ArrowRight') && activeIs(blockedFieldCard) && state().selectedCard === null);

fakeDocument.activeElement = cardC;
assert('ArrowLeft from the card after the blocked one resumes the rendered row',
    pressKey('ArrowLeft') && activeIs(blockedFieldCard));
fakeDocument.activeElement = cardA;
assert('ArrowRight from the leftmost field card reaches the blocked neighbour again',
    pressKey('ArrowRight') && activeIs(blockedFieldCard));

fakeDocument.activeElement = cardC;
assert('ArrowRight from the row continues onto the staged hologram of the next lane',
    pressKey('ArrowRight') && activeIs(cardH));
assert('ArrowLeft from the staged hologram skips the enemy board card',
    pressKey('ArrowLeft') && activeIs(cardC));

fakeDocument.activeElement = cardH;
assert('ArrowRight from the staged hologram skips the trusted and face-up cards',
    pressKey('ArrowRight') && activeIs(cardE));

fakeDocument.activeElement = cardE;
assert('ArrowLeft from the column-tied hologram steps back to the rendered-left column',
    pressKey('ArrowLeft') && activeIs(cardH));
fakeDocument.activeElement = cardE;
assert('ArrowRight inside a shared column steps onto its lower card',
    pressKey('ArrowRight') && activeIs(cardD));
assert('ArrowLeft from the column card returns to its hologram',
    pressKey('ArrowLeft') && activeIs(cardE));

fakeDocument.activeElement = cardD;
assert('ArrowRight from the rightmost face-down field card is a boundary no-op',
    !pressKey('ArrowRight') && activeIs(cardD) && state().selectedCard === null && stagedCloneCount() === 2);

fakeDocument.activeElement = cardA;
assert('ArrowUp from the field still focuses the end turn button',
    pressKey('ArrowUp') && activeIs(endTurnButton) && state().selectedCard === null);
fakeDocument.activeElement = cardA;
assert('ArrowDown from the field still selects the persisted hand slot',
    pressKey('ArrowDown') && state().selectedCard === handA && activeIs(handA));
pressKey('Escape');
assert('cancelling the hand selection restores the untouched field clones',
    state().selectedCard === null && stagedCloneCount() === 2 && focusedHandCardInput.value === '1');

fakeDocument.activeElement = handA;
assert('typing digit 1 selects the hand card for the cycle check',
    pressKey('1') && state().selectedCard === handA && state().currentLane === 2 && stagedCloneCount() === 3);
fakeDocument.activeElement = cardA;
assert('ArrowRight with an active selection cycles lanes instead of walking the field',
    pressKey('ArrowRight') && state().currentLane === 3 && activeIs(cardA));
assert('ArrowLeft with an active selection cycles lanes back',
    pressKey('ArrowLeft') && state().currentLane === 2 && activeIs(cardA));
pressKey('Escape');
assert('cancelling the cycle returns focus to the hand card with the preview removed',
    state().selectedCard === null && stagedCloneCount() === 2 && activeIs(handA));
fakeDocument.activeElement = cardA;
assert('field arrows resume after the cycle is cancelled',
    pressKey('ArrowRight') && activeIs(blockedFieldCard));

fakeDocument.activeElement = handA;
assert('ArrowUp from the hand still lands on the topmost focusable field card',
    pressKey('ArrowUp') && activeIs(cardH) && state().selectedCard === null);

console.log('field arrow neighbours ok');
'''.replace('__DRAG_JS__', repr(drag_js))

        try:
            node_binary = subprocess.run(
                ['node', '--version'],
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            self.skipTest('node binary unavailable; skipping field arrow neighbour test')
        if node_binary.returncode != 0:
            self.skipTest('node binary unavailable; skipping field arrow neighbour test')

        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as handle:
            handle.write(harness)
            temp_path = handle.name
        try:
            completed = subprocess.run(
                ['node', temp_path],
                capture_output=True,
                text=True,
                check=False,
            )
        finally:
            os.unlink(temp_path)
        if completed.returncode != 0:
            self.fail(
                'field arrow neighbour harness failed:\n'
                f'stdout={completed.stdout}\nstderr={completed.stderr}'
            )
        self.assertIn('field arrow neighbours ok', completed.stdout)

    def test_keyboard_selected_property_cleared_on_focus_loss_via_dom(self):
        import os
        import subprocess
        import tempfile

        static_dir = os.path.join(os.path.dirname(__file__), '..', 'var', 'www', 'static')
        with open(os.path.join(static_dir, 'cardDragDrop.js')) as js_file:
            drag_js = js_file.read()

        harness = FAKE_ELEMENT_DATASET_CORE + r'''
const documentListeners = {};
const body = new FakeElement('body');
const playerScreen = new FakeElement('div', 'playerScreen');
body.appendChild(playerScreen);
const matTable = new FakeElement('ul', 'basic-mat table');
playerScreen.appendChild(matTable);
const playerBoard = new FakeElement('div', 'playerBoard');
matTable.appendChild(playerBoard);

const lanesEl = new FakeElement('ul', 'lanes');
playerBoard.appendChild(lanesEl);
const holoRows = [];
const fieldCards = [];
 ['', '', '', ''].forEach((unused, laneIndex) => {
    const lane = new FakeElement('li', 'lane');
    lane.classList.add(['Intelligence', 'Speed', 'Visciousness', 'Resolve'][laneIndex]);
    lanesEl.appendChild(lane);
    const fieldCard = new FakeElement('li', 'cardContainer');
    fieldCard.setAttribute('tabindex', '0');
    fieldCard.dataset.cardLane = String(laneIndex + 1);
    const fieldId = new FakeElement('input');
    fieldId.setAttribute('type', 'hidden');
    fieldId.setAttribute('name', 'card_id');
    fieldId.setAttribute('value', `500${laneIndex + 1}`);
    fieldCard.appendChild(fieldId);
    lane.appendChild(fieldCard);
    fieldCards.push(fieldCard);
    const holoRow = new FakeElement('ul', 'hologramRow');
    lane.appendChild(holoRow);
    holoRows.push(holoRow);
});

const deckHand = new FakeElement('div', 'deckHand handContainer');
matTable.appendChild(deckHand);
const handScroll = new FakeElement('div', 'hand-scroll');
deckHand.appendChild(handScroll);
const handList = new FakeElement('ul', 'hand');
handScroll.appendChild(handList);

const makeHandCard = (cardId, lane) => {
    const card = new FakeElement('li', 'cardContainer');
    card.setAttribute('tabindex', '0');
    card.setAttribute('draggable', 'true');
    card.dataset.cardLane = String(lane);
    card.dataset.sourceLane = '0';
    const input = new FakeElement('input');
    input.setAttribute('type', 'hidden');
    input.setAttribute('name', 'card_id');
    input.setAttribute('value', String(cardId));
    card.appendChild(input);
    handList.appendChild(card);
    return card;
};
const handA = makeHandCard(201, 1);
const handB = makeHandCard(202, 2);
const cardButton = new FakeElement('button');
cardButton.setAttribute('type', 'button');
handA.appendChild(cardButton);
const handCards = [handA, handB];

const endTurnForm = new FakeElement('form', 'cardActionForm end-turn');
playerScreen.appendChild(endTurnForm);
const endTurnButton = new FakeElement('button', 'end-turn');
endTurnForm.appendChild(endTurnButton);
const focusedHandCardInput = new FakeElement('input');
focusedHandCardInput.setAttribute('type', 'hidden');
focusedHandCardInput.setAttribute('name', 'focused_hand_card');
focusedHandCardInput.setAttribute('value', '1');
endTurnForm.appendChild(focusedHandCardInput);
for (const el of [handA, handB, cardButton, endTurnButton]) {
    el.focus = () => { fakeDocument.activeElement = el; };
    el.blur = () => { if (fakeDocument.activeElement === el) fakeDocument.activeElement = body; };
}

const fakeDocument = {
    documentElement: { contains: () => true },
    querySelector(selector) {
        return body.querySelector(selector);
    },
    querySelectorAll(selector) {
        return body.querySelectorAll(selector);
    },
    getElementById(id) {
        if (id === 'turnLimits') return turnLimits;
        for (const el of descendantsInOrder(body)) {
            if (el.id === id) return el;
        }
        return null;
    },
    createElement: (tag) => new FakeElement(tag),
    createElementNS: () => new FakeElement('svg'),
    addEventListener(event, handler) {
        (documentListeners[event] ??= []).push(handler);
    },
    removeEventListener(event, handler) {
        documentListeners[event] = (documentListeners[event] ?? []).filter((h) => h !== handler);
    },
    hidden: false,
    visibilityState: 'visible',
    body,
    activeElement: null,
};
const turnLimits = new FakeElement('div');
turnLimits.id = 'turnLimits';
turnLimits.dataset = {
    intCount: '2', spdCount: '1', tactics: '2',
    drawn: '0', played: '0', flipped: '0',
    focusedHandCard: '1',
};

global.document = fakeDocument;
global.window = {
    addEventListener() {},
    removeEventListener() {},
    cardDragDrop: null,
    location: { pathname: '/MMM/game/1/board/1/action/' },
};
global.CSS = { escape: (value) => String(value) };
global.MutationObserver = function (handler) {
    this.observe = () => {};
    this.disconnect = () => {};
};

const dragCode = __DRAG_JS__;
eval(dragCode);

(documentListeners['DOMContentLoaded'] || []).forEach((entry) => entry());
const system = global.window.cardDragDrop;
if (!system) throw new Error('cardDragDrop not instantiated');

const keyboardHandlers = documentListeners['keydown'] ?? [];
const clickHandlers = documentListeners['click'] ?? [];

const pressKey = (key, options = {}) => {
    let prevented = false;
    const event = {
        key,
        repeat: options.repeat ?? false,
        target: options.target ?? fakeDocument.activeElement,
        ctrlKey: false,
        altKey: false,
        metaKey: false,
        shiftKey: false,
        preventDefault() { prevented = true; },
    };
    keyboardHandlers.forEach((entry) => entry(event));
    return prevented;
};
const clickCard = (card) => {
    clickHandlers.forEach((entry) => entry({
        type: 'click', button: 0, target: card, clientX: 5, clientY: 5,
    }));
};
const fireScreenFocus = (type, target, relatedTarget) => {
    (playerScreen.eventHandlers[type] || []).forEach((entry) => entry({
        type, target, relatedTarget,
    }));
};
const assert = (label, condition) => {
    if (!condition) throw new Error('FAILED: ' + label);
    console.log('ok: ' + label);
};

const state = () => system.keyboardSelection;
const activeIs = (element) => fakeDocument.activeElement === element;
const bodyArrowsCount = () => body.children.filter(
    (child) => child.classes && child.classes.has('hologram-arrow'),
).length;

fakeDocument.activeElement = body;

assert('typing digit 1 selects card A with a lane preview while focused',
    pressKey('1') && state().selectedCard === handA && state().lanePreviewActive === true && activeIs(handA));
assert('hand selection writes the preview clone into lane 1 row',
    holoRows[0].children.length === 1 &&
    holoRows[0].children[0].classList.contains('hologram') &&
    holoRows[0].children[0].classList.contains('keyboard-preview'));
assert('lane preview keeps the property on the focused card',
    handA.getAttribute('data-keyboard-selected') === 'true' &&
    handA.classList.contains('keyboard-selected') &&
    handA.getAttribute('aria-selected') === 'true');

fireScreenFocus('focusout', handA, cardButton);
assert('focus moving inside the card keeps the selection styling',
    handA.getAttribute('data-keyboard-selected') === 'true' &&
    handA.classList.contains('keyboard-selected') &&
    handA.getAttribute('aria-selected') === 'true');

fireScreenFocus('focusout', handA, endTurnButton);
assert('true focus loss removes the property even for the last selected card',
    handA.getAttribute('data-keyboard-selected') === null &&
    handA.getAttribute('aria-selected') === null &&
    !handA.classList.contains('keyboard-selected'));
assert('the lane preview survives focus loss so a lane click can still confirm',
    state().selectedCard === handA && holoRows[0].children.length === 1);

fireScreenFocus('focusin', handA, undefined);
assert('refocusing the still selected card restores the property',
    handA.getAttribute('data-keyboard-selected') === 'true' &&
    handA.classList.contains('keyboard-selected') &&
    system.control._focusArrow !== null && system.control._focusArrow.source === handA);
assert('filtering the focus arrow keeps exactly one svg in the body', bodyArrowsCount() === 1);

fakeDocument.activeElement = handA;
assert('Enter stages the play into the preview lane',
    pressKey('Enter') && handA.classList.contains('ghost') && handA.dataset.stagedLane === '1');
const stagedHologram = holoRows[0].children.filter((child) => !child.classList.contains('drop-zone'))[0];
assert('staged hologram replaces the preview clone in lane 1 row',
    holoRows[0].children.length === 1 && stagedHologram.classList.contains('hologram') &&
    stagedHologram.classList.contains('keyboard-staged'));
const stagedClone = stagedHologram.querySelector('.cardContainer');
assert('staged hologram links the played card id',
    stagedHologram.getAttribute('data-staged-for-card-id') === '201');
assert('staged play removes the property from the hand card',
    handA.getAttribute('data-keyboard-selected') === null &&
    !handA.classList.contains('keyboard-selected'));
assert('staged clone gains a flip tab stop while flips remain',
    stagedClone.getAttribute('tabindex') === '0');

fakeDocument.activeElement = handA;
assert('digit 1 selects the played ghost for its flip',
    pressKey('1') && state().ghostFlip === true && state().selectedCard === handA);
assert('ghost-flip selection carries the property again',
    handA.getAttribute('data-keyboard-selected') === 'true' &&
    handA.getAttribute('aria-selected') === 'true');

fireScreenFocus('focusout', handA, stagedClone);
assert('focus moving between the ghost and its lane clone keeps the property',
    handA.getAttribute('data-keyboard-selected') === 'true' && state().ghostFlip === true);

fireScreenFocus('focusout', handA, endTurnButton);
assert('focus loss keeps the property while the card is being played to a lane',
    handA.getAttribute('data-keyboard-selected') === 'true' &&
    handA.classList.contains('keyboard-selected') &&
    handA.getAttribute('aria-selected') === 'true' && state().ghostFlip === true);

assert('Enter confirms the ghost flip and clears the property',
    pressKey('Enter') && handA.dataset.stagedFlipped === 'true' &&
    handA.getAttribute('data-keyboard-selected') === null &&
    !handA.classList.contains('keyboard-selected'));
assert('the flipped predecessor stays face up after the flip confirm',
    stagedClone.classList.contains('faceDown') === false);

fakeDocument.activeElement = body;
clickCard(handB);
assert('mouse click selects card B',
    state().selectedCard === handB && state().mouseSelecting === true && activeIs(handB));
assert('mouse selection carries the property',
    handB.getAttribute('data-keyboard-selected') === 'true');
assert('mouse preview cursor follows the selection',
    fakeDocument.getElementById('mousePreviewCursor') !== null);
assert('mousemove route is installed for the mouse selection',
    (documentListeners['mousemove'] || []).length === 1);

fireScreenFocus('focusout', handB, null);
assert('mouse selection styling is removed when focus truly leaves the card',
    handB.getAttribute('data-keyboard-selected') === null &&
    handB.getAttribute('aria-selected') === null &&
    !handB.classList.contains('keyboard-selected'));
assert('the mouse selection stays confirmable after focus loss',
    state().selectedCard === handB && state().mouseSelecting === true &&
    fakeDocument.getElementById('mousePreviewCursor') !== null);

assert('Escape cancels the abandoned mouse selection and repairs focus',
    pressKey('Escape') && state().selectedCard === null && state().digitBuffer === '' &&
    state().mouseSelecting === false && activeIs(handB));
assert('Escape teardown removes the cursor marker and mousemove route',
    fakeDocument.getElementById('mousePreviewCursor') === null &&
    (documentListeners['mousemove'] || []).length === 0);
assert('no selection property lingers after Escape',
    handB.getAttribute('data-keyboard-selected') === null);

system.destroy();
assert('destroy cleans up', bodyArrowsCount() === 0);

console.log('keyboard-selected property focus lifecycle ok');
'''.replace('__DRAG_JS__', repr(drag_js))

        try:
            node_binary = subprocess.run(
                ['node', '--version'],
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            self.skipTest('node binary unavailable; skipping focus-loss property DOM test')
        if node_binary.returncode != 0:
            self.skipTest('node binary unavailable; skipping focus-loss property DOM test')

        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as handle:
            handle.write(harness)
            temp_path = handle.name
        try:
            completed = subprocess.run(
                ['node', temp_path],
                capture_output=True,
                text=True,
                check=False,
            )
        finally:
            os.unlink(temp_path)
        if completed.returncode != 0:
            self.fail(
                'keyboard-selected property focus lifecycle harness failed:\n'
                f'stdout={completed.stdout}\nstderr={completed.stderr}'
            )
        self.assertIn('keyboard-selected property focus lifecycle ok', completed.stdout)

    def test_focused_hand_card_persists_across_turns_and_round_trips(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])
        action_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)

        response = self.client.get(board_url)
        content = response.content.decode()
        self.assertIn('data-focused-hand-card="1"', content)
        self.assertIn('name="focused_hand_card" value="1"', content)

        self.client.post(action_url, {"action": "draw", "focused_hand_card": "4"})
        self.human_participant.refresh_from_db()
        self.assertEqual(self.human_participant.focusedHandCard, 4)

        self.client.post(action_url, {"action": "end_turn", "focused_hand_card": "abc"})
        self.human_participant.refresh_from_db()
        self.assertEqual(self.human_participant.focusedHandCard, 4)

        response = self.client.get(board_url)
        self.assertIn('data-focused-hand-card="4"', response.content.decode())

    def test_zero_allowances_keep_staged_ghosts_and_facedown_cards_focusable_via_dom(self):
        import os
        import subprocess
        import tempfile

        static_dir = os.path.join(os.path.dirname(__file__), '..', 'var', 'www', 'static')
        with open(os.path.join(static_dir, 'cardDragDrop.js')) as js_file:
            drag_js = js_file.read()

        harness = FAKE_ELEMENT_DATASET_CORE + r'''
const documentListeners = {};
const body = new FakeElement('body');
const playerScreen = new FakeElement('div', 'playerScreen');
body.appendChild(playerScreen);

const placeCard = (card, left, top) => {
    card.getBoundingClientRect = () => ({ left, top, width: 100, height: 140 });
};
const makeHiddenInput = (name, value) => {
    const input = new FakeElement('input');
    input.setAttribute('type', 'hidden');
    input.setAttribute('name', name);
    input.setAttribute('value', String(value));
    return input;
};

const enemyTable = new FakeElement('ul', 'enemyBoards basic-mat table');
playerScreen.appendChild(enemyTable);
const enemyBoard = new FakeElement('li', 'enemyBoard');
enemyTable.appendChild(enemyBoard);
const enemyLanes = new FakeElement('ul', 'lanes');
enemyBoard.appendChild(enemyLanes);
const enemyLane = new FakeElement('li', 'lane Intelligence');
enemyLanes.appendChild(enemyLane);
const enemyCardRow = new FakeElement('ul', 'cardRow');
enemyCardRow.setAttribute('title', 'cards');
enemyLane.appendChild(enemyCardRow);
const enemyCard = new FakeElement('li', 'cardContainer faceDown');
enemyCard.setAttribute('tabindex', '0');
enemyCard.appendChild(makeHiddenInput('card_id', 900));
enemyCardRow.appendChild(enemyCard);
placeCard(enemyCard, 500, 60);

const playerTable = new FakeElement('ul', 'basic-mat table');
playerScreen.appendChild(playerTable);
const playerBoard = new FakeElement('div', 'playerBoard');
playerTable.appendChild(playerBoard);
const lanesEl = new FakeElement('ul', 'lanes');
playerBoard.appendChild(lanesEl);

const playerLane = new FakeElement('li', 'lane Speed');
lanesEl.appendChild(playerLane);
const hologramRow = new FakeElement('ul', 'hologramRow');
playerLane.appendChild(hologramRow);
const cardRow = new FakeElement('ul', 'cardRow');
cardRow.setAttribute('title', 'cards');
playerLane.appendChild(cardRow);
const trustedRow = new FakeElement('ul', 'cardRow');
trustedRow.setAttribute('title', 'trustedCards');
playerLane.appendChild(trustedRow);

const fieldCard = new FakeElement('li', 'cardContainer faceDown');
fieldCard.setAttribute('tabindex', '0');
fieldCard.dataset.sourceLane = '2';
fieldCard.dataset.sourceOrdinal = '1';
fieldCard.appendChild(makeHiddenInput('card_id', 611));
fieldCard.appendChild(new FakeElement('div', 'card back smallCard'));
cardRow.appendChild(fieldCard);
placeCard(fieldCard, 10, 20);

const faceUpCard = new FakeElement('li', 'cardContainer');
faceUpCard.appendChild(makeHiddenInput('card_id', 612));
cardRow.appendChild(faceUpCard);
placeCard(faceUpCard, 300, 20);

const trustedCard = new FakeElement('li', 'cardContainer');
trustedCard.setAttribute('card_id', '550');
trustedCard.appendChild(makeHiddenInput('card_id', 550));
trustedRow.appendChild(trustedCard);
placeCard(trustedCard, 400, 60);

const deckHand = new FakeElement('div', 'deckHand handContainer');
playerTable.appendChild(deckHand);
const handScroll = new FakeElement('div', 'hand-scroll');
deckHand.appendChild(handScroll);
const handList = new FakeElement('ul', 'hand');
handScroll.appendChild(handList);
const makeHandCard = (cardId, lane) => {
    const card = new FakeElement('li', 'cardContainer');
    card.setAttribute('tabindex', '0');
    card.setAttribute('draggable', 'true');
    card.dataset.sourceLane = '0';
    card.appendChild(makeHiddenInput('card_id', cardId));
    card.appendChild(makeHiddenInput('lane', lane));
    handList.appendChild(card);
    return card;
};
const handA = makeHandCard(201, 1);
const handB = makeHandCard(202, 2);
const handC = makeHandCard(203, 4);

const endTurnForm = new FakeElement('form', 'cardActionForm end-turn');
playerScreen.appendChild(endTurnForm);
const endTurnButton = new FakeElement('button', 'end-turn');
endTurnForm.appendChild(endTurnButton);

const fakeDocument = {
    documentElement: { contains: () => true },
    querySelector(selector) { return body.querySelector(selector); },
    querySelectorAll(selector) { return body.querySelectorAll(selector); },
    getElementById(id) {
        if (id === 'turnLimits') return turnLimits;
        for (const el of descendantsInOrder(body)) {
            if (el.id === id) return el;
        }
        return null;
    },
    createElement: (tag) => new FakeElement(tag),
    createElementNS: () => new FakeElement('svg'),
    addEventListener(event, handler) {
        (documentListeners[event] ??= []).push(handler);
    },
    removeEventListener(event, handler) {
        documentListeners[event] = (documentListeners[event] ?? []).filter((h) => h !== handler);
    },
    hidden: false,
    visibilityState: 'visible',
    body,
    activeElement: null,
};
const turnLimits = new FakeElement('div');
turnLimits.id = 'turnLimits';
turnLimits.dataset = {
    intCount: '2', spdCount: '0', tactics: '0',
    drawn: '0', played: '0', flipped: '0',
    focusedHandCard: '1',
    drawBlockedTitle: 'draw blocked',
    playBlockedTitle: 'play blocked',
    flipBlockedTitle: 'flip blocked',
};

let cookieWrites = 0;
Object.defineProperty(fakeDocument, 'cookie', {
    set() { cookieWrites += 1; },
    get() { return `writes:${cookieWrites}`; },
});

for (const el of [body, playerScreen, playerBoard, fieldCard, handA, handB, handC, endTurnForm, endTurnButton]) {
    el.focus = () => { fakeDocument.activeElement = el; };
    el.blur = () => { if (fakeDocument.activeElement === el) fakeDocument.activeElement = body; };
}

global.document = fakeDocument;
global.window = {
    addEventListener() {},
    removeEventListener() {},
    cardDragDrop: null,
    location: { pathname: '/MMM/game/1/board/1/action/' },
};
global.CSS = { escape: (value) => String(value) };
global.Element = function Element() {};
global.MutationObserver = function () {
    this.observe = () => {};
    this.disconnect = () => {};
};

const dragCode = __DRAG_JS__;
eval(dragCode);

(documentListeners['DOMContentLoaded'] || []).forEach((entry) => entry());
const system = global.window.cardDragDrop;
if (!system) throw new Error('cardDragDrop not instantiated');

const keyboardHandlers = documentListeners['keydown'] ?? [];
const pressKey = (key) => {
    let prevented = false;
    const event = {
        key,
        repeat: false,
        target: fakeDocument.activeElement,
        ctrlKey: false,
        altKey: false,
        metaKey: false,
        shiftKey: false,
        preventDefault() { prevented = true; },
    };
    keyboardHandlers.forEach((entry) => entry(event));
    return prevented;
};
const assert = (label, condition) => {
    if (!condition) throw new Error('FAILED: ' + label);
    console.log('ok: ' + label);
};
const state = () => system.keyboardSelection;
const fieldCollection = () => system.control.navigator.focusableFieldCards();
const activeIs = (element) => fakeDocument.activeElement === element;
const collectorLacks = (card) => !fieldCollection().includes(card);

fakeDocument.activeElement = fieldCard;
assert('the face-down lane card turns ghostly without losing its flip tab stop',
    (() => {
        system.onFaceDownCardClick({ currentTarget: fieldCard, target: fieldCard }, 2);
        return fieldCard.classList.contains('ghost') && fieldCard.getAttribute('tabindex') === '0';
    })());
const flipHologram = hologramRow.children.filter(
    (el) => el.getAttribute('data-flip-for-card-id') === '611',
)[0];
assert('the lane flip renders a face-up ghost hologram', Boolean(flipHologram));
const flipClone = flipHologram.querySelector('.cardContainer');
assert('the face-up flip clone keeps no faceDown marker and no tab stop',
    flipClone.classList.contains('faceUp') && !flipClone.classList.contains('faceDown') &&
    flipClone.getAttribute('tabindex') === null);
assert('face-up and enemy cards stay outside the field focus collection',
    collectorLacks(flipClone) && collectorLacks(faceUpCard) &&
    collectorLacks(trustedCard) && collectorLacks(enemyCard));

fakeDocument.activeElement = handA;
assert('typing digit 1 opens a play preview for card A',
    pressKey('1') && state().selectedCard === handA && state().lanePreviewActive === true);
const previewClone = fakeDocument.querySelectorAll('.hologram.keyboard-preview .cardContainer')[0];
assert('the play preview is a face-up copy without a tab stop',
    previewClone && previewClone.classList.contains('faceUp') &&
    previewClone.getAttribute('tabindex') === null);

assert('Enter stages the play and spends the last play allowance',
    pressKey('Enter') && handA.classList.contains('ghost') && system.staged.plays === 1);
const stagedClone = fakeDocument.querySelectorAll(
    '.hologram.keyboard-staged .cardContainer',
)[0];
console.log('DEBUG stagedClone=', stagedClone ? 'yes' : 'no',
    stagedClone ? [...stagedClone.classes].join('|') : '',
    stagedClone ? stagedClone.getAttribute('data-staged-for-card-id') : '',
    stagedClone ? stagedClone.getAttribute('tabindex') : '',
    stagedClone ? stagedClone.classList.contains('faceDown') : '',
    stagedClone ? stagedClone.dataset.stagedForCardId : '');
assert('the staged lane copy links the played hand card id',
    stagedClone && stagedClone.parentNode.getAttribute('data-staged-for-card-id') === '201');
assert('the staged lane copy is a face-down copy with a tab stop',
    stagedClone.classList.contains('faceDown') && stagedClone.getAttribute('tabindex') === '0');
placeCard(stagedClone, 60, 20);
placeCard(flipClone, 200, 20);
stagedClone.focus = () => { fakeDocument.activeElement = stagedClone; };
stagedClone.blur = () => { if (fakeDocument.activeElement === stagedClone) fakeDocument.activeElement = body; };
assert('the played hand ghost keeps its tab stop once plays are exhausted',
    handA.getAttribute('tabindex') === '0' && !handA.classList.contains('blocked'));
assert('plain unplayed hand cards lose the tab stop while plays are blocked',
    handB.getAttribute('tabindex') === null && handB.classList.contains('blocked') &&
    handC.getAttribute('tabindex') === null && handC.classList.contains('blocked'));
assert('the keyboard order carries only the staged ghost',
    system.orderableKeyboardCards().length === 1 &&
    system.orderableKeyboardCards().includes(handA));
assert('face-down field cards stay in the focus collection with flips blocked',
    fieldCollection().includes(fieldCard) && fieldCollection().includes(stagedClone));
const guardCookieWrites = cookieWrites;

fakeDocument.activeElement = stagedClone;
assert('ArrowDown from the field focuses the played ghost without selecting it',
    pressKey('ArrowDown') && activeIs(handA) && state().selectedCard === null &&
    state().ghostFlip === false && state().digitBuffer === '');
assert('ghost focus with no flips left writes no flip cookie', cookieWrites === guardCookieWrites);
pressKey('Enter');
assert('Enter on the focused ghost starts no flip selection or mutation without flips',
    state().selectedCard === null && state().digitBuffer === '' &&
    cookieWrites === guardCookieWrites && activeIs(handA));
assert('ArrowRight from the lone ghost exits to the end turn button',
    pressKey('ArrowRight') && activeIs(endTurnButton) && state().selectedCard === null);
assert('ArrowUp from end turn refocuses the played ghost without selecting it',
    pressKey('ArrowUp') && activeIs(handA) && state().selectedCard === null &&
    state().digitBuffer === '' && cookieWrites === guardCookieWrites);

fakeDocument.activeElement = handA;
assert('ArrowUp from the hand reaches the blocked face-down field card',
    pressKey('ArrowUp') && activeIs(fieldCard) && state().selectedCard === null);
assert('Enter on the blocked face-down card flips nothing',
    !pressKey('Enter') && cookieWrites === guardCookieWrites &&
    hologramRow.children.filter(
        (el) => el.getAttribute('data-flip-for-card-id') === '611',
    ).length === 1);

fakeDocument.activeElement = fieldCard;
assert('field ArrowRight steps onto the face-down staged copy',
    pressKey('ArrowRight') && activeIs(stagedClone));
fakeDocument.activeElement = stagedClone;
assert('field ArrowRight stops before face-up, trusted and enemy cards',
    !pressKey('ArrowRight') && activeIs(stagedClone));
fakeDocument.activeElement = stagedClone;
assert('field ArrowLeft steps back to the face-down lane card',
    pressKey('ArrowLeft') && activeIs(fieldCard));
fakeDocument.activeElement = fieldCard;
assert('field ArrowLeft from the leftmost face-down card is a boundary no-op',
    !pressKey('ArrowLeft') && activeIs(fieldCard) && state().selectedCard === null);

console.log('zero allowance focusability ok');
'''.replace('__DRAG_JS__', repr(drag_js))

        try:
            node_binary = subprocess.run(
                ['node', '--version'],
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            self.skipTest('node binary unavailable; skipping zero allowance focusability test')
        if node_binary.returncode != 0:
            self.skipTest('node binary unavailable; skipping zero allowance focusability test')

        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as handle:
            handle.write(harness)
            temp_path = handle.name
        try:
            completed = subprocess.run(
                ['node', temp_path],
                capture_output=True,
                text=True,
                check=False,
            )
        finally:
            os.unlink(temp_path)
        if completed.returncode != 0:
            self.fail(
                'zero allowance focusability harness failed:\n'
                f'stdout={completed.stdout}\nstderr={completed.stderr}'
            )
        self.assertIn('zero allowance focusability ok', completed.stdout)


class ChallengeFormParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inputs = []
        self.labels = []
        self.input_end_tags = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "input":
            self.inputs.append(attributes)
        elif tag == "label":
            self.labels.append(attributes)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag == "input":
            self.input_end_tags.append(tag)


class ChallengePageTests(TestCase):
    radio_names = ("challengePlayer", "startingDeck", "startingCard")

    def _create_form_fixture(self, saved_decks):
        challenger = Player.objects.create(name="Challenger")
        opponents = [
            Player.objects.create(name="Opponent One"),
            Player.objects.create(name="Opponent Two"),
        ]
        owner_history = CardOwnerHistory.objects.create(cardOwner=challenger)
        cards = []
        for index in range(2):
            card = Card.objects.create(
                title=f"Starting card {index + 1}",
                artSource="static" if index == 0 else "",
                cardType=index,
            )
            card.ownerHistory.add(owner_history)
            cards.append(card)

        for index, opponent in enumerate(opponents):
            opponent_history = CardOwnerHistory.objects.create(cardOwner=opponent)
            opponent_card = Card.objects.create(
                title=f"Opponent card {index + 1}",
                artSource="",
                cardType=0,
            )
            opponent_card.ownerHistory.add(opponent_history)

        decks = []
        if saved_decks:
            decks = [
                Deck.create(
                    challenger.id,
                    deckTitle="First deck",
                    newDescription="first deck description",
                    newDeckCards=[cards[0]],
                ),
                Deck.create(
                    challenger.id,
                    deckTitle="Second deck",
                    newDescription="second deck description",
                    newDeckCards=cards,
                ),
            ]

        response = self.client.get(reverse("MMM:createGame", args=[challenger.id]))
        return response, challenger, opponents, cards, decks

    def _parse_form(self, response):
        parser = ChallengeFormParser()
        parser.feed(response.content.decode())
        parser.close()
        return parser

    def _radio_groups(self, parser):
        return {
            name: [
                attributes
                for attributes in parser.inputs
                if attributes.get("type") == "radio"
                and attributes.get("name") == name
            ]
            for name in self.radio_names
        }

    def _assert_valid_radio_form(self, response):
        content = response.content.decode()
        parser = self._parse_form(response)
        self.assertNotIn("</input>", content)
        self.assertEqual(parser.input_end_tags, [])

        radio_inputs = [
            attributes
            for attributes in parser.inputs
            if attributes.get("type") == "radio"
        ]
        radio_ids = [attributes["id"] for attributes in radio_inputs]
        label_for_values = [attributes.get("for") for attributes in parser.labels]
        self.assertEqual(sorted(radio_ids), sorted(label_for_values))
        self.assertEqual(len(radio_ids), len(set(radio_ids)))

        groups = self._radio_groups(parser)
        for name, options in groups.items():
            self.assertTrue(options, f"missing {name} radio group")
            self.assertEqual(
                sum("checked" in option for option in options),
                1,
                f"expected one checked {name} option",
            )
            self.assertIn("checked", options[0])
            self.assertTrue(all("required" in option for option in options))
        return parser, groups

    def _form_data(self, parser, selected_values=None):
        selected_values = selected_values or {}
        form_data = {
            attributes["name"]: attributes["value"]
            for attributes in parser.inputs
            if attributes.get("name") in {"newGameIdValue", "challenger"}
        }
        groups = self._radio_groups(parser)
        for name, options in groups.items():
            selected_value = selected_values.get(name)
            selected_option = next(
                (
                    option
                    for option in options
                    if option.get("value") == selected_value
                ),
                next(option for option in options if "checked" in option),
            )
            form_data[name] = selected_option["value"]
        return form_data

    def test_existing_deck_form_defaults_and_submits_through_initialize_game(self):
        response, challenger, opponents, cards, decks = self._create_form_fixture(
            saved_decks=True
        )
        parser, groups = self._assert_valid_radio_form(response)

        self.assertIn("staticCard", response.content.decode())
        self.assertEqual(len(groups["startingDeck"]), len(decks))
        form_data = self._form_data(parser)
        game_id = int(form_data["newGameIdValue"])

        initialize_response = self.client.post(
            reverse("MMM:initializeGame"), form_data
        )

        self.assertRedirects(
            initialize_response,
            reverse("MMM:viewGameAsPlayer", args=[game_id, challenger.id]),
        )
        human_participant = BattleParticipant.objects.get(
            player_id=challenger.id,
            battles__game__id=game_id,
        )
        self.assertEqual(human_participant.startingCard_id, cards[0].id)
        self.assertEqual(human_participant.deck_id, decks[0].id)
        self.assertTrue(
            BattleParticipant.objects.filter(
                player_id=opponents[0].id,
                battles__game__id=game_id,
            ).exists()
        )

    def test_challenge_form_posts_replacement_radio_options(self):
        response, challenger, opponents, cards, decks = self._create_form_fixture(
            saved_decks=True
        )
        parser, groups = self._assert_valid_radio_form(response)
        selected_values = {
            "challengePlayer": groups["challengePlayer"][1]["value"],
            "startingDeck": groups["startingDeck"][1]["value"],
            "startingCard": groups["startingCard"][1]["value"],
        }
        form_data = self._form_data(parser, selected_values)
        game_id = int(form_data["newGameIdValue"])

        initialize_response = self.client.post(
            reverse("MMM:initializeGame"), form_data
        )

        self.assertRedirects(
            initialize_response,
            reverse("MMM:viewGameAsPlayer", args=[game_id, challenger.id]),
        )
        human_participant = BattleParticipant.objects.get(
            player_id=challenger.id,
            battles__game__id=game_id,
        )
        self.assertEqual(human_participant.startingCard_id, cards[1].id)
        self.assertEqual(human_participant.deck_id, decks[1].id)
        self.assertTrue(
            BattleParticipant.objects.filter(
                player_id=opponents[1].id,
                battles__game__id=game_id,
            ).exists()
        )

    def test_new_deck_fallback_is_checked_and_submits_through_initialize_game(self):
        response, challenger, opponents, cards, decks = self._create_form_fixture(
            saved_decks=False
        )
        parser, groups = self._assert_valid_radio_form(response)

        self.assertEqual(len(decks), 0)
        self.assertEqual(groups["startingDeck"][0]["id"], "startingDeckNew")
        self.assertEqual(groups["startingDeck"][0]["value"], "New")
        form_data = self._form_data(parser)
        game_id = int(form_data["newGameIdValue"])

        initialize_response = self.client.post(
            reverse("MMM:initializeGame"), form_data
        )

        self.assertRedirects(
            initialize_response,
            reverse("MMM:viewGameAsPlayer", args=[game_id, challenger.id]),
        )
        human_participant = BattleParticipant.objects.get(
            player_id=challenger.id,
            battles__game__id=game_id,
        )
        new_deck = human_participant.deck
        self.assertEqual(new_deck.cards.count(), len(cards))
        self.assertEqual(human_participant.startingCard_id, cards[0].id)
        self.assertTrue(
            BattleParticipant.objects.filter(
                player_id=opponents[0].id,
                battles__game__id=game_id,
            ).exists()
        )


class PlayerPageTests(TestCase):
    def _create_owned_card(self, player, title, card_type=0, art_source="", acquired_at=None):
        owner_history = CardOwnerHistory.objects.create(
            cardOwner=player,
            aquiredAt=acquired_at or timezone.now(),
        )
        card = Card.objects.create(
            title=title,
            artSource=art_source,
            cardType=card_type,
        )
        card.ownerHistory.add(owner_history)
        return card, owner_history

    def _collection_card_ids(self, response):
        return [
            int(card_id)
            for card_id in re.findall(
                r'href="[^\"]*/card/(\d+)/"',
                response.content.decode(),
            )
        ]

    def _create_challenge(self, challenger_name="Meg", include_opponent=True):
        challenger = Player.objects.create(name=challenger_name)
        card = Card.objects.create(title="Loot card", artSource="", cardType=0)
        deck = Deck.objects.create(
            title="Challenger deck",
            description="test deck",
            player=challenger,
        )
        challenger_participant = BattleParticipant.objects.create(
            player=challenger,
            startingCard=card,
            deck=deck,
            fled=False,
            defeated=False,
            computerControlled=False,
        )
        history = BattleHistory.objects.create(challenger=challenger)
        history.participants.add(challenger_participant)
        history.lootPile.add(card)
        game = Game.objects.create(title="Challenge game", history=history)

        if include_opponent:
            opponent = Player.objects.create(name="Opponent")
            opponent_deck = Deck.objects.create(
                title="Opponent deck",
                description="test deck",
                player=opponent,
            )
            opponent_participant = BattleParticipant.objects.create(
                player=opponent,
                startingCard=card,
                deck=opponent_deck,
                fled=False,
                defeated=False,
                computerControlled=True,
            )
            history.participants.add(opponent_participant)

        return challenger, history, game

    def test_player_page_uses_name_appropriate_possessives(self):
        lucas = Player.objects.create(name="Lucas")
        meg = Player.objects.create(name="Meg")
        uppercase = Player.objects.create(name="MARS")

        lucas_response = self.client.get(reverse("MMM:viewPlayer", args=[lucas.id]))
        meg_response = self.client.get(reverse("MMM:viewPlayer", args=[meg.id]))
        uppercase_response = self.client.get(
            reverse("MMM:viewPlayer", args=[uppercase.id])
        )

        self.assertContains(lucas_response, "<h1>Lucas' page</h1>")
        self.assertContains(meg_response, "<h1>Meg&#39;s page</h1>")
        self.assertContains(uppercase_response, "<h1>MARS' page</h1>")
        self.assertContains(lucas_response, 'alt="Lucas&#39; profile picture"')
        self.assertContains(meg_response, 'alt="Meg&#39;s profile picture"')

    def test_player_profile_alt_text_is_escaped_without_changing_name(self):
        player = Player.objects.create(name="O'Reilly & Co")

        response = self.client.get(reverse("MMM:viewPlayer", args=[player.id]))

        self.assertContains(
            response,
            'alt="O&#39;Reilly &amp; Co&#39;s profile picture"',
        )
        self.assertContains(response, "Welcome O&#39;Reilly &amp; Co")

    def test_challenge_card_is_one_keyboard_link_with_valid_metadata_markup(self):
        challenger, history, game = self._create_challenge()

        response = self.client.get(reverse("MMM:viewPlayer", args=[challenger.id]))
        content = response.content.decode()

        expected_url = reverse("MMM:viewBoard", args=[game.id, challenger.id])
        self.assertContains(
            response,
            f'<a class="challenge-card-link" href="{expected_url}" draggable="false">',
        )
        self.assertContains(response, '<li class="challenge-card">')
        self.assertContains(response, '<h3 class="challenge-card-title">Game 1</h3>')
        self.assertContains(
            response,
            'class="challenge-card-subtitle challenge-card-meta"',
        )
        self.assertContains(
            response,
            'challenge-card-loot">lootPile: Loot card</p>',
        )
        self.assertContains(response, "(Started ")
        self.assertContains(response, "Meg")
        self.assertContains(response, "versus")
        self.assertContains(response, "Opponent")
        self.assertNotContains(response, "challenge-result-badge")

        challenge_link = re.search(
            r'<a class="challenge-card-link"[^>]*>(.*?)</a>',
            content,
            re.DOTALL,
        )
        self.assertIsNotNone(challenge_link)
        self.assertNotIn("<a", challenge_link.group(1))

        participant_list = re.search(
            r'<ul class="challenge-participants">(.*?)</ul>',
            content,
            re.DOTALL,
        )
        self.assertIsNotNone(participant_list)
        self.assertNotIn("<p", participant_list.group(1))
        self.assertEqual(
            len(re.findall(r"<li(?:\s|>)", participant_list.group(1))),
            history.participants.count() + 1,
        )

    def test_finished_challenge_shows_result_badge_and_links_to_board(self):
        winner, winner_history, winner_game = self._create_challenge(
            challenger_name="Winnie"
        )
        loser, loser_history, loser_game = self._create_challenge(
            challenger_name="Loes"
        )
        fleer, fleer_history, fleer_game = self._create_challenge(
            challenger_name="Vlinder"
        )

        winner_opponent = winner_history.participants.exclude(
            player_id=winner.id
        ).get()
        winner_opponent.defeated = True
        winner_opponent.save()

        loser_own_participant = loser_history.participants.get(player_id=loser.id)
        loser_own_participant.defeated = True
        loser_own_participant.save()

        fleer_own_participant = fleer_history.participants.get(player_id=fleer.id)
        fleer_own_participant.fled = True
        fleer_own_participant.save()

        for challenger, game, result_class, result_label in (
            (winner, winner_game, "won", "Won"),
            (loser, loser_game, "lost", "Lost"),
            (fleer, fleer_game, "fled", "Fled"),
        ):
            response = self.client.get(reverse("MMM:viewPlayer", args=[challenger.id]))
            self.assertContains(
                response,
                '<a class="challenge-card-link" '
                f'href="{reverse("MMM:viewBoard", args=[game.id, challenger.id])}" '
                'draggable="false">',
            )
            self.assertContains(
                response,
                'class="challenge-result-badge '
                f'challenge-result--{result_class}">{result_label}</span>',
            )
            for absent_class in {"won", "lost", "fled"} - {result_class}:
                self.assertNotContains(response, f"challenge-result--{absent_class}")

    def test_player_page_keeps_empty_challenge_participant_state(self):
        challenger, _, _ = self._create_challenge(include_opponent=False)
        empty_history = BattleHistory.objects.create(challenger=challenger)
        empty_game = Game.objects.create(title="Empty challenge", history=empty_history)

        response = self.client.get(reverse("MMM:viewPlayer", args=[challenger.id]))

        self.assertContains(response, "No participants")
        self.assertContains(response, f"game/{empty_game.id}/{challenger.id}")

    def test_owned_cards_sort_by_case_insensitive_name_with_static_titles(self):
        player = Player.objects.create(name="Collector")
        static_card, _ = self._create_owned_card(
            player,
            "Zulu of Clubs",
            art_source="static",
        )
        image_card, _ = self._create_owned_card(
            player,
            "alpha image",
            art_source="cards/alpha.jpg",
        )
        middle_card, _ = self._create_owned_card(player, "Bravo", art_source="")

        response = self.client.get(
            reverse("MMM:viewPlayer", args=[player.id]) + "?sort=name"
        )

        self.assertEqual(
            self._collection_card_ids(response),
            [image_card.id, middle_card.id, static_card.id],
        )
        self.assertContains(response, "staticCard")
        self.assertContains(response, f"card/{static_card.id}/")
        self.assertContains(response, f"card/{image_card.id}/")

    def test_owned_cards_sort_by_numeric_card_type_then_name(self):
        player = Player.objects.create(name="Collector")
        cards = [
            self._create_owned_card(player, "Resolve", card_type=3)[0],
            self._create_owned_card(player, "Intelligence", card_type=0)[0],
            self._create_owned_card(player, "Viciousness", card_type=2)[0],
            self._create_owned_card(player, "Speed", card_type=1)[0],
        ]

        response = self.client.get(
            reverse("MMM:viewPlayer", args=[player.id]) + "?sort=type"
        )

        self.assertEqual(
            self._collection_card_ids(response),
            [cards[1].id, cards[3].id, cards[2].id, cards[0].id],
        )

    def test_owned_cards_date_sort_uses_latest_current_player_acquisition(self):
        player = Player.objects.create(name="Collector")
        other_player = Player.objects.create(name="Former owner")
        now = timezone.now()
        early = now - timedelta(days=30)
        late = now - timedelta(days=2)
        transferred_at = now - timedelta(days=1)

        older_card, early_history = self._create_owned_card(
            player,
            "Older card",
            acquired_at=early,
        )
        newer_card, _ = self._create_owned_card(
            player,
            "Newer card",
            acquired_at=late,
        )
        newer_card.ownerHistory.add(early_history)

        transferred_card, _ = self._create_owned_card(
            player,
            "Transferred card",
            acquired_at=early,
        )
        other_history = CardOwnerHistory.objects.create(
            cardOwner=other_player,
            aquiredAt=transferred_at,
        )
        transferred_card.ownerHistory.add(other_history)

        response = self.client.get(
            reverse("MMM:viewPlayer", args=[player.id]) + "?sort=date"
        )

        self.assertEqual(
            self._collection_card_ids(response),
            [newer_card.id, older_card.id],
        )
        self.assertNotContains(response, f"card/{transferred_card.id}/")

    def test_default_and_invalid_owned_card_sort_keep_default_order_and_links(self):
        player, _, game = self._create_challenge()
        first_card, _ = self._create_owned_card(player, "Zulu")
        second_card, _ = self._create_owned_card(player, "Alpha")
        player_url = reverse("MMM:viewPlayer", args=[player.id])

        default_response = self.client.get(player_url)
        invalid_response = self.client.get(player_url + "?sort=unsupported")

        self.assertEqual(
            self._collection_card_ids(default_response),
            [first_card.id, second_card.id],
        )
        self.assertEqual(
            self._collection_card_ids(invalid_response),
            [first_card.id, second_card.id],
        )
        self.assertContains(
            default_response,
            'class="collection-sort-control is-active"',
        )
        self.assertContains(default_response, f'href="{player_url}"')
        self.assertContains(
            default_response,
            'aria-current="true">Default',
        )
        for sort_key, label in (
            ("name", "Name"),
            ("type", "Type"),
            ("date", "Date achieved"),
        ):
            self.assertContains(
                default_response,
                f'href="{player_url}?sort={sort_key}"',
            )
            self.assertContains(default_response, label)
            sorted_response = self.client.get(player_url + f"?sort={sort_key}")
            self.assertContains(
                sorted_response,
                'class="collection-sort-control is-active"',
            )
            self.assertContains(sorted_response, f'aria-current="true">{label}')
        self.assertContains(
            invalid_response,
            f'href="{player_url}?sort=name"',
        )
        self.assertContains(
            invalid_response,
            f"game/{game.id}/board/{player.id}",
        )
        self.assertContains(
            invalid_response,
            f"card/{first_card.id}/",
        )


class SpecialTimelineTests(TestCase):
    """Unit tests for the special draw sequence timeline construction."""

    def setUp(self):
        self.human = Player.objects.create(name="Human")
        self.bot = Player.objects.create(name="Bot")

        human_owner = CardOwnerHistory.objects.create(cardOwner=self.human)
        bot_owner = CardOwnerHistory.objects.create(cardOwner=self.bot)

        # Create enough cards for testing (need more than default deck for shuffle tests)
        self.human_cards = [
            Card.objects.create(title=f"H-{i}", artSource="", cardType=i % 4)
            for i in range(12)
        ]
        for card in self.human_cards:
            card.ownerHistory.add(human_owner)

        self.bot_cards = [
            Card.objects.create(title=f"B-{i}", artSource="", cardType=i % 4)
            for i in range(12)
        ]
        for card in self.bot_cards:
            card.ownerHistory.add(bot_owner)

        self.human_deck = Deck.create(
            self.human.id, deckTitle="HD", newDescription="", newDeckCards=self.human_cards,
        )
        self.bot_deck = Deck.create(
            self.bot.id, deckTitle="BD", newDescription="", newDeckCards=self.bot_cards,
        )

        history = BattleHistory.objects.create(challenger=self.human)
        self.game = Game.objects.create(title="Test", history=history, roundNumber=0)
        self.human_participant = history.addHumanChallenger(
            challengerPlayer_id=self.human.id,
            startingCard_id=self.human_cards[0].id,
            deck_id=self.human_deck.id,
        )
        self.bot_participant = history.addRobotChallenger(
            challengerPlayer_id=self.bot.id,
            startingCard_id=self.bot_cards[0].id,
            deck_id=self.bot_deck.id,
        )

        # Confirm the challenge to initialize game state (creates GameCards)
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)

    def _reset_all_cards_to_deck(self, participant=None):
        """Move all of a participant's cards back to the deck."""
        if participant is None:
            participant = self.human_participant
        for gc in GameCard.objects.filter(game_id=self.game.id, user_id=participant.id):
            gc.state.reset()
            gc.state.save()

    def test_build_shuffle_step_excludes_trusted_and_facedown(self):
        """Verify shuffle-back step only includes untrusted face-up + hand cards."""
        from MMM.special_timeline import build_shuffle_step

        self._reset_all_cards_to_deck()
        gc = GameCard.objects.filter(game_id=self.game.id, user_id=self.human_participant.id)
        cards = list(gc)

        # Need at least 4 cards; starting card is in a lane, others are in deck
        self.assertGreaterEqual(len(cards), 4)

        # Cards start in deck. Draw them to hand first, then play to lanes.
        cards[0].state.draw()
        cards[0].state.updateOrdinal(1)
        cards[0].state.save()

        cards[1].state.draw()
        cards[1].state.updateOrdinal(2)
        cards[1].state.save()

        cards[2].state.draw()
        cards[2].state.updateOrdinal(3)
        cards[2].state.save()

        cards[3].state.draw()
        cards[3].state.updateOrdinal(4)
        cards[3].state.save()

        # Now play cards from hand to lanes
        # Card 0 stays in hand (already drawn above)

        # Card 1: face-up untrusted in lane 1
        cards[1].state.play(1)
        cards[1].state.reveal()
        cards[1].state.updateOrdinal(1)
        cards[1].state.save()

        # Card 2: face-up trusted in lane 2
        cards[2].state.play(2)
        cards[2].state.reveal()
        cards[2].state.trust()
        cards[2].state.updateOrdinal(1)
        cards[2].state.save()

        # Card 3: face-down untrusted in lane 3
        cards[3].state.play(3)
        cards[3].state.updateOrdinal(1)
        cards[3].state.save()  # faceDown=True by default

        steps = build_shuffle_step(self.human_participant)
        self.assertEqual(len(steps), 1)
        step = steps[0]
        self.assertEqual(step["kind"], "shuffle-back")

        affected_ids = [c["cardId"] for c in step["affectedCards"]]
        # Card 0 (hand) should be included
        self.assertIn(cards[0].id, affected_ids)
        # Card 1 (face-up untrusted) should be included
        self.assertIn(cards[1].id, affected_ids)
        # Card 2 (trusted) should NOT be included
        self.assertNotIn(cards[2].id, affected_ids)
        # Card 3 (face-down) should NOT be included
        self.assertNotIn(cards[3].id, affected_ids)

    def test_build_int_timeline_structure(self):
        """Verify intSpecial produces correct timeline steps."""
        from MMM.special_timeline import build_int_timeline

        self._reset_all_cards_to_deck()
        gc = GameCard.objects.filter(game_id=self.game.id, user_id=self.human_participant.id)
        cards = list(gc)

        # Draw some cards to hand
        cards[1].state.draw()
        cards[1].state.updateOrdinal(1)
        cards[1].state.save()
        cards[2].state.draw()
        cards[2].state.updateOrdinal(2)
        cards[2].state.save()

        timeline = []
        build_int_timeline(self.human_participant, 3, timeline)

        self.assertGreaterEqual(len(timeline), 2)
        # Step 0 should be special-trigger
        self.assertEqual(timeline[0]["kind"], "special-trigger")
        self.assertIn("enacts master plan", timeline[0]["banner"])
        self.assertEqual(timeline[0]["lane"], 1)  # Intelligence lane

        # Should have card-effect steps
        card_effect_steps = [s for s in timeline if s["kind"] == "card-effect"]
        self.assertGreaterEqual(len(card_effect_steps), 1)

        # Verify each step has correct participantId
        for step in timeline:
            self.assertEqual(step["participantId"], self.human_participant.id)

    def test_build_res_timeline_structure(self):
        """Verify resSpecial produces correct timeline steps."""
        from MMM.special_timeline import build_res_timeline

        self._reset_all_cards_to_deck()
        gc = GameCard.objects.filter(game_id=self.game.id, user_id=self.human_participant.id)
        cards = list(gc)

        # Draw cards to hand first, then play to Resolve lane
        cards[1].state.draw()
        cards[1].state.updateOrdinal(1)
        cards[1].state.save()
        cards[2].state.draw()
        cards[2].state.updateOrdinal(2)
        cards[2].state.save()

        cards[1].state.play(4)
        cards[1].state.reveal()
        cards[1].state.updateOrdinal(1)
        cards[1].state.save()
        cards[2].state.play(4)
        cards[2].state.reveal()
        cards[2].state.updateOrdinal(2)
        cards[2].state.save()

        timeline = []
        build_res_timeline(self.human_participant, 2, timeline)

        self.assertGreaterEqual(len(timeline), 2)
        # Step 0: special-trigger
        self.assertEqual(timeline[0]["kind"], "special-trigger")
        self.assertIn("holds and trusts", timeline[0]["banner"])
        self.assertEqual(timeline[0]["lane"], 4)  # Resolve lane

        # Step 1+: card-effect with trust flag
        card_effect_steps = [s for s in timeline if s["kind"] == "card-effect"]
        self.assertGreaterEqual(len(card_effect_steps), 1)
        for step in card_effect_steps:
            for c in step["affectedCards"]:
                self.assertTrue(c["trust"])

    def test_build_spd_timeline_rush_down(self):
        """Verify spdSpecial rush-down produces trigger step."""
        from MMM.special_timeline import build_spd_timeline

        opponent = self.bot_participant
        timeline = []
        result = build_spd_timeline(
            self.human_participant, 5, 10, opponent, timeline
        )

        # Rush down: result is empty
        self.assertEqual(result, "")
        self.assertGreaterEqual(len(timeline), 1)
        self.assertEqual(timeline[0]["kind"], "special-trigger")
        self.assertIn("rushes down", timeline[0]["banner"])
        self.assertEqual(timeline[0]["lane"], 2)  # Speed lane

    def test_build_spd_timeline_flee(self):
        """Verify spdSpecial flee produces trigger + participant-effect."""
        from MMM.special_timeline import build_spd_timeline, PARTICIPANT_EFFECT

        # Opponent has higher power but lower speed — we need to structure
        # stats so that power < opponentPower but speed > opponentSpd
        # Give opponent many cards to make opponentPower high
        gc = GameCard.objects.filter(game_id=self.game.id, user_id=self.bot_participant.id)
        for g in gc:
            g.state.reset()
            g.state.draw()
            g.state.save()
        for g in gc:
            g.state.play(1)
            g.state.reveal()
            g.state.save()

        opponent = self.bot_participant
        timeline = []
        result = build_spd_timeline(
            self.human_participant, 10, 0, opponent, timeline
        )

        # Flee: result contains "fled"
        self.assertIn("fled", result)
        self.assertGreaterEqual(len(timeline), 2)
        self.assertEqual(timeline[0]["kind"], "special-trigger")
        self.assertIn("flees", timeline[0]["banner"])
        # Should have a participant-effect step
        participant_effects = [s for s in timeline if s["kind"] == PARTICIPANT_EFFECT]
        self.assertGreaterEqual(len(participant_effects), 1)

    def test_build_spd_timeline_fail_flee(self):
        """Verify spdSpecial fail produces only trigger step."""
        from MMM.special_timeline import build_spd_timeline, PARTICIPANT_EFFECT

        # Give opponent many cards so opponentPower is high and opponentSpd is high
        gc = GameCard.objects.filter(game_id=self.game.id, user_id=self.bot_participant.id)
        for g in gc:
            g.state.reset()
            g.state.draw()
            g.state.save()
        for idx, g in enumerate(gc):
            lane = (idx % 4) + 1
            g.state.play(lane)
            g.state.reveal()
            g.state.save()

        opponent = self.bot_participant
        timeline = []
        result = build_spd_timeline(
            self.human_participant, 0, 0, opponent, timeline
        )

        # Fail flee: result is empty string
        self.assertEqual(result, "")
        self.assertGreaterEqual(len(timeline), 1)
        self.assertEqual(timeline[0]["kind"], "special-trigger")
        self.assertIn("fails to flee", timeline[0]["banner"])
        # No participant-effect
        participant_effects = [s for s in timeline if s["kind"] == PARTICIPANT_EFFECT]
        self.assertEqual(len(participant_effects), 0)

    def test_build_vis_timeline_no_resolve_card(self):
        """Verify visSpecial drain produces trigger + self-defeat."""
        from MMM.special_timeline import build_vis_timeline, PARTICIPANT_EFFECT

        self._reset_all_cards_to_deck()
        gc = GameCard.objects.filter(game_id=self.game.id, user_id=self.human_participant.id)
        cards = list(gc)
        # Move cards to lanes but ensure none are in lane 4 (Resolve) face-up
        for g in cards:
            if g.state.lane == 4 and not g.state.faceDown:
                g.state.trust()
                g.state.save()

        opponent = self.bot_participant
        timeline = []
        result = build_vis_timeline(self.human_participant, 5, opponent, timeline)

        # Drain
        self.assertIn("drains", result)
        self.assertGreaterEqual(len(timeline), 2)
        self.assertEqual(timeline[0]["kind"], "special-trigger")
        self.assertEqual(timeline[0]["lane"], 3)  # Viciousness

        participant_effects = [s for s in timeline if s["kind"] == PARTICIPANT_EFFECT]
        self.assertGreaterEqual(len(participant_effects), 1)

    def test_build_vis_timeline_win_outcome_after_resolve_trusted(self):
        """A successful vis attack must NOT read as a resolve drain.

        visSpecial trusts the resolve card before building the timeline, so
        re-deriving the outcome from trustable cards would report the drain
        banner. The explicit outcome/trusted-card arguments must win.
        """
        from MMM.special_timeline import (
            build_vis_timeline,
            PARTICIPANT_EFFECT,
        )

        # Give the human a face-up untrusted resolve card and trust it
        # (exactly what visSpecial does before recording the timeline).
        self._reset_all_cards_to_deck()
        gc = list(GameCard.objects.filter(
            game_id=self.game.id, user_id=self.human_participant.id
        ))
        resolve_card = gc[0]
        resolve_card.state.draw()
        resolve_card.state.play(4)
        resolve_card.state.reveal()
        resolve_card.state.updateOrdinal(1)
        resolve_card.state.save()
        resolve_card.state.trust()
        resolve_card.state.save()

        opponent = self.bot_participant
        timeline = []
        result = build_vis_timeline(
            self.human_participant, 5, opponent, timeline,
            outcome="win",
            trusted_res_card=resolve_card,
        )

        self.assertIn("attacks and defeats", result)
        self.assertNotIn("drains", result)
        self.assertGreaterEqual(len(timeline), 2)
        self.assertEqual(timeline[0]["kind"], "special-trigger")
        self.assertIn("attacks and defeats", timeline[0]["banner"])

        participant_effects = [s for s in timeline if s["kind"] == PARTICIPANT_EFFECT]
        self.assertGreaterEqual(len(participant_effects), 1)
        # The defeated participant is the OPPONENT, never the attacker.
        self.assertEqual(participant_effects[0]["defeatedParticipantId"], opponent.id)
        self.assertIsNone(participant_effects[0]["fledParticipantId"])

    def test_vis_special_win_defeats_opponent_and_records_attack_timeline(self):
        """End-to-end: winning via viciousness must not read as a resolve drain."""
        from MMM.battle_services import run_vis_special

        # Human: one face-up untrusted resolve card to spend.
        self._reset_all_cards_to_deck()
        gc = list(GameCard.objects.filter(
            game_id=self.game.id, user_id=self.human_participant.id
        ))
        resolve_card = gc[0]
        resolve_card.state.draw()
        resolve_card.state.play(4)
        resolve_card.state.reveal()
        resolve_card.state.updateOrdinal(1)
        resolve_card.state.save()

        timeline = []
        result = run_vis_special(self.human_participant, 5, timeline=timeline)

        # The human had resolve, so the attack succeeds and the OPPONENT loses.
        self.assertIn("attacks and defeats", result)
        self.assertNotIn("drains", result)
        self.human_participant.refresh_from_db()
        self.bot_participant.refresh_from_db()
        self.assertTrue(self.bot_participant.defeated)
        self.assertFalse(self.human_participant.defeated)

        banners = [step.get("banner", "") for step in timeline]
        self.assertTrue(any("attacks and defeats" in banner for banner in banners))
        self.assertFalse(any("drains" in banner for banner in banners))

    def test_normal_draw_produces_no_timeline(self):
        """Verify drawing a card normally (deck not emptied) produces no timeline."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        draw_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        response = self.client.post(draw_url, {"action": "draw"})

        # Normal draw should not have timeline script tag
        self.assertNotContains(response, 'id="timelineSteps"')

    def test_timeline_steps_are_json_serializable(self):
        """Verify timeline steps are plain dicts (JSON-serializable)."""
        import json
        from MMM.special_timeline import (
            build_trigger_step, build_card_effect_step,
            build_participant_effect_step, build_shuffle_step,
        )

        step = build_trigger_step(self.human_participant, "test banner", 1)
        json_str = json.dumps(step)
        self.assertIn("test banner", json_str)

        affected = [{"cardId": 1, "sourceLane": 0, "sourceOrdinal": 1, "destinationLane": 1, "destinationOrdinal": 1, "flipFaceUp": True, "trust": False}]
        step2 = build_card_effect_step(self.human_participant, affected)
        json_str2 = json.dumps(step2)
        self.assertIn("card-effect", json_str2)

        step3 = build_participant_effect_step(self.human_participant, "defeated", defeated_id=1)
        json_str3 = json.dumps(step3)
        self.assertIn("defeated", json_str3)

        step4 = build_shuffle_step(self.human_participant)
        json_str4 = json.dumps(step4)
        self.assertIn("shuffle-back", json_str4)

    def test_int_special_via_views_produces_card_effects(self):
        """Verify intSpecial (from views.py) produces card-effect steps after playCard.

        This tests the real flow: draw last card -> specialActions -> intSpecial,
        which calls playCard BEFORE building the timeline. The timeline should
        still include card-effect steps for the played cards.
        """
        from MMM.battle_services import run_int_special
        from MMM.special_timeline import SPECIAL_TRIGGER, CARD_EFFECT

        self._reset_all_cards_to_deck()
        gc = GameCard.objects.filter(game_id=self.game.id, user_id=self.human_participant.id)
        cards = list(gc)

        # Draw some cards to hand (simulate having a hand)
        cards[1].state.draw()
        cards[1].state.updateOrdinal(1)
        cards[1].state.save()
        cards[2].state.draw()
        cards[2].state.updateOrdinal(2)
        cards[2].state.save()

        # Verify cards are in hand before intSpecial
        hand_before = GameCard.objects.filter(
            game_id=self.game.id, user_id=self.human_participant.id, state__lane=0
        )
        self.assertGreaterEqual(len(hand_before), 2)

        # Call intSpecial with a timeline (this calls playCard then build_int_timeline)
        timeline = []
        try:
            run_int_special(self.human_participant, 3, timeline)
        except Exception as e:
            self.fail(f"intSpecial raised exception: {e}")

        self.assertGreaterEqual(len(timeline), 1)

        # Should have at least a trigger step
        self.assertEqual(timeline[0]["kind"], SPECIAL_TRIGGER)

        # Check that cards were actually played (no longer in hand)
        hand_after = GameCard.objects.filter(
            game_id=self.game.id, user_id=self.human_participant.id, state__lane=0
        )
        # Cards should have been moved out of hand
        self.assertEqual(len(hand_after), 0)

        # Check for card-effect steps — this is the critical assertion
        card_effect_steps = [s for s in timeline if s["kind"] == CARD_EFFECT]
        self.assertGreaterEqual(
            len(card_effect_steps), 1,
            "intSpecial should produce card-effect steps even after playCard moves cards. "
            "Bug: build_int_timeline looks for cards in hand after playCard already moved them."
        )


class BattlePagePolishBacktickOverlayTests(TestCase):
    def setUp(self):
        self.human = Player.objects.create(name="Human")
        self.bot = Player.objects.create(name="Bot")

        human_owner = CardOwnerHistory.objects.create(cardOwner=self.human)
        bot_owner = CardOwnerHistory.objects.create(cardOwner=self.bot)

        self.human_cards = [
            Card.objects.create(title=f"Human-{index}", artSource="", cardType=index % 4)
            for index in range(4)
        ]
        for card in self.human_cards:
            card.ownerHistory.add(human_owner)
        self.bot_cards = [
            Card.objects.create(title=f"Bot-{index}", artSource="", cardType=index % 4)
            for index in range(4)
        ]
        for card in self.bot_cards:
            card.ownerHistory.add(bot_owner)

        self.human_deck = Deck.create(
            self.human.id,
            deckTitle="Human deck",
            newDescription="test deck",
            newDeckCards=self.human_cards,
        )
        self.bot_deck = Deck.create(
            self.bot.id,
            deckTitle="Bot deck",
            newDescription="test deck",
            newDeckCards=self.bot_cards,
        )

        history = BattleHistory.objects.create(challenger=self.human)
        self.game = Game.objects.create(title="Test game", history=history, roundNumber=0)
        self.human_participant = history.addHumanChallenger(
            challengerPlayer_id=self.human.id,
            startingCard_id=self.human_cards[0].id,
            deck_id=self.human_deck.id,
        )
        self.bot_participant = history.addRobotChallenger(
            challengerPlayer_id=self.bot.id,
            startingCard_id=self.bot_cards[0].id,
            deck_id=self.bot_deck.id,
        )

    def _read_card_drag_drop_js(self):
        import os

        js_path = os.path.join(
            os.path.dirname(__file__), '..', 'var', 'www', 'static', 'cardDragDrop.js'
        )
        with open(js_path) as js_file:
            return js_file.read()

    def _slice_js_method(self, source, signature, end_marker):
        start = source.index(signature)
        end = source.index(end_marker, start)
        return source[start:end]

    def test_backtick_overlay_targets_exist_in_rendered_board(self):
        self.client.post(reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id]))
        response = self.client.get(reverse("MMM:viewBoard", args=[self.game.id, self.human.id]))
        content = response.content.decode()

        player_p_match = re.search(
            r'<div class="deckHand[^"]*">\s*(<p[^>]*>[\s\S]*?</p>)\s*<div class="hand-scroll"',
            content,
        )
        self.assertIsNotNone(
            player_p_match,
            "Player deck/hand counter <p> is not the first child of the deckHand container",
        )
        self.assertIn('Deck:', player_p_match.group(1))
        self.assertIn('| Hand:', player_p_match.group(1))

        enemy_p_match = re.search(
            r'<div class="enemyDeckHand">\s*(<p class="cardType[^"]*"[^>]*>[\s\S]*?</p>)'
            r'\s*<div class="deck-stack enemy-deck-stack"',
            content,
        )
        self.assertIsNotNone(
            enemy_p_match,
            "Enemy deck/hand counter <p class=\"cardType\"> is not the first child of "
            "<div class=\"enemyDeckHand\">",
        )
        self.assertIn('Deck:', enemy_p_match.group(1))
        self.assertIn('| Hand:', enemy_p_match.group(1))

        lane_finder = _LaneIndicatorFinder()
        lane_finder.feed(content)
        for lane_name in ('Intelligence', 'Speed', 'Visciousness', 'Resolve'):
            self.assertIn(
                lane_name,
                lane_finder.found,
                f"Lane <li class=\"lane {lane_name}\"> has no <p> direct child",
            )
            self.assertIn(lane_name, lane_finder.found[lane_name])

    def test_backtick_overlay_targets_are_visible_not_dev_only(self):
        self.client.post(reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id]))
        response = self.client.get(reverse("MMM:viewBoard", args=[self.game.id, self.human.id]))
        content = response.content.decode()

        def strip_blocks(source, pattern):
            return re.sub(pattern, '', source, flags=re.DOTALL)

        scrubbed = strip_blocks(content, r'<script\b[^>]*>[\s\S]*?</script>')
        scrubbed = strip_blocks(scrubbed, r'<template\b[^>]*>[\s\S]*?</template>')
        scrubbed = strip_blocks(scrubbed, r'<div\b[^>]*\bhidden\b[^>]*>[\s\S]*?</div>')

        self.assertRegex(
            scrubbed,
            r'<p class="debug-overlay">\s*Deck: \d+ \| Hand: \d+',
            "Player counter <p> must not be inside <script>, <template>, or hidden <div>",
        )
        self.assertRegex(
            scrubbed,
            r'<p class="cardType debug-overlay">Deck: \d+ \| Hand: \d+</p>',
            "Enemy counter <p class=\"cardType\"> must not be inside dev-only blocks",
        )
        for lane_name in ('Intelligence', 'Speed', 'Visciousness', 'Resolve'):
            self.assertRegex(
                scrubbed,
                rf'<p class="debug-overlay">\s*\d+ \| {lane_name}\s*</p>',
                f"Lane <p> for {lane_name} must not be inside dev-only blocks",
            )

    def test_backtick_dead_key_and_grave_dispatch_toggles_paragraphs_via_dom(self):
        import os
        import subprocess
        import tempfile

        drag_js = self._read_card_drag_drop_js()
        text_control_target = self._slice_js_method(
            drag_js,
            '    _isTextControlTarget(target) {',
            '    _keyboardTransitionActive() {',
        )
        end_turn_key = self._slice_js_method(
            drag_js,
            '    _isEndTurnKey(event) {',
            '    _isDrawKey(event) {',
        )
        draw_key = self._slice_js_method(
            drag_js,
            '    _isDrawKey(event) {',
            '    _findEndTurnControl() {',
        )
        keydown_handler = self._slice_js_method(
            drag_js,
            '    onKeyboardKeyDown(event) {',
            '    toggleDebugParagraphOverlay() {',
        )
        paragraph_toggle = self._slice_js_method(
            drag_js,
            '    toggleDebugParagraphOverlay() {',
            '    selectOrderedCard(',
        )

        harness_parts = [
            'const expectedSelector =',
            repr(
                '.playerScreen .deckHand > p, '
                '.playerScreen .enemyDeckHand > p, '
                '.playerScreen .lanes .lane > p'
            ) + ';',
            '',
            'const makeFakeParagraph = (name) => {',
            '    const paragraph = { name, toggledUp: 0 };',
            '    paragraph.classList = {',
            '        toggle(className) {',
            "            if (className !== 'debug-overlay-visible') {",
            '                throw new Error("unexpected toggled class " + className);',
            '            }',
            '            paragraph.toggledUp += 1;',
            '        },',
            '    };',
            '    return paragraph;',
            '};',
            '',
            'const playerCounter = makeFakeParagraph("player");',
            'const enemyCounter = makeFakeParagraph("enemy");',
            'const laneIndicator = makeFakeParagraph("lane");',
            'const paragraphTargets = [playerCounter, enemyCounter, laneIndicator];',
            '',
            'let recordedSelector = null;',
            'global.document = {',
            '    activeElement: null,',
            '    querySelectorAll(selector) {',
            '        if (!recordedSelector) recordedSelector = selector;',
            '        return paragraphTargets;',
            '    },',
            '};',
            '',
            'const system = { keyboardSelection: { selectedCard: null, digitBuffer: "" } };',
            'system._isTextControlTarget = eval(`(function ${' + repr(text_control_target) + '})`);',
            'system._isEndTurnKey = eval(`(function ${' + repr(end_turn_key) + '})`);',
            'system._isDrawKey = eval(`(function ${' + repr(draw_key) + '})`);',
            'system.onKeyboardKeyDown = eval(`(function ${' + repr(keydown_handler) + '})`);',
            'system.toggleDebugParagraphOverlay = eval(`(function ${' + repr(paragraph_toggle) + '})`);',
            '',
            'const dispatch = (descriptor) => {',
            '    playerCounter.toggledUp = 0;',
            '    enemyCounter.toggledUp = 0;',
            '    laneIndicator.toggledUp = 0;',
            '    recordedSelector = null;',
            '    const event = {',
            '        key: descriptor.key,',
            '        code: descriptor.code,',
            '        defaultPrevented: false,',
            '        repeat: false,',
            '        target: descriptor.target,',
            '        preventDefault() { event.prevented = true; },',
            '    };',
            '    system.onKeyboardKeyDown(event);',
            '    return { selector: recordedSelector, prevented: Boolean(event.prevented) };',
            '};',
            '',
            'const expectToggled = (dispatched) => {',
            '    if (dispatched.selector !== expectedSelector) {',
            '        throw new Error("querySelectorAll selector mismatch: " + dispatched.selector);',
            '    }',
            '    for (const paragraph of paragraphTargets) {',
            '        if (paragraph.toggledUp !== 1) {',
            '            throw new Error(paragraph.name + " did not receive the debug class");',
            '        }',
            '    }',
            '};',
            '',
            'let dispatchResult = dispatch({ key: "Dead", code: "Backquote" });',
            'expectToggled(dispatchResult);',
            'if (!dispatchResult.prevented) throw new Error("Dead backtick was not consumed");',
            '',
            'dispatchResult = dispatch({ key: "`", code: "Backquote" });',
            'expectToggled(dispatchResult);',
            'if (!dispatchResult.prevented) throw new Error("grave backtick was not consumed");',
            '',
            'dispatchResult = dispatch({ key: "Dead", code: "Backquote", target: { closest: () => null } });',
            'expectToggled(dispatchResult);',
            '',
            'const textControlTarget = { closest: (selector) => ({ matches: () => true }) };',
            'dispatchResult = dispatch({ key: "Dead", code: "Backquote", target: textControlTarget });',
            'if (playerCounter.toggledUp !== 0 || enemyCounter.toggledUp !== 0 || laneIndicator.toggledUp !== 0) {',
            '    throw new Error("text-control target must not trigger the debug toggle");',
            '}',
            'if (!dispatchResult.prevented) throw new Error("backtick in text control was not consumed");',
            '',
            'global.document.activeElement = textControlTarget;',
            'dispatchResult = dispatch({ key: "`", code: "Backquote" });',
            'if (playerCounter.toggledUp !== 0) {',
            '    throw new Error("focused text control must block the debug toggle");',
            '}',
            'global.document.activeElement = null;',
            '',
            'dispatchResult = dispatch({ key: "~", code: "Backquote" });',
            'if (playerCounter.toggledUp !== 0 || enemyCounter.toggledUp !== 0 || laneIndicator.toggledUp !== 0) {',
            '    throw new Error("shifted tilde must not trigger the debug toggle");',
            '}',
            'if (dispatchResult.prevented) throw new Error("tilde keydown should reach other handlers");',
            '',
            'console.log("backtick debug paragraphs ok");',
        ]
        harness = '\n'.join(harness_parts)

        try:
            node_binary = subprocess.run(
                ['node', '--version'],
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            self.skipTest('node binary unavailable; skipping backtick dispatch test')
        if node_binary.returncode != 0:
            self.skipTest('node binary unavailable; skipping backtick dispatch test')

        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as handle:
            handle.write(harness)
            temp_path = handle.name
        try:
            completed = subprocess.run(
                ['node', temp_path],
                capture_output=True,
                text=True,
                check=False,
            )
        finally:
            os.unlink(temp_path)
        if completed.returncode != 0:
            self.fail(
                'backtick dispatch harness failed:\n'
                f'stdout={completed.stdout}\nstderr={completed.stderr}'
            )
        self.assertIn('backtick debug paragraphs ok', completed.stdout)


class PlayerPageToBoardEndToEndTests(TestCase):
    """Browser regression walk: open a player page, start and resume a challenge,
    and keep the board loaded with its required assets and staged action flow."""

    def setUp(self):
        self.human = Player.objects.create(name="Human")
        self.bot = Player.objects.create(name="Bot")

        human_owner = CardOwnerHistory.objects.create(cardOwner=self.human)
        self.human_cards = [
            Card.objects.create(title=f"Human-{index}", artSource="", cardType=index % 4)
            for index in range(4)
        ]
        for card in self.human_cards:
            card.ownerHistory.add(human_owner)
        self.bot_cards = [
            Card.objects.create(title=f"Bot-{index}", artSource="", cardType=index % 4)
            for index in range(4)
        ]
        bot_owner = CardOwnerHistory.objects.create(cardOwner=self.bot)
        for card in self.bot_cards:
            card.ownerHistory.add(bot_owner)

        self.human_deck = Deck.create(
            self.human.id,
            deckTitle="Human walk deck",
            newDescription="walking a challenge",
            newDeckCards=self.human_cards,
        )
        self.bot_deck = Deck.create(
            self.bot.id,
            deckTitle="Bot walk deck",
            newDescription="defending the walk",
            newDeckCards=self.bot_cards,
        )

    def _open(self, url):
        response = self.client.get(url, follow=True)
        self.assertEqual(response.status_code, 200, f"Navigation failed for {url}")
        html = response.content.decode()
        scripts = re.findall(r'<script[^>]*src="[^"]*?/static/([a-zA-Z0-9._-]+)"', html)
        links = re.findall(r'<link[^>]*href="[^"]*?/static/([a-zA-Z0-9._-]+)"', html)
        referenced = sorted(set(scripts + links))
        missing = [ref for ref in referenced if finders.find(ref) is None]
        self.assertEqual(
            missing, [],
            f"Page at {url} references missing required assets: {missing}",
        )
        return response

    def _input_values(self, html, field_name):
        values = []
        for tag in re.findall(r'<input[^>]*>', html):
            if re.search(rf'name="{field_name}"', tag):
                value = re.search(r'value="([^"]*)"', tag)
                if value:
                    values.append(value.group(1))
        return values

    def _player_counter(self, board_html):
        deck_hand = re.split(r'<div class="deckHand[^"]*">', board_html, 1)[1]
        match = re.search(r'Deck: (\d+) \| Hand: (\d+)', deck_hand)
        self.assertIsNotNone(match, "Board is missing its deck/hand counter")
        return int(match.group(1)), int(match.group(2))

    def test_player_page_starts_challenge_board_loads_assets_and_keeps_flow(self):
        player_url = reverse("MMM:viewPlayer", args=[self.human.id])
        response = self._open(player_url)
        content = response.content.decode()
        self.assertIn("Challenges", content)
        create_link = reverse("MMM:createGame", args=[self.human.id]).rstrip("/")
        self.assertContains(response, create_link)

        response = self._open(reverse("MMM:createGame", args=[self.human.id]))
        content = response.content.decode()
        self.assertContains(response, "Initialize new game")
        game_id = int(self._input_values(content, "newGameIdValue").pop())
        self.assertEqual(self._input_values(content, "challenger"), [str(self.human.id)])
        opponent_id = int(self._input_values(content, "challengePlayer").pop())
        deck_id = int(self._input_values(content, "startingDeck").pop())
        starting_card_id = int(self._input_values(content, "startingCard").pop())
        self.assertEqual(self.human_deck.id, deck_id)

        response = self.client.post(
            reverse("MMM:initializeGame"),
            {
                "newGameIdValue": game_id,
                "challenger": self.human.id,
                "challengePlayer": opponent_id,
                "startingDeck": deck_id,
                "startingCard": starting_card_id,
            },
        )
        game_detail_url = reverse("MMM:viewGameAsPlayer", args=[game_id, self.human.id])
        self.assertRedirects(response, game_detail_url)

        response = self._open(game_detail_url)
        content = response.content.decode()
        self.assertIn(self.bot.name, content)
        self.assertIn("challenger:", content)
        self.assertContains(response, "Shuffle the deck and load board")
        confirm_url = reverse("MMM:confirmChallenge", args=[game_id, self.human.id])
        self.assertContains(response, confirm_url)

        board_url = reverse("MMM:viewBoard", args=[game_id, self.human.id])
        response = self.client.post(confirm_url)
        self.assertRedirects(response, board_url)

        response = self._open(board_url)
        board_before_draw = response.content.decode()
        self.assertContains(response, '<link rel="stylesheet" href="/static/style.css">')
        self.assertContains(response, '<link rel="stylesheet" href="/static/cards.css">')
        self.assertContains(response, '<script type="module" src="/static/cardDragDrop.js"></script>')
        self.assertContains(
            response, '<script type="module" src="/static/loadingAnimations.js"></script>'
        )
        self.assertContains(response, '<script type="module" src="/static/laneStacking.js"></script>')
        self.assertContains(response, '<script type="module" src="/static/hoverCooldown.js"></script>')
        self.assertContains(
            response, '<link rel="stylesheet" type="text/css" href="/static/cardDragDrop.css">'
        )
        self.assertContains(response, 'id="turnLimits"')
        self.assertContains(response, '<div class="deckHand')
        self.assertContains(response, 'class="end-turn"')
        self.assertContains(response, reverse("MMM:boardAction", args=[game_id, self.human.id]))
        deck_count_before, hand_count_before = self._player_counter(board_before_draw)
        self.assertGreater(deck_count_before, 0, "Loaded board left the player without a deck")

        draw_url = reverse("MMM:boardAction", args=[game_id, self.human.id])
        response = self.client.post(draw_url, {"action": "draw"})
        content = response.content.decode()
        self.assertNotContains(response, "Action error")
        self.assertIn('class="cardContainer loading"', content)

        board_after_draw = self._open(board_url).content.decode()
        deck_count_after, hand_count_after = self._player_counter(board_after_draw)
        self.assertEqual(deck_count_after, deck_count_before - 1)
        self.assertEqual(hand_count_after, hand_count_before + 1)
        self.assertIn('draggable="true" tabindex="0"', board_after_draw)
        self.assertIn("data-card-id", board_after_draw)

        self.assertContains(self._open(player_url), board_url)
        resumed = self._open(board_url)
        self.assertContains(resumed, 'id="turnLimits"')

        self.client.post(draw_url, {"action": "end_turn"})
        response = self._open(board_url)
        self.assertContains(response, 'data-phase="enemy"')
        response = self._open(board_url)
        self.assertContains(response, 'data-phase="player"')

        defeated_participant = Game.objects.get(pk=game_id).history.participants.get(
            player_id=self.human.id
        )
        defeated_participant.defeated = True
        defeated_participant.save()

        response = self.client.post(draw_url, {"action": "end_turn"})
        response = self._open(board_url)
        result_url = reverse("MMM:viewResult", args=[game_id, self.human.id])
        self.assertContains(response, f'data-next-url="{result_url}"')

        response = self._open(result_url)
        content = response.content.decode()
        self.assertIn("result", content)
        self.assertIn(self.human.name, content)
        self.assertIn("Play again", content)


class _LaneIndicatorFinder(HTMLParser):
    """Walk rendered board and collect <p> indicators that are direct children of lane <li>s."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.target_lanes = ('Intelligence', 'Speed', 'Visciousness', 'Resolve')
        self.found = {}
        self.current_lane = None
        self.li_depth_in_lane = 0
        self.in_p_at_lane_depth = False
        self.p_text = ''

    def handle_starttag(self, tag, attrs):
        if tag == 'li':
            attrs_dict = dict(attrs)
            cls = attrs_dict.get('class', '')
            if self.current_lane is None:
                parts = cls.split(' ', 1)
                if len(parts) == 2 and parts[0] == 'lane' and parts[1] in self.target_lanes:
                    self.current_lane = parts[1]
                    self.li_depth_in_lane = 1
                    return
            else:
                self.li_depth_in_lane += 1
        elif tag == 'p' and self.current_lane is not None and self.li_depth_in_lane == 1:
            self.in_p_at_lane_depth = True
            self.p_text = ''

    def handle_endtag(self, tag):
        if tag == 'li' and self.current_lane is not None:
            self.li_depth_in_lane -= 1
            if self.li_depth_in_lane == 0:
                self.current_lane = None
        elif tag == 'p' and self.in_p_at_lane_depth:
            if self.current_lane and self.li_depth_in_lane == 1:
                self.found[self.current_lane] = self.p_text
            self.in_p_at_lane_depth = False
            self.p_text = ''

    def handle_data(self, data):
        if self.in_p_at_lane_depth:
            self.p_text += data


class GameActionApiTests(BattleBoardFixture):
    """JSON API for the board actions, its OpenAPI docs and browser parity."""

    def setUp(self):
        super().setUp()
        self.schema_url = reverse("MMM:apiSchema")
        self.docs_url = reverse("MMM:apiSwaggerUI")
        self.reset_url = reverse("MMM:apiResetGames")
        self.board_url = reverse("MMM:apiBoardState", args=[self.game.id, self.human.id])
        self.play_url = reverse("MMM:apiPlayCardsAction", args=[self.game.id, self.human.id])
        self.draw_url = reverse("MMM:apiDrawCardAction", args=[self.game.id, self.human.id])
        self.end_turn_url = reverse("MMM:apiEndTurnAction", args=[self.game.id, self.human.id])

    def _confirm_via_browser(self):
        self.client.post(reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id]))

    def _hand_card_ids(self, participant=None):
        participant = participant or self.human_participant
        return list(
            GameCard.objects.filter(
                game_id=self.game.id, user_id=participant.id, state__lane=0
            ).order_by("state__laneOrdinal").values_list("id", flat=True)
        )

    def _participant_zone_counts(self, participant):
        game_cards = GameCard.objects.filter(game_id=self.game.id, user_id=participant.id)
        return {
            "hand": game_cards.filter(state__lane=0).count(),
            "lanes": game_cards.filter(state__lane__gt=0).count(),
            "deck": game_cards.filter(state__inDeck=True).count(),
        }

    def _post_json(self, url, body=None, raw=None):
        payload = raw if raw is not None else json.dumps(body) if body is not None else "{}"
        return self.client.post(url, payload, content_type="application/json")

    def _state_json(self, phase=None):
        url = self.board_url if not phase else f"{self.board_url}?phase={phase}"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, response.content.decode())
        return json.loads(response.content.decode())

    def test_openapi_schema_documents_actions_and_errors(self):
        response = self.client.get(self.schema_url)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.has_header("Location"))
        schema = json.loads(response.content.decode())

        self.assertEqual(schema["openapi"], "3.0.3")
        self.assertIn("game-action API", schema["info"]["title"])
        self.assertNotIn("security", schema)
        self.assertIn("", schema["components"]["schemas"]["BoardState"]["properties"]["turnPhase"]["enum"])

        for path in (
            self.schema_url,
            self.docs_url,
            self.reset_url,
            api_docs.BOARD_PATH,
            api_docs.PLAY_PATH,
            api_docs.DRAW_PATH,
            api_docs.END_TURN_PATH,
        ):
            self.assertIn(path, schema["paths"], path)

        self.assertEqual(api_docs.BOARD_PATH.format(gameId=1, playerId=2), reverse("MMM:apiBoardState", args=[1, 2]))
        self.assertEqual(api_docs.PLAY_PATH.format(gameId=1, playerId=2), reverse("MMM:apiPlayCardsAction", args=[1, 2]))
        self.assertEqual(api_docs.DRAW_PATH.format(gameId=1, playerId=2), reverse("MMM:apiDrawCardAction", args=[1, 2]))
        self.assertEqual(api_docs.END_TURN_PATH.format(gameId=1, playerId=2), reverse("MMM:apiEndTurnAction", args=[1, 2]))

        play_operation = schema["paths"][api_docs.PLAY_PATH]["post"]
        self.assertTrue(play_operation["requestBody"]["required"])
        self.assertIn("200", play_operation["responses"])
        for status in ("400", "404"):
            self.assertIn(status, play_operation["responses"])
            self.assertIn("#/components/schemas/Error", play_operation["responses"][status]["content"]["application/json"]["schema"]["$ref"])

        end_turn_operation = schema["paths"][api_docs.END_TURN_PATH]["post"]
        self.assertFalse(end_turn_operation["requestBody"]["required"])
        for status in ("200", "400", "404"):
            self.assertIn(status, end_turn_operation["responses"])

        board_operation = schema["paths"][api_docs.BOARD_PATH]["get"]
        draw_operation = schema["paths"][api_docs.DRAW_PATH]["post"]
        for operation in (board_operation, play_operation, draw_operation, end_turn_operation):
            path_parameters = {
                parameter["name"]: parameter
                for parameter in operation["parameters"]
                if parameter["in"] == "path"
            }
            self.assertEqual(set(path_parameters), {"gameId", "playerId"}, operation["summary"])
            for name in ("gameId", "playerId"):
                self.assertTrue(path_parameters[name]["required"], name)
                self.assertEqual(path_parameters[name]["schema"]["type"], "integer", name)

        phase_parameter = next(
            parameter for parameter in board_operation["parameters"] if parameter["name"] == "phase"
        )
        self.assertEqual(phase_parameter["in"], "query")
        self.assertEqual(
            phase_parameter["schema"]["enum"],
            ["player", "playerMoves", "enemy"],
        )
        for status in ("200", "400", "404", "409"):
            self.assertIn(status, board_operation["responses"])

        components = schema["components"]["schemas"]
        for schema_name in (
            "PlayRecord",
            "ExecutedPlay",
            "BoardActionResult",
            "BoardState",
            "ParticipantState",
            "TurnAllowances",
            "ResetResult",
            "Error",
        ):
            self.assertIn(schema_name, components)

        self.assertEqual(components["PlayRecord"]["required"], ["cardId", "laneValue"])
        self.assertEqual(components["PlayRecord"]["properties"]["laneValue"]["enum"], [1, 2, 3, 4])
        self.assertIn("error", components["Error"]["required"])

    def test_swagger_ui_serves_open_docs_and_assets(self):
        from django.contrib.staticfiles import finders

        response = self.client.get(self.docs_url)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn(self.schema_url, content)
        self.assertIn("swagger-ui/swagger-ui-bundle.js", content)
        self.assertIn("swagger-ui/swagger-ui.css", content)
        self.assertIn("window.SwaggerUIBundle", content)
        self.assertIn('dom_id: "#openApiDocs"', content)
        self.assertIn("tryItOutEnabled: true", content)

        for asset in (
            "apiDocs.css",
            "swagger-ui/swagger-ui.css",
            "swagger-ui/swagger-ui-bundle.js",
        ):
            self.assertIsNotNone(finders.find(asset), asset)

    def test_api_board_state_409_before_browser_confirm(self):
        response = self.client.get(self.board_url)
        self.assertEqual(response.status_code, 409)
        self.assertIn(
            "not initialized", json.loads(response.content.decode())["error"]
        )

    def test_api_board_state_404s_are_json(self):
        response = self.client.get(reverse("MMM:apiBoardState", args=[999999, 1]))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            json.loads(response.content.decode())["error"],
            "no such game or participant",
        )

        response = self.client.get(reverse("MMM:apiBoardState", args=[self.game.id, 999999]))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            json.loads(response.content.decode())["error"],
            "no such game or participant",
        )

    def test_api_board_state_rejects_unknown_phase(self):
        self._confirm_via_browser()
        response = self.client.get(f"{self.board_url}?phase=boss")
        self.assertEqual(response.status_code, 400)
        self.assertIn("phase", json.loads(response.content.decode())["error"])

    def test_api_board_state_maps_verified_browser_board_to_json(self):
        self._confirm_via_browser()

        browser_response = self.client.get(reverse("MMM:viewBoard", args=[self.game.id, self.human.id]))
        self.assertEqual(browser_response.status_code, 200)
        self.assertNotIn("Action error", browser_response.content.decode())

        state = self._state_json()
        self.assertEqual(state["gameId"], self.game.id)
        self.assertEqual(state["playerId"], self.human.id)
        self.assertEqual(state["roundNumber"], 1)
        self.assertNotIn("error", state)
        self.assertFalse(state["finished"])
        self.assertEqual(state["turnPhase"], "")
        self.assertEqual(state["nextTurnPhase"], "")
        self.assertFalse(state["botTurnRan"])
        self.assertEqual(state["botPlays"], [])

        viewer = state["viewer"]
        self.assertEqual(viewer["participantId"], self.human_participant.id)
        self.assertEqual(viewer["playerName"], self.human.name)
        self.assertFalse(viewer["computerControlled"])
        self.assertEqual(viewer["deckCount"], self.human_deck.cards.count() - 1)
        self.assertEqual(viewer["handCount"], 0)
        self.assertEqual(viewer["allowances"]["draws_left"], 2)
        self.assertEqual(viewer["allowances"]["plays_left"], 3)
        self.assertEqual(viewer["allowances"]["flips_left"], 1)

        lanes = {lane["name"]: lane for lane in viewer["lanes"]}
        self.assertEqual(list(lanes), ["Intelligence", "Speed", "Visciousness", "Resolve"])
        starting_card = lanes["Intelligence"]["trustedCards"][0]
        self.assertTrue(starting_card["trusted"])
        self.assertFalse(starting_card["faceDown"])
        self.assertEqual(starting_card["lane"], 1)
        self.assertEqual(starting_card["laneOrdinal"], 1)

        participants = {entry["playerId"]: entry for entry in state["participants"]}
        self.assertEqual(sorted(participants), [self.human.id, self.bot.id])
        bot_state = participants[self.bot.id]
        self.assertTrue(bot_state["computerControlled"])
        self.assertEqual(bot_state["deckCount"], self.bot_deck.cards.count() - 1)
        self.assertEqual(bot_state["handCards"], [])

    def test_api_draw_matches_browser_limit_and_counts(self):
        self._confirm_via_browser()

        for drawn_amount in (1, 2):
            response = self._post_json(self.draw_url)
            self.assertEqual(response.status_code, 200, response.content.decode())
            result = json.loads(response.content.decode())
            self.assertIsNone(result["error"])
            self.assertEqual(result["action"], "draw")
            self.assertEqual(len(result["plays"]), 1)
            self.assertEqual(result["plays"][0]["laneValue"], 0)
            self.assertFalse(result["enemyPhasePending"])
            self.assertEqual(
                result["turnAllowances"]["draws_left"],
                2 - drawn_amount,
            )
            self.assertEqual(len(self._hand_card_ids()), drawn_amount)

        self.human_participant.refresh_from_db()
        self.assertEqual(self.human_participant.drawnCardsAmount, 2)

        zones_before = self._participant_zone_counts(self.human_participant)
        response = self._post_json(self.draw_url)
        self.assertEqual(response.status_code, 400)
        self.assertIn(
            "cannot draw more cards this turn", json.loads(response.content.decode())["error"]
        )
        self.assertEqual(
            self._participant_zone_counts(self.human_participant), zones_before
        )

    def test_api_draw_empty_deck_reports_without_mutation(self):
        self._confirm_via_browser()
        GameCard.objects.filter(
            game_id=self.game.id, user_id=self.human_participant.id, state__inDeck=True
        ).delete()

        response = self._post_json(self.draw_url)
        self.assertEqual(response.status_code, 400)
        self.assertIn(
            "No cards left in", json.loads(response.content.decode())["error"]
        )
        self.assertEqual(self._participant_zone_counts(self.human_participant), {
            "hand": 0, "lanes": 1, "deck": 0,
        })

    def test_api_play_consumes_play_and_flip(self):
        self._confirm_via_browser()
        self._post_json(self.draw_url)
        hand_card_id = self._hand_card_ids()[0]

        response = self._post_json(self.play_url, {
            "plays": [{
                "cardId": hand_card_id,
                "laneValue": 3,
                "flipFaceUp": False,
                "sourceLane": 0,
                "sourceOrdinal": 1,
            }]
        })
        self.assertEqual(response.status_code, 200, response.content.decode())
        result = json.loads(response.content.decode())
        self.assertEqual(result["action"], "play")
        self.assertEqual(result["plays"], [{
            "cardId": hand_card_id,
            "participantId": self.human_participant.id,
            "laneValue": 3,
            "sourceLane": 0,
            "sourceOrdinal": 1,
            "flipFaceUp": False,
        }])
        self.assertEqual(result["turnAllowances"]["played"], 1)
        self.assertEqual(result["turnAllowances"]["flipped"], 0)

        lane_card = GameCard.objects.get(pk=hand_card_id)
        self.assertEqual(lane_card.state.lane, 3)
        self.assertTrue(lane_card.state.faceDown)
        self.assertFalse(lane_card.state.trusted)

        response = self._post_json(self.play_url, {
            "plays": [{
                "cardId": hand_card_id,
                "laneValue": 3,
                "flipFaceUp": True,
                "sourceLane": 3,
                "sourceOrdinal": 1,
            }]
        })
        self.assertEqual(response.status_code, 200, response.content.decode())
        result = json.loads(response.content.decode())
        self.assertEqual(result["plays"], [{
            "cardId": hand_card_id,
            "participantId": self.human_participant.id,
            "laneValue": 3,
            "sourceLane": 3,
            "sourceOrdinal": 1,
            "flipFaceUp": True,
        }])
        self.assertEqual(result["turnAllowances"]["flipped"], 1)

        lane_card.refresh_from_db()
        self.assertFalse(lane_card.state.faceDown)
        self.assertEqual(
            self._participant_zone_counts(self.human_participant)["lanes"], 2
        )

    def test_api_play_validation_rejects_without_mutation(self):
        self._confirm_via_browser()
        self._post_json(self.draw_url)
        hand_card_id = self._hand_card_ids()[0]
        foreign_card = GameCard.objects.filter(
            game_id=self.game.id, user_id=self.bot_participant.id
        ).first()
        zones_before = self._participant_zone_counts(self.human_participant)

        rejections = [
            ("plays missing laneValue", {"plays": [{"cardId": hand_card_id}]}, "laneValue"),
            ("unsupported fields", {"plays": [{"cardId": hand_card_id, "laneValue": 2, "magic": 1}]}, "unsupported"),
            ("foreign card", {"plays": [{"cardId": foreign_card.id, "laneValue": 2}]}, "not a game card"),
            ("lane out of range", {"plays": [{"cardId": hand_card_id, "laneValue": 5}]}, "laneValue"),
            ("duplicate cards", {"plays": [
                {"cardId": hand_card_id, "laneValue": 2},
                {"cardId": hand_card_id, "laneValue": 3},
            ]}, "more than once"),
            ("flip not boolean", {"plays": [{"cardId": hand_card_id, "laneValue": 2, "flipFaceUp": "yes"}]}, "flipFaceUp"),
            ("plays not a list", {"plays": "two"}, "array of play records"),
            ("plays missing entirely", {}, "at least one"),
        ]
        for label, body, expected_text in rejections:
            response = self._post_json(self.play_url, body)
            self.assertEqual(response.status_code, 400, label)
            self.assertIn(expected_text, json.loads(response.content.decode())["error"], label)

        response = self._post_json(self.play_url, raw="{not json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("not valid JSON", json.loads(response.content.decode())["error"])

        response = self._post_json(self.play_url, raw="[1,2]")
        self.assertEqual(response.status_code, 400)
        self.assertIn("JSON object", json.loads(response.content.decode())["error"])

        self.assertEqual(
            self._participant_zone_counts(self.human_participant), zones_before
        )

    def test_api_play_over_limit_rolls_back_partial_execution(self):
        self._confirm_via_browser()
        for _ in range(2):
            response = self._post_json(self.draw_url)
            self.assertEqual(response.status_code, 200)
        hand_card_ids = self._hand_card_ids()
        self.assertEqual(len(hand_card_ids), 2)
        zones_before = self._participant_zone_counts(self.human_participant)

        response = self._post_json(self.play_url, {"plays": [
            {"cardId": hand_card_ids[0], "laneValue": 2},
            {"cardId": hand_card_ids[1], "laneValue": 3},
        ]})
        self.assertEqual(response.status_code, 400)
        self.assertIn(
            "cannot play more cards", json.loads(response.content.decode())["error"]
        )
        self.assertEqual(
            self._participant_zone_counts(self.human_participant), zones_before
        )
        self.human_participant.refresh_from_db()
        self.assertEqual(self.human_participant.playedCardsAmount, 0)

    def test_api_end_turn_defers_bot_turn_to_board_state_phase(self):
        self._confirm_via_browser()
        bot_before = self._participant_zone_counts(self.bot_participant)

        response = self._post_json(self.end_turn_url)
        self.assertEqual(response.status_code, 200, response.content.decode())
        result = json.loads(response.content.decode())
        self.assertTrue(result["enemyPhasePending"])
        self.assertEqual(result["plays"], [])
        self.assertEqual(result["turnAllowances"]["drawn"], 0)
        self.assertEqual(result["turnAllowances"]["played"], 0)

        self.game.refresh_from_db()
        self.assertEqual(self.game.roundNumber, 1)
        self.assertEqual(
            self._participant_zone_counts(self.bot_participant), bot_before
        )

        state = self._state_json("enemy")
        bot_after = self._participant_zone_counts(self.bot_participant)
        self.assertTrue(state["botTurnRan"])
        self.assertEqual(len(state["botPlays"]), 2)
        self.assertEqual(state["nextTurnPhase"], "player")
        self.assertGreater(bot_after["lanes"], bot_before["lanes"])
        self.assertEqual(state["roundNumber"], 2)

        idle_state = self._state_json()
        self.assertFalse(idle_state["botTurnRan"])
        self.assertEqual(
            self._participant_zone_counts(self.bot_participant), bot_after
        )
        self.assertEqual(idle_state["roundNumber"], 2)

    def test_api_reset_and_browser_route_declare_removed_games(self):
        self._confirm_via_browser()

        response = self._post_json(self.reset_url)
        self.assertEqual(response.status_code, 200, response.content.decode())
        result = json.loads(response.content.decode())
        self.assertEqual(result["status"], "reset")
        self.assertEqual(result["removedGames"], 1)

        self.assertEqual(Game.objects.count(), 0)
        self.assertEqual(BattleHistory.objects.count(), 0)
        self.assertEqual(BattleParticipant.objects.count(), 0)
        self.assertEqual(GameCard.objects.count(), 0)
        self.assertEqual(CardState.objects.count(), 0)
        self.assertEqual(Deck.objects.count(), 0)
        self.assertEqual(Player.objects.count(), 2)

        response = self.client.get(reverse("MMM:resetGames"))
        self.assertRedirects(response, reverse("MMM:home"), target_status_code=302)
        self.assertEqual(self.client.get(reverse("MMM:titlePage")).status_code, 200)

    def test_api_methods_follow_documented_status_codes(self):
        self._confirm_via_browser()
        self.assertEqual(self.client.get(self.draw_url).status_code, 405)
        self.assertEqual(self.client.get(self.end_turn_url).status_code, 405)
        self.assertEqual(self.client.get(self.reset_url).status_code, 405)
        self.assertEqual(self.client.post(self.board_url, {}).status_code, 405)

    def test_api_full_round_through_the_demo_flow(self):
        response = self.client.get(reverse("MMM:createGame", args=[self.human.id]))
        create_html = response.content.decode()
        demo_game_id = int(
            re.search(r'name="newGameIdValue"[^>]*value="(\d+)"', create_html).group(1)
        )

        response = self.client.post(
            reverse("MMM:initializeGame"),
            {
                "newGameIdValue": demo_game_id,
                "challenger": self.human.id,
                "challengePlayer": self.bot.id,
                "startingDeck": self.human_deck.id,
                "startingCard": self.human_cards[0].id,
            },
        )
        self.assertEqual(response.status_code, 302)

        demo_board_url = reverse("MMM:apiBoardState", args=[demo_game_id, self.human.id])

        response = self.client.post(
            reverse("MMM:confirmChallenge", args=[demo_game_id, self.human.id])
        )
        self.assertEqual(response.status_code, 302)

        for drawn_amount in (1, 2):
            response = self._post_json(f"{demo_board_url}draw/")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                GameCard.objects.filter(
                    game_id=demo_game_id,
                    user__player_id=self.human.id,
                    state__lane=0,
                ).count(),
                drawn_amount,
            )

        response = self._post_json(f"{demo_board_url}end-turn/")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(json.loads(response.content.decode())["enemyPhasePending"])

        state = self._state_json_at(demo_board_url, "enemy")
        self.assertTrue(state["botTurnRan"])
        self.assertEqual(state["roundNumber"], 2)
        self.assertEqual(state["gameId"], demo_game_id)
        bot_view = next(
            entry for entry in state["participants"]
            if entry["playerId"] == self.bot.id
        )
        self.assertEqual(bot_view["handCount"], 0)
        self.assertGreaterEqual(bot_view["deckCount"], 1)
        self.assertGreater(
            sum(lane["revealedCount"] for lane in bot_view["lanes"]), 0
        )

        idle_state = self._state_json_at(demo_board_url)
        self.assertFalse(idle_state["botTurnRan"])
        self.assertEqual(idle_state["roundNumber"], 2)

    def _state_json_at(self, board_url, phase=None):
        url = board_url if not phase else f"{board_url}?phase={phase}"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, response.content.decode())
        return json.loads(response.content.decode())


class TitleGreetingTests(TestCase):
    """First-visit rule and applicability of the title greetings."""

    def _recording_chooser(self):
        offered_candidate_lists = []

        def chooser(candidates):
            offered_candidate_lists.append(list(candidates))
            return candidates[0]

        return offered_candidate_lists, chooser

    def test_first_visit_returns_the_new_visitor_greeting_without_any_pool(self):
        offered_candidate_lists, chooser = self._recording_chooser()

        greeting = title_greeting(False, "Hunters", chooser)

        self.assertEqual(greeting, NEW_VISITOR_GREETING)
        self.assertEqual(offered_candidate_lists, [])

    def test_later_visits_without_name_mention_offer_only_generic_greetings(self):
        offered_candidate_lists, chooser = self._recording_chooser()

        greeting = title_greeting(True, None, chooser)

        self.assertEqual(greeting, GENERIC_GREETINGS[0])
        self.assertEqual(offered_candidate_lists, [GENERIC_GREETINGS])

    def test_later_visits_with_a_logged_in_name_add_name_specific_greetings(self):
        offered_candidate_lists, chooser = self._recording_chooser()

        greeting = title_greeting(True, "Lucas", chooser)

        applicable = applicable_title_greetings("Lucas")
        self.assertEqual(greeting, applicable[0])
        self.assertEqual(offered_candidate_lists, [applicable])
        self.assertEqual(len(applicable), len(GENERIC_GREETINGS) + len(LOGGED_IN_NAME_GREETINGS))
        for greeting_message in applicable[len(GENERIC_GREETINGS):]:
            self.assertIn("Lucas", greeting_message)

    def test_title_page_greets_only_once_and_later_from_the_applicable_pool(self):
        first_response = self.client.get(reverse("MMM:titlePage"))
        self.assertContains(first_response, NEW_VISITOR_GREETING)

        second_response = self.client.get(reverse("MMM:titlePage"))
        greeting_text = re.search(
            r'<p class="demoGreeting">\s*(.*?)\s*</p>',
            second_response.content.decode(),
            re.S,
        ).group(1).strip()
        self.assertNotEqual(greeting_text, NEW_VISITOR_GREETING)
        self.assertIn(greeting_text, applicable_title_greetings(None))


class BoardCardPresentationTests(BattleBoardFixture):
    """Board presentation: trusted cards render on both boards in their own
    rows, hover zoom ships enabled by default with a session toggle, keeps
    hovered cards in place by reusing the hover lift's shared transition
    timing, and holds its stage steady through the hover cooldown, the D
    and E shortcut holds share one session-set duration, and staged plays and
    flips move real board cards."""

    def _confirm_and_get_board(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)
        return self.client.get(board_url).content.decode()

    def _enemy_and_own_sections(self, content):
        enemy_section = re.search(
            r'<ul class="enemyBoards.*?>(.*?)</ul>\s*<ul class="basic-mat table">',
            content, re.DOTALL,
        ).group(1)
        own_section = re.search(
            r'<li class="playerBoard.*?(?=<div class="[^"]*deckHand)',
            content, re.DOTALL,
        ).group(0)
        return enemy_section, own_section

    def test_trusted_cards_render_for_both_participants(self):
        content = self._confirm_and_get_board()
        enemy_section, own_section = self._enemy_and_own_sections(content)

        for section, participant in (
            (enemy_section, self.bot_participant),
            (own_section, self.human_participant),
        ):
            trusted_titles = [
                game_card.card.title
                for game_card in GameCard.objects.filter(
                    game_id=self.game.id,
                    user_id=participant.id,
                    state__trusted=True,
                )
            ]
            self.assertTrue(trusted_titles)

            trusted_rows = "".join(
                re.findall(r'<ul class="cardRow" title="trustedCards">(.*?)</ul>', section, re.DOTALL)
            )
            lane_rows = "".join(
                re.findall(r'<ul class="cardRow" title="cards">(.*?)</ul>', section, re.DOTALL)
            )
            for card_title in trusted_titles:
                self.assertIn(f'title="{card_title} of ', trusted_rows)
                self.assertNotIn(f'title="{card_title} of ', lane_rows)

    def test_trusted_cards_render_sideways_while_regular_cards_stay_upright(self):
        """Trusted cards lie sideways on both boards while ordinary face-up
        lane cards stay upright, so the two presentations stay tellable apart
        at a glance."""
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)

        for participant, card in (
            (self.human_participant, self.human_cards[1]),
            (self.bot_participant, self.bot_cards[1]),
        ):
            game_card = GameCard.objects.get(
                game_id=self.game.id,
                user_id=participant.id,
                card_id=card.id,
            )
            game_card.state.inDeck = False
            game_card.state.lane = card.cardType + 1
            game_card.state.laneOrdinal = 1
            game_card.state.faceDown = False
            game_card.state.trusted = False
            game_card.state.save()

        content = self.client.get(board_url).content.decode()
        enemy_section, own_section = self._enemy_and_own_sections(content)

        for section in (enemy_section, own_section):
            trusted_rows = "".join(
                re.findall(r'<ul class="cardRow" title="trustedCards">(.*?)</ul>', section, re.DOTALL)
            )
            trusted_tags = re.findall(r'<li class="cardContainer[^>]*>', trusted_rows)
            self.assertTrue(trusted_tags)
            for tag in trusted_tags:
                self.assertIn("trustedCard", re.search(r'class="([^"]*)"', tag).group(1).split())

            lane_rows = "".join(
                re.findall(r'<ul class="cardRow" title="cards">(.*?)</ul>', section, re.DOTALL)
            )
            lane_tags = re.findall(r'<li class="cardContainer[^>]*>', lane_rows)
            self.assertTrue(lane_tags)
            for tag in lane_tags:
                self.assertNotIn("trustedCard", re.search(r'class="([^"]*)"', tag).group(1).split())
                self.assertNotIn("90deg", tag)

    def test_board_zoom_is_on_by_default_and_togglable_per_session(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)

        fresh_content = self._confirm_and_get_board()
        self.assertIn('<div class="playerScreen playingCards rotateHand zoomCards"', fresh_content)

        toggle_url = reverse("MMM:toggleCardZoom")
        self.client.post(toggle_url, {"enable": "false"})
        disabled_content = self._confirm_and_get_board()
        self.assertIn('<div class="playerScreen playingCards rotateHand"', disabled_content)
        self.assertNotIn("zoomCards", disabled_content)

        self.client.post(toggle_url, {"enable": "true"})
        enabled_content = self._confirm_and_get_board()
        self.assertIn("zoomCards", enabled_content)

    def test_card_zoom_toggle_lives_on_the_settings_page_session_roundtrip(self):
        settings_url = reverse("MMM:demoSettings")
        response = self.client.get(settings_url)
        content = response.content.decode()
        self.assertRegex(content, r'data-card-zoom="enabled"')
        self.assertRegex(content, r'<form method="post"[^>]*action="%s"' % re.escape(reverse("MMM:toggleCardZoom")))
        self.assertIn('<input type="hidden" name="enable" value="false">', content)
        self.assertIn("Disable hover card zoom", content)

        self.client.post(reverse("MMM:toggleCardZoom"), {"enable": "false"})
        response = self.client.get(settings_url)
        content = response.content.decode()
        self.assertRegex(content, r'data-card-zoom="disabled"')
        self.assertIn('<input type="hidden" name="enable" value="true">', content)
        self.assertIn("Enable hover card zoom", content)

        response = self.client.get(reverse("MMM:toggleCardZoom"))
        self.assertEqual(response.status_code, 302)

    def test_specials_autochoose_toggle_lives_on_the_settings_page_session_roundtrip(self):
        """Specials autochoose ships enabled by default and toggles per
        session like the other demo preferences."""
        settings_url = reverse("MMM:demoSettings")
        response = self.client.get(settings_url)
        content = response.content.decode()
        self.assertRegex(content, r'data-specials-autochoose="enabled"')
        self.assertRegex(
            content,
            r'<form method="post"[^>]*action="%s"'
            % re.escape(reverse("MMM:toggleSpecialsAutochoose")),
        )
        self.assertIn('<input type="hidden" name="enable" value="false">', content)
        self.assertIn("Disable specials autochoose", content)

        self.client.post(
            reverse("MMM:toggleSpecialsAutochoose"), {"enable": "false"}
        )
        response = self.client.get(settings_url)
        content = response.content.decode()
        self.assertRegex(content, r'data-specials-autochoose="disabled"')
        self.assertIn('<input type="hidden" name="enable" value="true">', content)
        self.assertIn("Enable specials autochoose", content)

        self.client.post(
            reverse("MMM:toggleSpecialsAutochoose"), {"enable": "true"}
        )
        response = self.client.get(settings_url)
        self.assertRegex(
            response.content.decode(), r'data-specials-autochoose="enabled"'
        )

        response = self.client.get(reverse("MMM:toggleSpecialsAutochoose"))
        self.assertEqual(response.status_code, 302)

    def test_shortcut_hold_slider_lives_on_the_settings_page_session_roundtrip(self):
        settings_url = reverse("MMM:demoSettings")
        response = self.client.get(settings_url)
        content = response.content.decode()
        self.assertIn('<input type="range" id="shortcutHoldRange" name="hold_ms"', content)
        self.assertIn('min="0"', content)
        self.assertIn('max="2000"', content)
        self.assertIn('step="100"', content)
        self.assertIn('value="1000"', content)
        self.assertIn('<output id="shortcutHoldOutput" for="shortcutHoldRange">1000 ms</output>', content)
        self.assertRegex(content, r'<form method="post"[^>]*action="%s"' % re.escape(reverse("MMM:setShortcutHold")))
        self.assertIn("Apply hold duration", content)
        self.assertIn('<script type="module" src="/static/demoSettings.js">', content)

        self.client.post(reverse("MMM:setShortcutHold"), {"hold_ms": "1500"})
        response = self.client.get(settings_url)
        content = response.content.decode()
        self.assertIn('value="1500"', content)
        self.assertRegex(content, r'data-shortcut-hold-ms="1500"')
        self.assertIn('<output id="shortcutHoldOutput" for="shortcutHoldRange">1500 ms</output>', content)

        response = self.client.get(reverse("MMM:setShortcutHold"))
        self.assertEqual(response.status_code, 302)

    def test_shortcut_hold_post_clamps_out_of_range_values_into_the_range(self):
        settings_url = reverse("MMM:demoSettings")

        def rendered_hold_ms():
            content = self.client.get(settings_url).content.decode()
            return re.search(r'data-shortcut-hold-ms="(\d+)"', content).group(1)

        self.client.post(reverse("MMM:setShortcutHold"), {"hold_ms": "2500"})
        self.assertEqual(rendered_hold_ms(), "2000")

        self.client.post(reverse("MMM:setShortcutHold"), {"hold_ms": "-100"})
        self.assertEqual(rendered_hold_ms(), "0")

        self.client.post(reverse("MMM:setShortcutHold"), {"hold_ms": "1540"})
        self.assertEqual(rendered_hold_ms(), "1500")

        self.client.post(reverse("MMM:setShortcutHold"), {"hold_ms": "not-a-number"})
        self.assertEqual(rendered_hold_ms(), "1500")

    def test_board_page_carries_the_session_shortcut_hold_duration(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)

        default_content = self.client.get(board_url).content.decode()
        self.assertIn('data-shortcut-hold-ms="1000"', default_content)

        self.client.post(reverse("MMM:setShortcutHold"), {"hold_ms": "300"})
        set_content = self.client.get(board_url).content.decode()
        self.assertIn('data-shortcut-hold-ms="300"', set_content)

        self.client.post(reverse("MMM:setShortcutHold"), {"hold_ms": "0"})
        instant_content = self.client.get(board_url).content.decode()
        self.assertIn('data-shortcut-hold-ms="0"', instant_content)

    def test_staged_play_moves_hand_card(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        action_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)

        hand_card = self._initialize_with_hand_card(self.human_participant, self.human_cards[1])
        self.client.cookies[str(hand_card.id)] = (
            '{"laneValue": 2, "sourceLane": 0, "sourceOrdinal": 99, "flipFaceUp": false}'
        )

        response = self.client.post(action_url, {"action": "play"})

        self.assertNotContains(response, "Action error")
        hand_card.refresh_from_db()
        self.assertEqual(hand_card.state.lane, 2)
        self.assertIn('cardContainer faceDown loading', response.content.decode())

    def test_staged_flip_reveals_face_down_card(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        action_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        self.client.post(confirm_url)

        lane_card = self._initialize_with_hand_card(self.human_participant, self.human_cards[2])
        self.human_participant.playCard(lane_card.id, specialClause=True)
        lane_card.refresh_from_db()
        self.assertTrue(lane_card.state.faceDown)

        self.client.cookies[str(lane_card.id)] = (
            '{"laneValue": 1, "sourceLane": 1, "sourceOrdinal": 1, "flipFaceUp": true}'
        )

        response = self.client.post(action_url, {"action": "play"})

        self.assertNotContains(response, "Action error")
        lane_card.refresh_from_db()
        self.assertFalse(lane_card.state.faceDown)


class DemoNavigationTests(TestCase):
    """Root/title/admin routing plus the anonymous and team demo flows."""

    def setUp(self):
        self.lucas = Player.objects.create(name="Lucas")
        self.lucas_owner = CardOwnerHistory.objects.create(cardOwner=self.lucas)
        self.lucas_card_ids = []
        for index in range(14):
            card = Card.objects.create(
                title=f"Collection-{index}", artSource="", cardType=index % 4
            )
            card.ownerHistory.add(self.lucas_owner)
            self.lucas_card_ids.append(card.id)

    def _created_player(self, name):
        return Player.objects.filter(name=name).first()

    def _latest_team_game(self, team_name):
        team = self._created_player(team_name)
        return (
            Game.objects.filter(history__participants__player=team)
            .latest("id")
            if team
            else None
        )

    def _deck_card_ids(self, deck):
        return sorted(card.id for card in deck.cards.all())

    def _sign_in_admin(self):
        self.client.force_login(_verified_account("paintedpillars", ADMIN_ACCOUNT_EMAIL))

    def test_admin_route_requires_the_designated_admin_account(self):
        anonymous_response = self.client.get(reverse("MMM:index"))
        self.assertRedirects(
            anonymous_response, f"{reverse('account_login')}?next={reverse('MMM:index')}"
        )

        self._sign_in_admin()
        response = self.client.get(reverse("MMM:index"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("Players", content)
        self.assertIn("Cards", content)

    def test_admin_page_links_lead_to_the_pages_they_name(self):
        self._sign_in_admin()
        content = self.client.get(reverse("MMM:index")).content.decode()
        player_url = reverse("MMM:viewPlayer", args=[self.lucas.id])
        card_url = reverse("MMM:viewCard", args=[self.lucas_card_ids[0]])
        reset_url = reverse("MMM:resetGames")
        docs_url = reverse("MMM:apiSwaggerUI")
        self.assertIn(f'href="{player_url}"', content)
        self.assertIn(f'href="{card_url}"', content)
        self.assertIn(f'href="{reset_url}"', content)
        self.assertIn(f'href="{docs_url}"', content)
        self.assertEqual(self.client.get(player_url).status_code, 200)
        self.assertEqual(self.client.get(card_url).status_code, 200)
        self.assertRedirects(self.client.get(reset_url, follow=True), reverse("MMM:titlePage"))
        docs_response = self.client.get(docs_url)
        self.assertEqual(docs_response.status_code, 200)
        self.assertIn("Game action API", docs_response.content.decode())

    def test_admin_pages_render_through_the_settings_page_shell(self):
        """The admin pages wear the settings look: the demo shell body and
        menu, the settings column of white panels, and their usual content."""
        self._sign_in_admin()
        for page_url, own_content in (
            (reverse("MMM:index"), "Please select the player you want to play as:"),
            (reverse("MMM:viewPlayer", args=[self.lucas.id]), "Challenges"),
            (reverse("MMM:viewCard", args=[self.lucas_card_ids[0]]), "Owner history"),
        ):
            content = self.client.get(page_url).content.decode()
            self.assertIn('<body class="demoPage">', content, page_url)
            self.assertIn(
                '<link rel="stylesheet" href="/static/demoNavigation.css">',
                content,
                page_url,
            )
            self.assertIn('class="demoNav"', content, page_url)
            self.assertIn(f'href="{reverse("MMM:index")}"', content, page_url)
            self.assertIn('class="fit-picture fullpage-background"', content, page_url)
            self.assertIn('<div class="demoSettings">', content, page_url)
            self.assertGreaterEqual(
                content.count('class="demoSettingsPanel"'), 2, page_url
            )
            self.assertIn(own_content, content, page_url)

    def test_settings_page_holds_the_card_zoom_and_hold_duration_preferences(self):
        self._sign_in_admin()
        response = self.client.get(reverse("MMM:demoSettings"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        for link in ("Title", "Deck", "Settings", "Admin"):
            self.assertContains(response, link)
        self.assertContains(response, "Card zoom")
        self.assertContains(response, '<input type="hidden" name="enable" value="false">')
        self.assertContains(response, "Disable hover card zoom")
        self.assertContains(response, "Hold duration")
        self.assertContains(response, '<input type="range"')
        self.assertNotIn("cardContainer", content)

    def test_settings_page_toggles_card_zoom_from_the_demo_menu(self):
        self._sign_in_admin()
        settings_url = reverse("MMM:demoSettings")

        content = self.client.get(settings_url).content.decode()
        for menu_entry in ("Title", "Deck", "Settings", "Admin"):
            self.assertIn(menu_entry, content)
        self.assertNotIn("Playing as", content)
        self.assertRegex(content, r'data-card-zoom="enabled"')
        self.assertIn("Disable hover card zoom", content)

        self.client.post(reverse("MMM:toggleCardZoom"), {"enable": "false"})
        disabled_content = self.client.get(settings_url).content.decode()
        self.assertRegex(disabled_content, r'data-card-zoom="disabled"')
        self.assertIn("Enable hover card zoom", disabled_content)

        self.client.post(reverse("MMM:pickDeckTeam"), {"team": "Owlbears"})
        owlbears = self._created_player("Owlbears")
        game = self._latest_team_game("Owlbears")
        known_player_settings = self.client.get(settings_url).content.decode()
        self.assertIn("Playing as", known_player_settings)
        self.assertIn("Owlbears", known_player_settings)

        self.client.post(reverse("MMM:confirmChallenge", args=[game.id, owlbears.id]))
        board_url = reverse("MMM:viewBoard", args=[game.id, owlbears.id])
        self.assertNotIn("zoomCards", self.client.get(board_url).content.decode())

        self.client.post(reverse("MMM:toggleCardZoom"), {"enable": "true"})
        self.assertIn("zoomCards", self.client.get(board_url).content.decode())

    def test_corner_menu_ships_collapsed_with_the_profile_tucked_behind_the_toggle(self):
        """The demo corner menu ships tiny: the toggle closed, the profile block
        tucked beside it in the nav; opening the menu alone restores the identity."""
        self.client.post(reverse("MMM:pickDeckTeam"), {"team": "Owlbears"})
        content = self.client.get(reverse("MMM:demoSettings")).content.decode()

        for menu_entry in ("Title", "Deck", "Settings"):
            self.assertIn(menu_entry, content)
        self.assertIn("open menu", content)
        self.assertIn("Playing as", content)
        self.assertIn("<h2>Owlbears</h2>", content)
        self.assertIn('class="fit-picture" src="/static/MMM/profile.jpg"', content)
        self.assertNotIn("<details open", content)

        self.assertEqual(content.count('class="playerInfo"'), 1)
        nav_start = content.index('<nav class="demoNav">')
        nav_end = content.index("</nav>")
        menu_close = content.index("</details>")
        identity = content.index('<div class="playerInfo">')
        self.assertTrue(nav_start < menu_close < nav_end)
        self.assertTrue(nav_start < identity < nav_end)
        self.assertLess(menu_close, identity)

    def test_back_button_follows_the_demo_pages_but_never_the_title_page(self):
        title_content = self.client.get(reverse("MMM:titlePage")).content.decode()
        self.assertNotIn('class="backlink"', title_content)

        self.client.post(reverse("MMM:play"))
        game = Game.objects.get(title="Annabel vs Lucas")
        annabel = self._created_player("Annabel")
        self.client.get(reverse("MMM:viewGameAsPlayer", args=[game.id, annabel.id]))
        confirm_url = reverse("MMM:confirmChallenge", args=[game.id, annabel.id])
        self.assertRedirects(self.client.post(confirm_url), reverse("MMM:viewBoard", args=[game.id, annabel.id]))

        title_backlink = f'<a class="backlink" href="{reverse("MMM:titlePage")}">back</a>'
        for page_url in (
            reverse("MMM:viewBoard", args=[game.id, annabel.id]),
            reverse("MMM:deckPage"),
            reverse("MMM:demoSettings"),
        ):
            content = self.client.get(page_url).content.decode()
            self.assertEqual(content.count('class="backlink"'), 1)
            self.assertIn(title_backlink, content)

        self.assertNotIn('class="backlink"', self.client.get(reverse("MMM:titlePage")).content.decode())

    def test_back_button_covers_the_admin_pages_too(self):
        self._sign_in_admin()
        admin_root = self.client.get(reverse("MMM:index")).content.decode()
        self.assertEqual(admin_root.count('class="backlink"'), 1)
        self.assertIn(f'<a class="backlink" href="{reverse("MMM:titlePage")}">back</a>', admin_root)

        entry_backlink = f'<a class="backlink" href="{reverse("MMM:home")}">back</a>'
        for page_url in (
            reverse("MMM:viewPlayer", args=[self.lucas.id]),
            reverse("MMM:viewCard", args=[self.lucas_card_ids[0]]),
        ):
            content = self.client.get(page_url).content.decode()
            self.assertEqual(content.count('class="backlink"'), 1)
            self.assertIn(entry_backlink, content)

        started_challenge = self.client.get(reverse("MMM:createGame", args=[self.lucas.id])).content.decode()
        self.assertEqual(started_challenge.count('class="backlink"'), 1)
        self.assertIn(f'<a class="backlink" href="{reverse("MMM:viewPlayer", args=[self.lucas.id])}">back</a>', started_challenge)

        fresh_game = Game.objects.latest("id")
        game_page = self.client.get(reverse("MMM:viewGame", args=[fresh_game.id])).content.decode()
        self.assertEqual(game_page.count('class="backlink"'), 1)
        self.assertIn(entry_backlink, game_page)

    def test_result_page_back_button_returns_to_the_previous_game_page(self):
        rival = Player.objects.create(name="Rival")
        rival_owner = CardOwnerHistory.objects.create(cardOwner=rival)
        rival_cards = [
            Card.objects.create(title=f"Rival-{index}", artSource="", cardType=index % 4)
            for index in range(4)
        ]
        for card in rival_cards:
            card.ownerHistory.add(rival_owner)

        game = Game.createHumanChallenge(player_id=self.lucas.id)
        game.save()
        game.history.addHumanChallenger(self.lucas.id, self.lucas_card_ids[0])
        robot = game.history.addRobotChallenger(rival.id)
        robot.defeated = True
        robot.save()

        result = self.client.get(reverse("MMM:viewResult", args=[game.id, self.lucas.id]))
        self.assertEqual(result.status_code, 200)
        content = result.content.decode()
        self.assertEqual(content.count('class="backlink"'), 1)
        self.assertIn(
            f'<a class="backlink" href="{reverse("MMM:viewGameAsPlayer", args=[game.id, self.lucas.id])}">back</a>',
            content,
        )

    def test_back_button_lies_after_page_content_instead_of_over_it(self):
        """The link used to be pinned to the viewport corner, floating mid-page on tall pages."""
        self._sign_in_admin()

        docs_content = self.client.get(reverse("MMM:apiSwaggerUI")).content.decode()
        self.assertIn('<body class="">', docs_content)
        self.assertGreater(
            docs_content.index('class="backlink"'),
            docs_content.rindex("</div>"),
            "back button must follow the content on the API docs page",
        )

        for demo_url in (
            reverse("MMM:deckPage"),
            reverse("MMM:demoSettings"),
            reverse("MMM:index"),
            reverse("MMM:viewPlayer", args=[self.lucas.id]),
        ):
            content = self.client.get(demo_url).content.decode()
            self.assertIn('<body class="demoPage">', content, demo_url)
            self.assertGreater(
                content.index('class="backlink"'),
                content.rindex("</div>"),
                f"back button must follow the content on {demo_url}",
            )

    def test_anonymous_play_opens_the_existing_annabel_vs_lucas_game(self):
        response = self.client.post(reverse("MMM:play"))
        board_url = response["Location"]
        self.assertEqual(response.status_code, 302)
        self.assertTrue(board_url.startswith("/MMM/game/"))
        self.assertTrue(board_url.endswith("/board/%d/" % self._created_player("Annabel").id))

        game = Game.objects.get(title="Annabel vs Lucas")
        self.assertEqual(board_url, reverse("MMM:viewBoard", args=[game.id, self._created_player("Annabel").id]))
        participants = list(game.history.participants.select_related("player"))
        participants_by_player = {
            participant.player.name: participant for participant in participants
        }
        self.assertEqual(
            set(participants_by_player), {"Annabel", "Lucas"}
        )
        self.assertFalse(participants_by_player["Annabel"].computerControlled)
        self.assertTrue(participants_by_player["Lucas"].computerControlled)

        annabel_deck = participants_by_player["Annabel"].deck
        self.assertEqual(len(self._deck_card_ids(annabel_deck)), DEMO_DECK_CARD_COUNT)
        self.assertTrue(set(self._deck_card_ids(annabel_deck)) <= set(self.lucas_card_ids))
        lucas_deck = participants_by_player["Lucas"].deck
        self.assertEqual(len(self._deck_card_ids(lucas_deck)), DEMO_DECK_CARD_COUNT)
        self.assertTrue(set(self._deck_card_ids(lucas_deck)) <= set(self.lucas_card_ids))

        draft_response = self.client.get(board_url)
        self.assertRedirects(
            draft_response,
            reverse("MMM:viewGameAsPlayer", args=[game.id, participants_by_player["Annabel"].player_id]),
        )
        draft = self.client.get(draft_response["Location"])
        self.assertContains(draft, "Annabel vs Lucas game details")
        self.assertContains(draft, "Shuffle the deck and load board")

        confirm_response = self.client.post(
            reverse("MMM:confirmChallenge", args=[game.id, participants_by_player["Annabel"].player_id])
        )
        self.assertRedirects(confirm_response, board_url)
        board = self.client.get(board_url)
        self.assertEqual(board.status_code, 200)
        self.assertIn("Deck: 9 | Hand: 0", board.content.decode())

        resumed = self.client.post(reverse("MMM:play"))
        self.assertEqual(resumed["Location"], board_url)
        self.assertEqual(self.client.get(board_url).status_code, 200)

    def test_owlbears_play_passes_the_draft_and_reaches_lucasbot(self):
        response = self.client.post(reverse("MMM:pickDeckTeam"), {"team": "Owlbears"})
        self.assertEqual(response.status_code, 302)

        owlbears = self._created_player("Owlbears")
        game = self._latest_team_game("Owlbears")
        draft_url = response["Location"]
        self.assertEqual(
            draft_url, reverse("MMM:viewGameAsPlayer", args=[game.id, owlbears.id])
        )

        draft = self.client.get(draft_url)
        self.assertContains(draft, "Owlbears vs Lucasbot game details")
        self.assertContains(draft, "Lucasbot")
        self.assertContains(draft, "Shuffle the deck and load board")

        deck_page = self.client.get(reverse("MMM:deckPage"))
        self.assertContains(deck_page, "Playing as Owlbears")

        confirm = self.client.post(
            reverse("MMM:confirmChallenge", args=[game.id, owlbears.id])
        )
        board_url = confirm["Location"]
        self.assertEqual(board_url, reverse("MMM:viewBoard", args=[game.id, owlbears.id]))
        board = self.client.get(board_url)
        self.assertEqual(board.status_code, 200)
        self.assertIn("Deck: 9 | Hand: 0", board.content.decode())

        participants = {
            participant.player.name: participant
            for participant in game.history.participants.select_related("player")
        }
        self.assertFalse(participants["Owlbears"].computerControlled)
        self.assertTrue(participants["Lucasbot"].computerControlled)
        self.assertEqual(len(self._deck_card_ids(participants["Owlbears"].deck)), DEMO_DECK_CARD_COUNT)
        self.assertTrue(
            set(self._deck_card_ids(participants["Owlbears"].deck)) <= set(self.lucas_card_ids)
        )

        replay = self.client.post(reverse("MMM:play"))
        self.assertEqual(replay["Location"], board_url)

    def test_team_play_returns_to_the_board_of_the_single_in_progress_game(self):
        self.client.post(reverse("MMM:pickDeckTeam"), {"team": "Owlbears"})
        owlbears = self._created_player("Owlbears")
        game = self._latest_team_game("Owlbears")

        self.client.post(reverse("MMM:confirmChallenge", args=[game.id, owlbears.id]))
        board_url = reverse("MMM:viewBoard", args=[game.id, owlbears.id])
        self.assertEqual(self.client.get(board_url).status_code, 200)

        response = self.client.post(reverse("MMM:play"))

        self.assertRedirects(response, board_url, fetch_redirect_response=False)
        self.assertIn("Deck: 9 | Hand: 0", self.client.get(board_url).content.decode())

    def test_team_play_without_a_begun_game_opens_the_draft_game_page(self):
        self.client.post(reverse("MMM:pickDeckTeam"), {"team": "Hunters"})
        hunters = self._created_player("Hunters")
        game = self._latest_team_game("Hunters")

        response = self.client.post(reverse("MMM:play"))

        draft_url = reverse("MMM:viewGameAsPlayer", args=[game.id, hunters.id])
        self.assertRedirects(response, draft_url, fetch_redirect_response=False)
        self.assertContains(self.client.get(draft_url), "Shuffle the deck and load board")

    def test_team_play_with_two_in_progress_games_falls_back_to_the_draft(self):
        self.client.post(reverse("MMM:pickDeckTeam"), {"team": "Owlbears"})
        owlbears = self._created_player("Owlbears")
        first_game = self._latest_team_game("Owlbears")
        self.client.post(reverse("MMM:confirmChallenge", args=[first_game.id, owlbears.id]))

        second_game = create_demo_scenario(
            owlbears, demo_player("Lucasbot"), "Owlbears second begun game"
        )
        battle_services.ensure_game_initialized(second_game)

        response = self.client.post(reverse("MMM:play"))

        draft_url = reverse("MMM:viewGameAsPlayer", args=[second_game.id, owlbears.id])
        self.assertRedirects(response, draft_url, fetch_redirect_response=False)
        self.assertContains(self.client.get(draft_url), "Shuffle the deck and load board")

    def test_hunters_play_passes_the_draft_and_reaches_annabelbot(self):
        response = self.client.post(reverse("MMM:pickDeckTeam"), {"team": "Hunters"})
        self.assertEqual(response.status_code, 302)

        hunters = self._created_player("Hunters")
        game = self._latest_team_game("Hunters")
        draft_url = response["Location"]
        self.assertEqual(draft_url, reverse("MMM:viewGameAsPlayer", args=[game.id, hunters.id]))

        draft = self.client.get(draft_url)
        self.assertContains(draft, "Hunters vs Annabelbot game details")
        self.assertContains(draft, "Annabelbot")

        participants = {
            participant.player.name: participant
            for participant in game.history.participants.select_related("player")
        }
        self.assertFalse(participants["Hunters"].computerControlled)
        self.assertTrue(participants["Annabelbot"].computerControlled)
        self.assertEqual(len(self._deck_card_ids(participants["Hunters"].deck)), DEMO_DECK_CARD_COUNT)

    def test_every_team_selection_deals_a_new_random_ten_card_lucas_deck(self):
        self.client.post(reverse("MMM:pickDeckTeam"), {"team": "Owlbears"})
        first_deck = self._created_player("Owlbears").deck_set.latest("id")
        deck_count_after_first_selection = Deck.objects.count()

        self.client.post(reverse("MMM:pickDeckTeam"), {"team": "Owlbears"})
        second_deck = self._created_player("Owlbears").deck_set.latest("id")

        self.assertEqual(Deck.objects.count(), deck_count_after_first_selection + 1)
        self.assertNotEqual(second_deck.id, first_deck.id)
        self.assertEqual(len(self._deck_card_ids(second_deck)), DEMO_DECK_CARD_COUNT)
        self.assertEqual(second_deck.description, "ten cards from Lucas' collection")
        self.assertTrue(set(self._deck_card_ids(second_deck)) <= set(self.lucas_card_ids))

    def test_changing_team_leaves_the_old_scenario_and_enters_the_new_one(self):
        self.client.post(reverse("MMM:pickDeckTeam"), {"team": "Owlbears"})

        response = self.client.post(reverse("MMM:pickDeckTeam"), {"team": "Hunters"})

        hunters = self._created_player("Hunters")
        game = self._latest_team_game("Hunters")
        self.assertEqual(response["Location"], reverse("MMM:viewGameAsPlayer", args=[game.id, hunters.id]))
        draft = self.client.get(response["Location"])
        self.assertContains(draft, "Hunters vs Annabelbot game details")
        deck_page = self.client.get(reverse("MMM:deckPage"))
        self.assertContains(deck_page, "Playing as Hunters")
        self.assertNotContains(deck_page, "Playing as Owlbears")

    def test_deck_page_name_change_persists_on_the_logged_in_player(self):
        self.client.post(reverse("MMM:pickDeckTeam"), {"team": "Hunters"})
        hunters = self._created_player("Hunters")

        response = self.client.post(reverse("MMM:renameDeckPlayer"), {"name": "Hunters Prime"})

        self.assertEqual(response.status_code, 302)
        hunters.refresh_from_db()
        self.assertEqual(hunters.name, "Hunters Prime")
        deck_page = self.client.get(reverse("MMM:deckPage"))
        self.assertContains(deck_page, "Playing as Hunters Prime")
        self.assertContains(deck_page, 'value="Hunters Prime"')

        self.client.get(reverse("MMM:titlePage"))
        title_page = self.client.get(reverse("MMM:titlePage"))
        self.assertNotContains(title_page, NEW_VISITOR_GREETING)
        self.assertIn(re.search(
            r'<p class="demoGreeting">\s*(.*?)\s*</p>',
            title_page.content.decode(),
            re.S,
        ).group(1).strip(), applicable_title_greetings("Hunters Prime"))

    def test_anonymous_deck_page_shows_teams_without_name_or_deck(self):
        response = self.client.get(reverse("MMM:deckPage"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("You are a visitor", content)
        self.assertIn("Owlbears", content)
        self.assertIn("Hunters", content)
        self.assertNotIn("name=\"name\"", content)
        self.assertNotIn("cardContainer", content)

    def test_unknown_team_selection_is_refused(self):
        with self.assertRaises(Exception):
            self.client.post(reverse("MMM:pickDeckTeam"), {"team": "Cats"})
        self.assertIsNone(self._created_player("Cats"))


class MmmUrlPrefixTests(TestCase):
    """The game owns /MMM/ and nothing else: representative pages and APIs
    resolve under the mount, their unprefixed equivalents route to no game
    view, and static assets stay at the root-relative /static/."""

    def test_reverse_resolves_representative_pages_and_apis_under_the_prefix(self):
        self.assertEqual(reverse("MMM:home"), "/MMM/")
        self.assertEqual(reverse("MMM:titlePage"), "/MMM/title/")
        self.assertEqual(reverse("MMM:play"), "/MMM/play/")
        self.assertEqual(reverse("MMM:resetGames"), "/MMM/game/reset/")
        self.assertEqual(reverse("MMM:index"), "/MMM/admin/")
        self.assertEqual(reverse("MMM:apiSchema"), "/MMM/api/schema/")
        self.assertEqual(reverse("MMM:apiSwaggerUI"), "/MMM/api/docs/")
        self.assertEqual(reverse("MMM:apiResetGames"), "/MMM/api/games/reset/")

    def test_representative_prefixed_pages_and_apis_serve_the_game(self):
        for url in (
            reverse("MMM:titlePage"),
            reverse("MMM:apiSchema"),
            reverse("MMM:apiSwaggerUI"),
        ):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
        self.assertRedirects(
            self.client.get(reverse("MMM:index")),
            f"{reverse('account_login')}?next={reverse('MMM:index')}",
        )

    def test_unprefixed_equivalents_do_not_serve_game_views(self):
        for url in (
            "/title/",
            "/play/",
            "/deck/",
            "/settings/",
            "/admin/",
            "/game/reset/",
            "/game/1/board/1/",
            "/api/schema/",
            "/api/docs/",
            "/api/games/reset/",
        ):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 404, url)

    def test_static_urls_stay_root_relative_from_the_prefixed_pages(self):
        self.assertEqual(settings.STATIC_URL, "/static/")
        content = self.client.get(reverse("MMM:titlePage")).content.decode()
        self.assertIn('href="/static/style.css"', content)
        self.assertNotIn('"/MMM/static/', content)


class BandSiteTests(TestCase):
    """The archived Painted Pillars band site is served at the domain root
    next to the game at /MMM/: home links every news card to the post's
    own archived URL, releases at /music/ with the /songs/ alias, the
    about biography and the social-links contact page, all with the stage
    photo as a page background behind black-backed paragraphs."""

    BAND_PAGES = {
        "home": "/",
        "music": "/music/",
        "songs": "/songs/",
        "about": "/about/",
        "contact": "/contact/",
    }

    POST_URLS = ["/" + post["url"] for post in NEWS_ITEMS]

    def _page_content(self, page):
        return self.client.get(self.BAND_PAGES[page]).content.decode()

    def _band_urls(self):
        """Every band page: the five sections and each archived news post."""
        return list(self.BAND_PAGES.values()) + self.POST_URLS

    def test_band_routes_resolve_at_the_domain_root(self):
        self.assertEqual(reverse("band_home"), "/")
        self.assertEqual(reverse("band_music"), "/music/")
        self.assertEqual(reverse("band_songs"), "/songs/")
        self.assertEqual(reverse("band_about"), "/about/")
        self.assertEqual(reverse("band_contact"), "/contact/")

    def test_every_band_page_serves_200_with_shared_navigation_and_game_link(self):
        for url in self._band_urls():
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
            content = response.content.decode()
            for nav_url in ("/", "/music/", "/about/", "/contact/"):
                self.assertIn(f'href="{nav_url}"', content, url)
            self.assertIn('href="/MMM/"', content, url)
            self.assertNotIn('href="/live/"', content, url)
            self.assertNotIn('href="/press-kit/"', content, url)
            self.assertNotIn("wpforms", content, url)
            self.assertNotIn("wp-content", content, url)
            if url != self.BAND_PAGES["contact"]:
                self.assertNotIn('href="/accounts/login/"', content, url)

    def test_every_band_page_except_home_carries_the_back_link_to_the_band_home(self):
        home = self._page_content("home")
        self.assertNotIn('class="backlink"', home)

        band_home_backlink = f'<a class="backlink" href="{reverse("band_home")}">back</a>'
        for url in self._band_urls():
            if url == self.BAND_PAGES["home"]:
                continue
            content = self.client.get(url).content.decode()
            self.assertEqual(content.count('class="backlink"'), 1, url)
            self.assertIn(band_home_backlink, content, url)

    def test_songs_alias_serves_the_releases_page(self):
        for url in (self.BAND_PAGES["music"], self.BAND_PAGES["songs"]):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
            content = response.content.decode()
            self.assertIn("Answer", content)
            self.assertIn("The Stoic", content)
            self.assertIn("https://open.spotify.com/artist/7FQFAibyxDa9kBjFjSgYpH", content)

    def test_every_archived_post_serves_its_own_page_from_its_home_news_card(self):
        home = self._page_content("home")
        for post in NEWS_ITEMS:
            post_url = "/" + post["url"]
            self.assertEqual(reverse(post["urlName"]), post_url, post["title"])
            self.assertIn(f'href="{post_url}"', home, post["title"])
            response = self.client.get(post_url)
            self.assertEqual(response.status_code, 200, post["title"])
            content = response.content.decode()
            self.assertIn(post["title"], content, post["title"])
            self.assertIn(post["date"], content, post["title"])
            self.assertIn(post["categories"][0], content, post["title"])

    def test_post_pages_hold_the_text_the_snapshots_preserved(self):
        post_texts = {
            "band_post_noorderlicht": (
                "Join us for a vibrant mash-up of music and visual art!",
                "the debut event of Beats &amp; Bites Production",
                "Our last concert was in Leiden",
                "https://noorderlichtcafe.nl/beats-bites/",
                "https://www.patreon.com/user?u=142072920",
                "we’ll send you a download link ourselves if you include your email.",
            ),
            "band_post_juvenile": (
                "calls for infantile behaviour",
                "did we mention the track will feature a glockenspiel?",
                "The whole world is a playground",
            ),
            "band_post_new_recordings": (
                "About two weeks ago we recorded two brand new songs!",
            ),
            "band_post_januari_the_27th": (
                "Curious what kind of song it will be?",
                "performing the song live at Stukafest Delft last year",
                "https://open.spotify.com/playlist/4w7Wlfpb9mmfsSikOs5oN1",
                "https://www.instagram.com/p/Cb8E0CXDxV1/",
            ),
            "band_post_collywobbles": (
                "Get ready to relax and let the day slide away with our new song!",
                "‘A Portrait of the Artist as Young Man’",
                "which is of course a pretext to skip class",
            ),
            "band_post_mary": (
                "a mysterious feeling of sickness and a call for help to a divine mother figure",
                "made by Floris Springintveld",
            ),
            "band_post_shop_window": (
                "At May the 7th we played at the shop window of the Vintage Department Store in Leiden.",
            ),
            "band_post_a_drink": (
                "Best enjoyed in a dark and quiet room.",
            ),
            "band_post_new_studio_session": (
                "recording studio Peggy 51",
            ),
            "band_post_first_music_video": (
                "made in association with student of Grafisch Lyceum Utrecht",
            ),
            "band_post_leidscement": (
                "An interview by Elly Jousma about our first live experience and more.",
                "https://leidscement.nl/podiumkunsten/painted-pillars-van-studentenkamer-naar-de-studio/",
            ),
            "band_post_second_single": (
                "Check out ‘Lovely’ on Spotify and other streaming services.",
            ),
            "band_post_stukafest": (
                "Our debut live performance at Stukafest Leiden was a blast!",
                "Photo by Brian Mul/ Video’s by Stephanie Esajas",
            ),
            "band_post_mare": (
                "Our first interview!",
                "https://www.mareonline.nl/cultuur/de-leden-van-studentenband-painted-pillars-tasten-af-hoe-groot-ze-mogen-dromen/",
            ),
            "band_post_debut_single": (
                "Check out our debut single on Spotify and other streaming services",
            ),
        }
        for url_name, phrases in post_texts.items():
            content = self.client.get(reverse(url_name)).content.decode()
            for phrase in phrases:
                self.assertIn(phrase, content, url_name)
        for_a_while = self.client.get(reverse("band_post_for_a_while")).content.decode()
        self.assertIn("‘For A While’ is out now!", for_a_while)
        self.assertNotIn("bandPostParagraph", for_a_while)

    def test_home_shows_the_listen_cta_and_links_every_archived_news_card(self):
        content = self._page_content("home")
        self.assertIn("Listen to us here!", content)
        self.assertIn('href="/music/"', content)
        self.assertIn("News", content)
        self.assertIn("Upcoming concert at Noorderlicht in Amsterdam", content)
        self.assertIn("A celebration of childishness", content)
        self.assertIn("New studio session", content)
        self.assertIn("We rocked the shop window!", content)
        self.assertIn("Our first music video!", content)
        self.assertIn("Our first interview!", content)
        self.assertIn("band/news/pay.jpg", content)
        self.assertIn("band/news/collywobbles.jpg", content)
        self.assertIn("band/news/a-drink.jpg", content)
        self.assertIn("band/news/first-music-video.jpg", content)
        self.assertIn("band/news/leidscement.png", content)
        self.assertIn("band/news/second-single.jpg", content)
        self.assertIn("band/news/mare.png", content)

    def test_music_links_streaming_platforms_and_lists_archived_releases(self):
        content = self._page_content("music")
        self.assertIn("https://open.spotify.com/artist/7FQFAibyxDa9kBjFjSgYpH", content)
        self.assertIn(
            "https://www.youtube.com/watch?v=HDyESqUPBmc&amp;list=PLKC6VD0RhYE4csTWJnUeiLe-R7hJwy6Dj",
            content,
        )
        self.assertIn("https://music.apple.com/gb/artist/painted-pillars/1603642369", content)
        for release_name in (
            "Answer", "Catastrophe", "Bell", "Pay", "Collywobbles",
            "Mary", "A Drink", "For A While", "Lovely", "The Stoic",
        ):
            self.assertIn(release_name, content)
            self.assertIn("https://open.spotify.com/track/", content)

    def test_about_shows_the_archived_band_bio_and_member_descriptions(self):
        content = self._page_content("about")
        self.assertIn("radical eclecticism", content)
        self.assertIn("Pop music as it is meant to be.", content)
        self.assertIn("band/band-photo.jpg", content)
        self.assertIn("Eric Faassen", content)
        self.assertIn("singer and guitarist", content)
        self.assertIn("Rob Müller", content)
        self.assertIn("bassist, cover art painter", content)
        self.assertIn("Lucas Willemsens", content)
        self.assertIn("drummer, poet and computer whisperer", content)

    def test_contact_offers_social_links_and_no_form_to_anonymous_visitors(self):
        content = self._page_content("contact")
        self.assertIn("https://www.instagram.com/paintedpillars/", content)
        self.assertIn("https://open.spotify.com/artist/7FQFAibyxDa9kBjFjSgYpH", content)
        self.assertIn("https://www.youtube.com/channel/UCPLO8M2TtIZi3aUkXG3psrg", content)
        self.assertIn("https://music.apple.com/gb/artist/painted-pillars/1603642369", content)
        self.assertNotIn("<form", content)
        self.assertNotIn("<input", content)

    def test_band_styling_and_assets_are_served_from_the_local_static_files(self):
        for url in self._band_urls():
            self.assertIn('href="/static/band.css"', self.client.get(url).content.decode(), url)
        for asset in (
            "band.css",
            "band/logo-tile.png",
            "band/logo-header.png",
            "band/stage-photo.jpg",
            "band/band-photo.jpg",
            "band/fonts/lobster.woff2",
            "band/fonts/special-elite.woff2",
            "band/spotify.svg",
            "band/youtube.svg",
            "band/apple-music.svg",
            "band/news/pay.jpg",
            "band/news/collywobbles.jpg",
            "band/news/shop-window.jpg",
            "band/news/a-drink.jpg",
            "band/news/studio-session.jpg",
            "band/news/for-a-while.jpg",
            "band/news/first-music-video.jpg",
            "band/news/leidscement.png",
            "band/news/second-single.jpg",
            "band/news/mare.png",
        ):
            self.assertIsNotNone(finders.find(asset), asset)

    def test_the_game_keeps_working_under_the_mmm_mount_next_to_the_band_site(self):
        self.assertEqual(reverse("MMM:home"), "/MMM/")
        response = self.client.get(reverse("MMM:titlePage"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Magical Masters")


class ContactFormTests(TestCase):
    """The contact page's mail form is for signed-in accounts only: a signed
    in visitor writes the band at the configured contact address with a copy
    to their own email, an incomplete submission reports what is missing
    without sending anything, and anonymous visitors neither see the form
    nor trigger a mail."""

    def test_signed_in_accounts_see_the_mail_form(self):
        self.client.force_login(_verified_account("someone.else", "someone.else@gmail.com"))

        content = self.client.get(reverse("band_contact")).content.decode()
        self.assertIn("<form", content)
        self.assertIn('name="subject"', content)
        self.assertIn('name="message"', content)
        self.assertIn('type="submit"', content)
        self.assertIn("someone.else@gmail.com", content)

    def test_a_valid_submission_mails_the_band_with_a_copy_to_the_sender(self):
        self.client.force_login(_verified_account("someone.else", "someone.else@gmail.com"))

        response = self.client.post(
            reverse("band_contact"),
            {"subject": "Booking question", "message": "Can you play our party in March?"},
        )

        self.assertRedirects(response, f"{reverse('band_contact')}?sent=1")
        self.assertEqual(len(mail.outbox), 1)
        sent = mail.outbox[0]
        self.assertEqual(sent.subject, "Booking question")
        self.assertEqual(sent.body, "Can you play our party in March?")
        self.assertEqual(sent.from_email, settings.DEFAULT_FROM_EMAIL)
        self.assertEqual(sent.to, [settings.CONTACT_EMAIL])
        self.assertEqual(sent.cc, ["someone.else@gmail.com"])

        confirmation = self.client.get(f"{reverse('band_contact')}?sent=1").content.decode()
        self.assertIn("Your message has been mailed to the band", confirmation)

    def test_an_incomplete_submission_reports_the_error_and_sends_nothing(self):
        self.client.force_login(_verified_account("someone.else", "someone.else@gmail.com"))

        response = self.client.post(
            reverse("band_contact"), {"subject": "Hello", "message": ""}
        )

        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("both a subject and a body", content)
        self.assertIn('value="Hello"', content)
        self.assertEqual(len(mail.outbox), 0)

    def test_anonymous_visitors_never_see_the_form_or_mail_the_band(self):
        content = self.client.get(reverse("band_contact")).content.decode()
        self.assertNotIn("<form", content)
        self.assertNotIn("<input", content)

        response = self.client.post(
            reverse("band_contact"), {"subject": "Hi", "message": "Hello"}
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(mail.outbox), 0)


def _link_account(email, player_name):
    """Run the controlled account-to-player link operation the way the
    operator does, and return what it reported."""
    output = StringIO()
    call_command("link_account", email, player_name, stdout=output)
    return output.getvalue()


class AccountRoutesTests(TestCase):
    """The allauth account routes are served at the domain root next to the
    band site and the game at /MMM/: the login page offers Google sign-in,
    local signups and password logins stay off, and the pages render through
    the demo shell styling."""

    def test_account_routes_resolve_at_the_domain_root(self):
        self.assertEqual(reverse("account_login"), "/accounts/login/")

    def test_the_login_page_offers_the_google_provider(self):
        response = self.client.get(reverse("account_login"))
        self.assertEqual(response.status_code, 200)
        self.assertIn('href="/accounts/google/login/', response.content.decode())

    def test_local_signup_and_password_routes_stay_off(self):
        for url in ("/accounts/signup/", "/accounts/password/change/"):
            self.assertEqual(self.client.get(url).status_code, 404, url)

    def test_the_game_and_the_band_site_keep_their_routes_next_to_the_accounts(self):
        self.assertEqual(reverse("band_home"), "/")
        self.assertEqual(reverse("MMM:home"), "/MMM/")
        self.assertEqual(self.client.get(reverse("MMM:titlePage")).status_code, 200)

    def test_the_account_pages_render_through_the_demo_shell(self):
        login = self.client.get(reverse("account_login")).content.decode()
        self.assertIn('<body class="demoPage">', login)
        self.assertIn('href="/static/style.css"', login)
        self.assertIn('href="/static/demoNavigation.css"', login)
        self.assertIn("demoSettingsPanel", login)

        self.client.force_login(_verified_account("someone.else", "someone.else@gmail.com"))
        for account_url in (reverse("account_logout"), reverse("socialaccount_connections")):
            page = self.client.get(account_url).content.decode()
            self.assertIn('<body class="demoPage">', page, account_url)
            self.assertIn("demoSettingsPanel", page, account_url)
        logout = self.client.get(reverse("account_logout")).content.decode()
        self.assertIn('class="demoNameForm"', logout)


class AccountPlayerLinkingTests(TestCase):
    """The one-to-one link between an authenticated account and a player is
    established only by the controlled linking operation: it refuses
    accounts that never signed in and players that do not exist, creates
    neither, and never lets either side of the link be taken twice."""

    def setUp(self):
        self.admin = _verified_account("paintedpillars", ADMIN_ACCOUNT_EMAIL)
        self.lucas = Player.objects.create(name="Lucas")

    def test_the_operation_links_a_signed_in_account_to_an_existing_player(self):
        output = _link_account(ADMIN_ACCOUNT_EMAIL, "lucas")

        self.assertIn("Lucas", output)
        self.lucas.refresh_from_db()
        self.assertEqual(self.lucas.account, self.admin)
        self.assertEqual(self.admin.player, self.lucas)

    def test_the_operation_matches_email_and_player_name_case_insensitively(self):
        _link_account("PAINTEDpillars@GMAIL.com", "lucas")
        self.lucas.refresh_from_db()
        self.assertEqual(self.lucas.account, self.admin)

    def test_linking_an_existing_link_again_reports_it_and_changes_nothing(self):
        _link_account(ADMIN_ACCOUNT_EMAIL, "lucas")
        output = _link_account(ADMIN_ACCOUNT_EMAIL, "Lucas")

        self.assertIn("already linked", output)
        self.assertEqual(Player.objects.filter(name="Lucas").count(), 1)

    def test_an_account_that_never_signed_in_cannot_claim_a_player(self):
        with self.assertRaises(CommandError):
            _link_account("stranger@gmail.com", "lucas")
        self.assertEqual(get_user_model().objects.count(), 1)
        self.lucas.refresh_from_db()
        self.assertIsNone(self.lucas.account)

    def test_an_unknown_player_is_never_created(self):
        with self.assertRaises(CommandError):
            _link_account(ADMIN_ACCOUNT_EMAIL, "Nobody")
        self.assertFalse(Player.objects.exclude(id=self.lucas.id).exists())

    def test_a_linked_player_cannot_be_linked_to_another_account(self):
        _link_account(ADMIN_ACCOUNT_EMAIL, "lucas")
        _verified_account("someone.else", "someone.else@gmail.com")

        with self.assertRaises(CommandError):
            _link_account("someone.else@gmail.com", "Lucas")
        self.lucas.refresh_from_db()
        self.assertEqual(self.lucas.account, self.admin)

    def test_a_linked_account_cannot_be_linked_to_another_player(self):
        _link_account(ADMIN_ACCOUNT_EMAIL, "lucas")
        ruben = Player.objects.create(name="Ruben")

        with self.assertRaises(CommandError):
            _link_account(ADMIN_ACCOUNT_EMAIL, "Ruben")
        ruben.refresh_from_db()
        self.assertIsNone(ruben.account)
        self.lucas.refresh_from_db()
        self.assertEqual(self.lucas.account, self.admin)

    def test_the_database_rejects_a_second_player_on_one_account(self):
        _link_account(ADMIN_ACCOUNT_EMAIL, "lucas")

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Player.objects.create(name="Annabel", account=self.admin)
        self.assertEqual(Player.objects.filter(account=self.admin).count(), 1)


class AdminAccessTests(TestCase):
    """Only the account with the verified designated admin email may enter
    the game's admin pages: anonymous visitors are sent to the login first,
    any other signed-in account is denied on the server, and the admin entry
    stays out of every navigation that account cannot use."""

    def _admin_link(self):
        return f'href="{reverse("MMM:index")}"'

    def test_anonymous_admin_visits_are_sent_to_the_login(self):
        self.assertRedirects(
            self.client.get(reverse("MMM:index")),
            f"{reverse('account_login')}?next={reverse('MMM:index')}",
        )

    def test_any_other_signed_in_account_is_denied(self):
        self.client.force_login(_verified_account("someone.else", "someone.else@gmail.com"))
        self.assertEqual(self.client.get(reverse("MMM:index")).status_code, 403)

    def test_an_unverified_copy_of_the_admin_email_is_denied(self):
        copycat = get_user_model().objects.create_user(
            username="copycat", email=ADMIN_ACCOUNT_EMAIL
        )
        EmailAddress.objects.create(
            user=copycat, email=ADMIN_ACCOUNT_EMAIL, verified=False, primary=True
        )
        self.client.force_login(copycat)
        self.assertEqual(self.client.get(reverse("MMM:index")).status_code, 403)

    def test_the_verified_admin_account_is_granted(self):
        self.client.force_login(_verified_account("paintedpillars", ADMIN_ACCOUNT_EMAIL))
        self.assertEqual(self.client.get(reverse("MMM:index")).status_code, 200)

    def test_the_band_navigation_admin_entry_appears_only_for_the_admin(self):
        band_pages = (reverse("band_home"), reverse("band_music"), reverse("band_about"))
        for page_url in band_pages:
            self.assertNotIn(self._admin_link(), self.client.get(page_url).content.decode())

        self.client.force_login(_verified_account("someone.else", "someone.else@gmail.com"))
        for page_url in band_pages:
            self.assertNotIn(self._admin_link(), self.client.get(page_url).content.decode())
        self.client.logout()

        self.client.force_login(_verified_account("paintedpillars", ADMIN_ACCOUNT_EMAIL))
        for page_url in band_pages:
            self.assertIn(self._admin_link(), self.client.get(page_url).content.decode())

    def test_the_demo_menu_admin_entry_appears_only_for_the_admin(self):
        settings_page = reverse("MMM:demoSettings")
        self.assertNotIn(self._admin_link(), self.client.get(settings_page).content.decode())

        self.client.force_login(_verified_account("someone.else", "someone.else@gmail.com"))
        self.assertNotIn(self._admin_link(), self.client.get(settings_page).content.decode())
        self.client.logout()

        self.client.force_login(_verified_account("paintedpillars", ADMIN_ACCOUNT_EMAIL))
        self.assertIn(self._admin_link(), self.client.get(settings_page).content.decode())

    def test_the_band_navigation_has_no_sign_in_entry(self):
        for page_url in (reverse("band_home"), reverse("band_music"), reverse("band_about")):
            content = self.client.get(page_url).content.decode()
            self.assertNotIn(reverse("account_login"), content)

    def test_the_contact_page_links_anonymous_visitors_to_the_login(self):
        contact = self.client.get(reverse("band_contact"))
        self.assertEqual(contact.status_code, 200)
        content = contact.content.decode()
        self.assertIn(f'href="{reverse("account_login")}"', content)
        self.assertEqual(self.client.get(reverse("account_login")).status_code, 200)

    def test_the_contact_page_sign_in_link_stays_away_from_signed_in_accounts(self):
        self.client.force_login(_verified_account("paintedpillars", ADMIN_ACCOUNT_EMAIL))
        contact = self.client.get(reverse("band_contact"))
        self.assertNotIn(f'href="{reverse("account_login")}"', contact.content.decode())


class LogoutEntryTests(TestCase):
    """The allauth logout entry appears only for signed-in accounts: the
    shared band navigation offers it on every band page, the game's
    settings page offers it below the demo preferences, and posting it
    ends the session and returns to the band home page."""

    def _band_page_urls(self):
        """Every band page sharing the navigation: the five sections and
        each archived news post."""
        section_urls = [
            reverse(name)
            for name in ("band_home", "band_music", "band_songs", "band_about", "band_contact")
        ]
        return section_urls + ["/" + post["url"] for post in NEWS_ITEMS]

    def _logout_form_action(self):
        return f'action="{reverse("account_logout")}"'

    def test_the_shared_band_navigation_offers_logout_only_to_signed_in_accounts(self):
        for page_url in self._band_page_urls():
            self.assertNotIn(
                reverse("account_logout"), self.client.get(page_url).content.decode(), page_url
            )

        self.client.force_login(_verified_account("someone.else", "someone.else@gmail.com"))
        for page_url in self._band_page_urls():
            content = self.client.get(page_url).content.decode()
            self.assertIn(self._logout_form_action(), content, page_url)
            self.assertIn('method="post"', content, page_url)
            self.assertIn("Log out", content, page_url)

    def test_the_settings_page_offers_logout_only_to_signed_in_accounts(self):
        settings_url = reverse("MMM:demoSettings")
        anonymous = self.client.get(settings_url).content.decode()
        self.assertNotIn(reverse("account_logout"), anonymous)

        self.client.force_login(_verified_account("someone.else", "someone.else@gmail.com"))
        signed_in = self.client.get(settings_url).content.decode()
        self.assertIn(self._logout_form_action(), signed_in)
        self.assertIn("Log out", signed_in)

    def test_posting_the_logout_entry_ends_the_session_and_returns_to_the_band_home(self):
        self.client.force_login(_verified_account("someone.else", "someone.else@gmail.com"))
        settings_url = reverse("MMM:demoSettings")
        self.assertIn(self._logout_form_action(), self.client.get(settings_url).content.decode())

        self.assertRedirects(self.client.post(reverse("account_logout")), reverse("band_home"))

        self.assertNotIn(
            self._logout_form_action(), self.client.get(settings_url).content.decode()
        )


class GoogleAccountEndToEndTests(TestCase):
    """The end-to-end account story: a visitor follows the sign-in link on
    the contact page, the designated admin's Google account lands in the
    game linked to the existing Lucas player and reaches the admin pages,
    while a different signed-in account is denied there and never even sees
    the admin link."""

    def test_the_designated_admin_signs_in_and_reaches_the_admin_pages(self):
        lucas = Player.objects.create(name="Lucas")

        contact = self.client.get(reverse("band_contact"))
        self.assertIn(f'href="{reverse("account_login")}"', contact.content.decode())
        login_page = self.client.get(reverse("account_login"))
        self.assertEqual(login_page.status_code, 200)
        self.assertIn('href="/accounts/google/login/', login_page.content.decode())

        # The handshake itself runs on Google's pages; what it returns to the
        # site is the account Google verified. The one-time operation then
        # links that account to the existing Lucas player, creating nothing.
        admin = _verified_account("paintedpillars", ADMIN_ACCOUNT_EMAIL)
        link_output = _link_account(ADMIN_ACCOUNT_EMAIL, "lucas")
        self.assertIn("Lucas", link_output)
        lucas.refresh_from_db()
        self.assertEqual(lucas.account, admin)
        self.assertEqual(Player.objects.filter(name="Lucas").count(), 1)

        self.client.force_login(admin)
        home = self.client.get(reverse("band_home"))
        self.assertIn(f'href="{reverse("MMM:index")}"', home.content.decode())
        admin_page = self.client.get(reverse("MMM:index"))
        self.assertEqual(admin_page.status_code, 200)
        self.assertIn("Lucas", admin_page.content.decode())

    def test_a_different_signed_in_account_is_denied_everywhere(self):
        Player.objects.create(name="Lucas")
        _verified_account("paintedpillars", ADMIN_ACCOUNT_EMAIL)
        _link_account(ADMIN_ACCOUNT_EMAIL, "lucas")
        other = _verified_account("someone.else", "someone.else@gmail.com")
        self.client.force_login(other)

        for page_url in (reverse("band_home"), reverse("band_contact")):
            content = self.client.get(page_url).content.decode()
            self.assertNotIn(f'href="{reverse("MMM:index")}"', content)
        admin_page = self.client.get(reverse("MMM:index"))
        self.assertEqual(admin_page.status_code, 403)
        self.assertNotIn("Lucas", admin_page.content.decode())



def _run_node_harness(harness, label):
    """Execute a generated node harness and return its stdout, skipping when node is absent."""
    import os
    import subprocess
    import tempfile
    from unittest import SkipTest

    try:
        node_binary = subprocess.run(
            ['node', '--version'],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        raise SkipTest(f'node binary unavailable; skipping {label}')
    if node_binary.returncode != 0:
        raise SkipTest(f'node binary unavailable; skipping {label}')

    with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as handle:
        handle.write(harness)
        temp_path = handle.name
    try:
        completed = subprocess.run(['node', temp_path], capture_output=True, text=True, check=False)
    finally:
        os.unlink(temp_path)
    if completed.returncode != 0:
        raise AssertionError(
            f'{label} failed:\n'
            f'stdout={completed.stdout}\nstderr={completed.stderr}'
        )
    return completed.stdout


def _read_static_asset(file_name):
    import os

    static_dir = os.path.join(os.path.dirname(__file__), '..', 'var', 'www', 'static')
    with open(os.path.join(static_dir, file_name)) as static_file:
        return static_file.read()


class BoardViewportShortcutUnitTests(TestCase):
    """Zoom/viewport fit and end-turn release-key contracts on the board page."""

    def test_end_turn_hold_release_contract(self):
        drag_js = _read_static_asset('cardDragDrop.js')

        harness = FAKE_ELEMENT_DATASET_CORE + r"""
const documentListeners = {};
const body = new FakeElement('body');
const playerScreen = new FakeElement('div', 'playerScreen');
body.appendChild(playerScreen);
const basicMat = new FakeElement('ul', 'basic-mat table');
playerScreen.appendChild(basicMat);
const playerBoard = new FakeElement('li', 'playerBoard');
basicMat.appendChild(playerBoard);
const deckHand = new FakeElement('div', 'deckHand handContainer');
basicMat.appendChild(deckHand);
const handScroll = new FakeElement('div', 'hand-scroll');
deckHand.appendChild(handScroll);
const endTurnForm = new FakeElement('form', 'cardActionForm');
handScroll.appendChild(endTurnForm);
const endTurnButton = new FakeElement('button', 'end-turn');
endTurnForm.appendChild(endTurnButton);

const fakeDocument = {
    documentElement: { contains: () => true },
    querySelector(selector) { return body.querySelector(selector); },
    querySelectorAll(selector) { return body.querySelectorAll(selector); },
    getElementById(id) {
        for (const el of descendantsInOrder(body)) {
            if (el.id === id) return el;
        }
        return null;
    },
    createElement: (tag) => new FakeElement(tag),
    createElementNS: () => new FakeElement('svg'),
    addEventListener(event, handler) { (documentListeners[event] ??= []).push(handler); },
    removeEventListener(event, handler) {
        documentListeners[event] = (documentListeners[event] ?? []).filter((h) => h !== handler);
    },
    hidden: false,
    visibilityState: 'visible',
    body,
    activeElement: null,
};
const turnLimits = new FakeElement('div');
turnLimits.id = 'turnLimits';
turnLimits.dataset = {
    intCount: '2', spdCount: '0', tactics: '1',
    drawn: '0', played: '0', flipped: '0',
    focusedHandCard: '1',
    drawBlockedTitle: 'draw blocked',
    playBlockedTitle: 'play blocked',
    flipBlockedTitle: 'flip blocked',
};
fakeDocument.getElementById = (id) => {
    if (id === 'turnLimits') return turnLimits;
    return descendantsInOrder(body).find((el) => el.id === id) || null;
};
for (const el of [body, playerScreen, playerBoard, endTurnForm, endTurnButton]) {
    el.focus = () => { fakeDocument.activeElement = el; };
}

global.document = fakeDocument;
const holdTimers = [];
let nextTimerId = 1;
global.window = {
    addEventListener() {},
    removeEventListener() {},
    cardDragDrop: null,
    location: { pathname: '/MMM/game/1/board/1/' },
    setTimeout(callback) {
        const id = nextTimerId++;
        holdTimers.push({ id, callback });
        return id;
    },
    clearTimeout(id) {
        const index = holdTimers.findIndex((task) => task.id === id);
        if (index !== -1) holdTimers.splice(index, 1);
    },
};
global.CSS = { escape: (value) => String(value) };
global.Element = function Element() {};
global.MutationObserver = function () { this.observe = () => {}; this.disconnect = () => {}; };

const endTurnSubmits = { count: 0 };
endTurnButton.click = () => { endTurnSubmits.count += 1; };

eval(__DRAG_JS__);
(documentListeners['DOMContentLoaded'] || []).forEach((entry) => entry());
const system = global.window.cardDragDrop;
if (!system) throw new Error('cardDragDrop not instantiated');

const keyboardHandlers = documentListeners['keydown'] ?? [];
const keyupHandlers = documentListeners['keyup'] ?? [];
const pressKey = (key, options = {}) => {
    let prevented = false;
    const event = {
        key,
        repeat: options.repeat ?? false,
        target: options.target ?? fakeDocument.activeElement,
        ctrlKey: false,
        altKey: false,
        metaKey: false,
        shiftKey: false,
        preventDefault() { prevented = true; },
    };
    keyboardHandlers.forEach((entry) => entry(event));
    return prevented;
};
const releaseKey = (key, options = {}) => {
    let prevented = false;
    const event = {
        key,
        repeat: false,
        target: options.target ?? fakeDocument.activeElement,
        preventDefault() { prevented = true; },
    };
    keyupHandlers.forEach((entry) => entry(event));
    return prevented;
};
const assert = (label, condition) => {
    if (!condition) throw new Error('FAILED: ' + label);
    console.log('ok: ' + label);
};
const holdLoading = () => endTurnButton.classList.contains('shortcut-hold-loading');
const submits = () => endTurnSubmits.count;
const queuedTimers = () => holdTimers.length;
const flushTimers = () => {
    for (const task of holdTimers.splice(0)) task.callback();
};

fakeDocument.activeElement = endTurnButton;

assert('Space hold starts like the e shortcut',
    pressKey(' ') && holdLoading() && endTurnButton.getAttribute('aria-busy') === 'true' &&
    submits() === 0 && queuedTimers() === 1);
assert('releasing Space before loading completes cancels without submitting',
    releaseKey(' ') && !holdLoading() && endTurnButton.getAttribute('aria-busy') === null &&
    queuedTimers() === 0 && submits() === 0);
flushTimers();
assert('the released Space hold stays silent', submits() === 0);

assert('Enter hold starts like the e shortcut', pressKey('Enter') && holdLoading() && submits() === 0);
assert('releasing Enter before loading completes cancels without submitting',
    releaseKey('Enter') && !holdLoading() && queuedTimers() === 0 && submits() === 0);

assert('the e shortcut still starts its hold', pressKey('e') && holdLoading() && submits() === 0);
assert('releasing e before loading completes cancels', releaseKey('e') && !holdLoading() && submits() === 0);

assert('Space hold submits once when it completes', pressKey(' ') && holdLoading());
flushTimers();
assert('the completed Space hold submitted exactly once', submits() === 1 && !holdLoading());
assert('releasing Space after the submit only resets the protected hold',
    releaseKey(' ') && queuedTimers() === 0 && submits() === 1);

assert('Enter hold completes and submits once too', pressKey('Enter') && holdLoading());
flushTimers();
assert('the completed Enter hold submitted exactly once', submits() === 2 && queuedTimers() === 0);
assert('releasing Enter resets the protected hold', releaseKey('Enter') && queuedTimers() === 0);

assert('repeating Space presses never schedule a second hold',
    pressKey(' ') && pressKey(' ', { repeat: true }) && queuedTimers() === 1);
releaseKey(' ');
assert('repeating Enter presses never schedule a second hold',
    pressKey('Enter', { repeat: true }) && queuedTimers() === 0);

assert('a plain Space keyup without a held activation stays unhandled (draw click stays native)',
    !releaseKey(' '));
assert('a plain Enter keyup without a held activation stays unhandled', !releaseKey('Enter'));

console.log('end turn release keys ok');
""".replace('__DRAG_JS__', repr(drag_js))

        self.assertIn('end turn release keys ok', _run_node_harness(
            harness, 'end-turn release-key hold rehearsal'))

    def test_hovered_and_focused_card_always_match_the_zoomed_card(self):
        """The zoom stage shows exactly the card the hover state points at.

        User story: with hover zoom enabled I sweep the pointer quickly over
        several cards and the zoomed stage always shows the same card that
        carries the hover highlight — frozen together through the cooldown,
        moved together by one event after it — never one card highlighted
        while another one is zoomed. My own trusted lane cards are part of
        that sweep: hovering one zoomes it like every other card on my
        board, untrusted lane cards unchanged. Tabbing keyboard focus onto
        a card zoomes it the same way, straight through the cooldown, and
        the zoomed copy in the middle of the screen never joins the tab
        order. Leaving the card, the screen or pressing Escape closes the
        stage as before.
        """
        zoom_js = _read_static_asset('cardZoom.js')
        hover_js = _read_static_asset('hoverCooldown.js')

        harness = FAKE_ELEMENT_DATASET_CORE + r"""
const documentListeners = {};
const body = new FakeElement('body');
const screen = new FakeElement('div', 'playerScreen playingCards rotateHand zoomCards');
body.appendChild(screen);
const deckHand = new FakeElement('div', 'deckHand handContainer');
screen.appendChild(deckHand);
const hand = new FakeElement('ul', 'hand hand-fan');
deckHand.appendChild(hand);
const endTurnButton = new FakeElement('button', 'end-turn');
deckHand.appendChild(endTurnButton);
const playerBoard = new FakeElement('li', 'playerBoard');
screen.appendChild(playerBoard);
const lane = new FakeElement('li', 'lane');
playerBoard.appendChild(lane);
const hologramRow = new FakeElement('ul', 'hologramRow');
lane.appendChild(hologramRow);
const hologram = new FakeElement('div', 'hologram');
hologramRow.appendChild(hologram);
const untrustedRow = new FakeElement('ul', 'cardRow');
untrustedRow.setAttribute('title', 'cards');
lane.appendChild(untrustedRow);
const untrustedLaneCard = new FakeElement('li', 'cardContainer');
untrustedLaneCard.offsetHeight = 90;
untrustedLaneCard.appendChild(new FakeElement('div', 'card smallCard'));
untrustedRow.appendChild(untrustedLaneCard);
const trustedRow = new FakeElement('ul', 'cardRow');
trustedRow.setAttribute('title', 'trustedCards');
lane.appendChild(trustedRow);
const trustedLaneCard = new FakeElement('li', 'cardContainer trustedCard');
trustedLaneCard.offsetHeight = 90;
trustedLaneCard.appendChild(new FakeElement('div', 'card smallCard'));
trustedRow.appendChild(trustedLaneCard);

const stripNotSegments = (part) => part.replace(/:not\([^)]*\)/g, ' ');
FakeElement.prototype.matches = function (selector) {
    return String(selector).split(',').some((part) => part.trim() &&
        matchChainFrom(this, tokenizeChain(stripNotSegments(part.trim()))));
};
FakeElement.prototype.querySelectorAll = function (selector) {
    const alternatives = String(selector).split(',').map(
        (part) => tokenizeChain(stripNotSegments(part.trim())),
    );
    return descendantsInOrder(this).filter((candidate) =>
        alternatives.some((tokens) => matchChainFrom(candidate, tokens)));
};

const zoomScaleValues = [];
const hoverTimers = [];
let nowMs = 1000;
Date.now = () => nowMs;
const fakeDocument = {
    querySelector(selector) { return body.querySelector(selector); },
    createElement(tag) {
        const element = new FakeElement(tag);
        element.style = {
            setProperty(name, value) {
                if (name === '--card-zoom-scale') zoomScaleValues.push(value);
            },
        };
        return element;
    },
    addEventListener(event, handler) { (documentListeners[event] ??= []).push(handler); },
    removeEventListener(event, handler) {
        documentListeners[event] = (documentListeners[event] ?? []).filter((h) => h !== handler);
    },
};
global.document = fakeDocument;
global.window = {
    cardHoverManager: null,
    cardZoomManager: null,
    innerWidth: 1280,
    innerHeight: 720,
    setTimeout(callback) { hoverTimers.push(callback); return hoverTimers.length; },
};

eval(__HOVER_JS__);
eval(__ZOOM_JS__);
(documentListeners['DOMContentLoaded'] || []).forEach((entry) => entry());

const assert = (label, condition) => {
    if (!condition) throw new Error('FAILED: ' + label);
    console.log('ok: ' + label);
};
const hoverManager = global.window.cardHoverManager;
const manager = global.window.cardZoomManager;
assert('the hover manager boots on the zoomCards screen', Boolean(hoverManager));
assert('the zoom manager boots on the zoomCards screen', Boolean(manager));
assert('the zoom stage rides the shared hover decision, not its own mouse listeners',
    !screen.eventHandlers['mouseover'] && !screen.eventHandlers['mouseout']);
assert('the zoom manager keeps no cooldown clock of its own', manager.startedAt === undefined);
assert('keyboard focus is wired into the same decision on zoom screens',
    Boolean(screen.eventHandlers['focusin']) && Boolean(screen.eventHandlers['focusout']));

const mouseMove = (target) => {
    screen.eventHandlers['mousemove'].forEach((entry) => entry({ target }));
};
const leaveScreen = () => {
    screen.eventHandlers['mouseleave'].forEach((entry) => entry());
};
const focusCard = (target, relatedTarget = null) => {
    screen.eventHandlers['focusin'].forEach((entry) => entry({ target, relatedTarget }));
};
const blurCard = (target, relatedTarget = null) => {
    screen.eventHandlers['focusout'].forEach((entry) => entry({ target, relatedTarget }));
};
const fireHoverTimers = () => {
    hoverTimers.splice(0).forEach((callback) => callback());
};
const pressEscape = () => {
    documentListeners['keydown'].forEach((entry) => entry({ key: 'Escape' }));
};
const zoomStage = () =>
    screen.children.find((child) => child.classes.has('cardZoomStage')) ?? null;

const card = new FakeElement('li', 'cardContainer');
card.offsetHeight = 90;
card.setAttribute('tabindex', '0');
const cardFace = new FakeElement('div', 'card smallCard');
card.appendChild(cardFace);
hand.appendChild(card);
const secondCard = new FakeElement('li', 'cardContainer');
secondCard.offsetHeight = 45;
secondCard.setAttribute('tabindex', '0');
const secondCardFace = new FakeElement('div', 'card smallCard');
secondCard.appendChild(secondCardFace);
hand.appendChild(secondCard);
const hiddenCard = new FakeElement('li', 'cardContainer faceDown');
hiddenCard.setAttribute('tabindex', '0');
hiddenCard.appendChild(new FakeElement('div', 'card back smallCard'));
hand.appendChild(hiddenCard);
const hologramCard = new FakeElement('li', 'cardContainer');
hologramCard.offsetHeight = 60;
hologramCard.setAttribute('tabindex', '0');
hologramCard.appendChild(new FakeElement('div', 'card smallCard'));
hologram.appendChild(hologramCard);

mouseMove(card);
const stage = zoomStage();
assert('hovering a card opens exactly one zoom stage on the board screen',
    stage !== null &&
    screen.children.filter((child) => child.classes.has('cardZoomStage')).length === 1);
assert('the stage shows a clone of the hovered card, not the board card itself',
    stage.children.length === 1 && stage.children[0] !== card &&
    stage.children[0].classes.has('cardContainer') && stage.children[0].children[0] !== cardFace);
assert('the clone lives inside the playingCards root so it keeps the card styling',
    stage.children[0].closest('.playingCards') === screen);
assert('the zoom size follows the smaller viewport side: 70% of 720 over a 90px card',
    zoomScaleValues.length === 1 && zoomScaleValues[0] === '5.6');
assert('the hovered board card is marked as the zoom source', card.classes.has('card-zoomed'));
assert('the hovered card and the zoomed card are the same card from the start',
    hoverManager.hoveredCard === card && manager.zoomedCard === card &&
    card.classes.has('card-hover'));
assert('the zoomed clone joins no tab order while the real card keeps its tabindex',
    !stage.children[0].hasAttribute('tabindex') && card.hasAttribute('tabindex'));

mouseMove(cardFace);
assert('a wiggle between the innards of the zoomed card keeps the zoom',
    zoomStage() === stage && zoomScaleValues.length === 1);

nowMs = 1100;
mouseMove(secondCard);
assert('a quick sweep onto another card inside the hover cooldown freezes hover and zoom on the same first card',
    zoomStage() === stage && zoomScaleValues.length === 1 &&
    hoverManager.hoveredCard === card && manager.zoomedCard === card &&
    card.classes.has('card-hover') && card.classes.has('card-zoomed') &&
    !secondCard.classes.has('card-hover') && !secondCard.classes.has('card-zoomed'));

nowMs = 1600;
mouseMove(secondCard);
const secondStage = zoomStage();
assert('after the cooldown one mousemove moves the highlight and the stage to the new card together',
    secondStage !== null && secondStage !== stage &&
    hoverManager.hoveredCard === secondCard && manager.zoomedCard === secondCard &&
    secondCard.classes.has('card-hover') && secondCard.classes.has('card-zoomed') &&
    !card.classes.has('card-hover') && !card.classes.has('card-zoomed'));
assert('the swap stages a fresh clone sized for the new card',
    zoomScaleValues.length === 2 && zoomScaleValues[1] === '11.2' &&
    secondStage.children[0].children[0] !== secondCardFace);

global.window.innerHeight = 360;
nowMs = 2100;
mouseMove(card);
assert('a viewport that shrinks to 360px tall shrinks the zoomed card with it',
    zoomScaleValues.length === 3 && zoomScaleValues[2] === '2.8' &&
    manager.zoomedCard === card);
global.window.innerHeight = 720;

nowMs = 2700;
mouseMove(endTurnButton);
assert('moving off every card releases the hover highlight and the zoom stage together',
    zoomStage() === null && hoverManager.hoveredCard === null && manager.zoomedCard === null &&
    !card.classes.has('card-hover') && !card.classes.has('card-zoomed'));

mouseMove(card);
nowMs = 2800;
leaveScreen();
assert('leaving the screen inside the cooldown keeps the stage until the cooldown runs out',
    zoomStage() !== null && hoverManager.hoveredCard === card &&
    card.classes.has('card-hover') && hoverTimers.length === 1);
nowMs = 3300;
fireHoverTimers();
assert('the deferred release closes the stage once the shared hover cooldown has expired',
    zoomStage() === null && !card.classes.has('card-hover') && !card.classes.has('card-zoomed'));

mouseMove(hiddenCard);
assert('a face down card carries the hover highlight but never opens a stage',
    zoomStage() === null && hiddenCard.classes.has('card-hover') &&
    !hiddenCard.classes.has('card-zoomed'));

nowMs = 3800;
mouseMove(card);
nowMs = 3900;
mouseMove(hiddenCard);
assert('moving onto a face down card inside the cooldown keeps the current zoom',
    zoomStage() !== null && manager.zoomedCard === card &&
    !hiddenCard.classes.has('card-hover'));
nowMs = 4400;
mouseMove(hiddenCard);
assert('moving onto a face down card after the cooldown releases the zoom',
    zoomStage() === null && !card.classes.has('card-zoomed') &&
    hiddenCard.classes.has('card-hover'));

nowMs = 4900;
mouseMove(card);
pressEscape();
assert('Escape releases the zoomed card while the hover highlight stays on it',
    zoomStage() === null && !card.classes.has('card-zoomed') &&
    hoverManager.hoveredCard === card && card.classes.has('card-hover'));
nowMs = 5400;
mouseMove(cardFace);
assert('the Escape dismissal sticks while the pointer rests on the same card',
    zoomStage() === null && hoverManager.hoveredCard === card);
mouseMove(secondCard);
assert('a different card after Escape reopens the stage',
    zoomStage() !== null && manager.zoomedCard === secondCard);

focusCard(card, secondCard);
assert('keyboard focus zoomes the focused card exactly like a hover, even inside the mouse cooldown',
    zoomStage() !== null && hoverManager.hoveredCard === card && manager.zoomedCard === card &&
    card.classes.has('card-hover') && card.classes.has('card-zoomed') &&
    !secondCard.classes.has('card-hover') && !secondCard.classes.has('card-zoomed'));
nowMs = 5450;
focusCard(secondCard, card);
assert('rapid tabbing moves the zoom with every focused card — focus never freezes behind the cooldown',
    manager.zoomedCard === secondCard && hoverManager.hoveredCard === secondCard);
focusCard(endTurnButton, secondCard);
assert('focus leaving every card releases the zoom together with the highlight',
    zoomStage() === null && hoverManager.hoveredCard === null &&
    !secondCard.classes.has('card-hover'));

focusCard(card, endTurnButton);
blurCard(card, endTurnButton);
assert('focus leaving the board clears both the highlight and the stage',
    zoomStage() === null && hoverManager.hoveredCard === null);

focusCard(card, null);
blurCard(card, secondCard);
focusCard(secondCard, card);
assert('focus handing over between cards keeps one stage on the newly focused card',
    zoomStage() !== null && manager.zoomedCard === secondCard &&
    hoverManager.hoveredCard === secondCard);
focusCard(hiddenCard, secondCard);
assert('a focused face down card never opens a stage, like hovering one',
    zoomStage() === null && hiddenCard.classes.has('card-hover') &&
    !hiddenCard.classes.has('card-zoomed'));

nowMs = 6000;
mouseMove(hologramCard);
assert('hovering a staged hologram zoomes its inner card while the highlight lands on the hologram',
    zoomStage() !== null && hoverManager.hoveredCard === hologram &&
    manager.zoomedCard === hologramCard && hologram.classes.has('card-hover') &&
    !hologramCard.classes.has('card-hover') &&
    zoomStage().children[0].tagName === 'LI' &&
    zoomScaleValues[zoomScaleValues.length - 1] === '8.4');
assert('the hologram zoom clone joins no tab order either',
    !zoomStage().children[0].hasAttribute('tabindex'));

focusCard(card, hologramCard);
assert('the mouse and the keyboard feed one shared active card',
    manager.zoomedCard === card && hoverManager.hoveredCard === card);
nowMs = 6600;
mouseMove(secondCard);
assert('whichever input moved last owns the zoom',
    manager.zoomedCard === secondCard && hoverManager.hoveredCard === secondCard &&
    secondCard.classes.has('card-hover') && secondCard.classes.has('card-zoomed'));
pressEscape();
assert('Escape releases the focus-driven zoom the same way as the hover-driven one',
    zoomStage() === null && !secondCard.classes.has('card-zoomed'));

nowMs = 7200;
mouseMove(trustedLaneCard);
assert('hovering one of my trusted lane cards zooms it like every other card on my board',
    zoomStage() !== null && hoverManager.hoveredCard === trustedLaneCard &&
    manager.zoomedCard === trustedLaneCard &&
    trustedLaneCard.classes.has('card-hover') && trustedLaneCard.classes.has('card-zoomed') &&
    zoomStage().children[0] !== trustedLaneCard &&
    zoomStage().children[0].classes.has('trustedCard') &&
    zoomScaleValues[zoomScaleValues.length - 1] === '5.6');
nowMs = 7800;
mouseMove(untrustedLaneCard);
assert('the zoom then moves on from the trusted card to an untrusted lane card unchanged',
    zoomStage() !== null && hoverManager.hoveredCard === untrustedLaneCard &&
    manager.zoomedCard === untrustedLaneCard &&
    untrustedLaneCard.classes.has('card-hover') && untrustedLaneCard.classes.has('card-zoomed') &&
    !trustedLaneCard.classes.has('card-hover') && !trustedLaneCard.classes.has('card-zoomed'));

console.log('hover and focus zoom stay one card ok');
""".replace('__HOVER_JS__', repr(hover_js)).replace('__ZOOM_JS__', repr(zoom_js))

        self.assertIn('hover and focus zoom stay one card ok', _run_node_harness(
            harness, 'hover and focus zoom one-card rehearsal'))

    def test_loading_phases_suppress_key_release_end_turn_submits(self):
        drag_js = _read_static_asset('cardDragDrop.js')
        loading_js = _read_static_asset('loadingAnimations.js')

        for board_phase in ('playerMoves', 'enemy', 'player'):
            harness = FAKE_ELEMENT_DATASET_CORE + r"""
const documentListeners = {};
const body = new FakeElement('body');
const playerScreen = new FakeElement('div', 'playerScreen');
body.appendChild(playerScreen);
const basicMat = new FakeElement('ul', 'basic-mat table');
playerScreen.appendChild(basicMat);
const playerBoard = new FakeElement('li', 'playerBoard');
basicMat.appendChild(playerBoard);
const deckHand = new FakeElement('div', 'deckHand handContainer');
basicMat.appendChild(deckHand);
const handScroll = new FakeElement('div', 'hand-scroll');
deckHand.appendChild(handScroll);
const endTurnForm = new FakeElement('form', 'cardActionForm');
handScroll.appendChild(endTurnForm);
const endTurnButton = new FakeElement('button', 'end-turn');
endTurnForm.appendChild(endTurnButton);

const phase = '__BOARD_PHASE__';
const turnPhaseEl = new FakeElement('div');
turnPhaseEl.setAttribute('id', 'turnPhase');
turnPhaseEl.setAttribute('data-phase', phase);
turnPhaseEl.dataset = { phase };
body.appendChild(turnPhaseEl);
const boardNext = new FakeElement('div');
boardNext.setAttribute('id', 'boardNext');
boardNext.setAttribute('data-next-url', '/MMM/game/1/board/1/');
body.appendChild(boardNext);

const fakeDocument = {
    documentElement: { contains: () => true },
    querySelector(selector) { return body.querySelector(selector); },
    querySelectorAll(selector) { return body.querySelectorAll(selector); },
    getElementsByClassName(className) {
        const names = String(className).split(/\s+/).filter(Boolean);
        return descendantsInOrder(body).filter((el) =>
            names.every((name) => el.classList && el.classList.contains(name)));
    },
    getElementById(id) {
        for (const el of descendantsInOrder(body)) {
            if (el.id === id) return el;
        }
        return null;
    },
    createElement: (tag) => new FakeElement(tag),
    createElementNS: () => new FakeElement('svg'),
    addEventListener(event, handler) { (documentListeners[event] ??= []).push(handler); },
    removeEventListener(event, handler) {
        documentListeners[event] = (documentListeners[event] ?? []).filter((h) => h !== handler);
    },
    hidden: false,
    visibilityState: 'visible',
    readyState: 'complete',
    body,
    activeElement: null,
};
for (const el of [body, playerScreen, playerBoard, deckHand, endTurnForm, endTurnButton]) {
    el.focus = () => { fakeDocument.activeElement = el; };
}

global.document = fakeDocument;
const loadingTimers = [];
global.window = {
    addEventListener() {},
    removeEventListener() {},
    cardDragDrop: null,
    loadingAnimations: null,
    location: { pathname: '/MMM/game/1/board/1/' },
    scrollTo() {},
    setTimeout(callback) { loadingTimers.push(callback); return loadingTimers.length; },
    clearTimeout() {},
};
global.CSS = { escape: (value) => String(value) };
global.Element = function Element() {};
global.MutationObserver = function () { this.observe = () => {}; this.disconnect = () => {}; };
global.requestAnimationFrame = (callback) => 1;

const endTurnSubmits = { count: 0 };
endTurnButton.click = () => { endTurnSubmits.count += 1; };

eval(__DRAG_JS__);
eval(__LOADING_JS__);
(documentListeners['DOMContentLoaded'] || []).forEach((entry) => entry());
const system = global.window.cardDragDrop;
if (!system) throw new Error('cardDragDrop not instantiated');
const loading = global.window.loadingAnimations;
if (!loading) throw new Error('loadingAnimations not instantiated');

const keyboardHandlers = documentListeners['keydown'] ?? [];
const keyupHandlers = documentListeners['keyup'] ?? [];
const pressKey = (key, options = {}) => {
    let prevented = false;
    const event = {
        key,
        repeat: options.repeat ?? false,
        target: options.target ?? fakeDocument.activeElement,
        ctrlKey: false,
        altKey: false,
        metaKey: false,
        shiftKey: false,
        preventDefault() { prevented = true; },
    };
    keyboardHandlers.forEach((entry) => entry(event));
    return prevented;
};
const releaseKey = (key, options = {}) => {
    let prevented = false;
    const event = {
        key,
        repeat: false,
        target: options.target ?? fakeDocument.activeElement,
        preventDefault() { prevented = true; },
    };
    keyupHandlers.forEach((entry) => entry(event));
    return prevented;
};
const assert = (label, condition) => {
    if (!condition) throw new Error('FAILED: ' + label);
    console.log('ok: ' + label);
};
const holdLoading = () => endTurnButton.classList.contains('shortcut-hold-loading');
const submits = () => endTurnSubmits.count;
const guard = loading._endTurnGuard;

fakeDocument.activeElement = endTurnButton;

if (phase === 'playerMoves' || phase === 'enemy') {
    assert(`the ${phase} phase keeps the loading end turn guard armed`, guard.active === true);
    assert(`Enter on the focused end turn is suppressed during ${phase}`,
        pressKey('Enter') && submits() === 0 && !holdLoading());
    assert(`repeating Enter during ${phase} stays suppressed`,
        pressKey('Enter', { repeat: true }) && submits() === 0);
    assert(`Space on the focused end turn is suppressed during ${phase}`,
        pressKey(' ') && submits() === 0 && !holdLoading());
    assert(`releasing Enter during ${phase} cannot end the turn`,
        releaseKey('Enter') && submits() === 0);
    assert(`releasing Space during ${phase} cannot end the turn`,
        releaseKey(' ') && submits() === 0);
    assert(`the non-activation e key release stays untouched during ${phase}`, !releaseKey('e'));
    assert(`Space elsewhere during ${phase} is not captured by the guard`,
        (fakeDocument.activeElement = deckHand, !pressKey(' ')));
    fakeDocument.activeElement = endTurnButton;
} else {
    assert('the plain player phase leaves the loading end turn guard off', guard.active === false);
    assert('Enter on the focused end turn starts the hold during the player phase',
        pressKey('Enter') && holdLoading() && submits() === 0);
    assert('releasing Enter before loading completes cancels the hold',
        releaseKey('Enter') && !holdLoading() && submits() === 0);
}

console.log('loading end turn guard ok');
""".replace('__BOARD_PHASE__', board_phase).replace('__DRAG_JS__', repr(drag_js)).replace(
                '__LOADING_JS__', repr(loading_js))

            self.assertIn('loading end turn guard ok', _run_node_harness(
                harness, f'loading end-turn guard ({board_phase})'))

    def test_trust_card_effect_flies_lane_cards_into_the_trusted_row(self):
        """The trust card-effect animates the transition like the other card
        moves: each newly trusted card departs its lane slot as an upright
        clone, the real card waits hidden in the lane's trusted row, and the
        reveal settles it there with its trust glow running one full pulse."""
        loading_js = _read_static_asset('loadingAnimations.js')

        timeline = [
            {
                "order": 0, "kind": "special-trigger",
                "banner": "Human holds and trusts up to 2 cards",
                "participantId": 1, "lane": 4, "affectedCards": [],
                "defeatedParticipantId": None, "fledParticipantId": None,
            },
            {
                "order": 0, "kind": "card-effect", "banner": "",
                "participantId": 1, "lane": 4,
                "affectedCards": [
                    {"cardId": 9, "sourceLane": 4, "sourceOrdinal": 1,
                     "destinationLane": 4, "destinationOrdinal": 1,
                     "flipFaceUp": False, "trust": True},
                    {"cardId": 10, "sourceLane": 4, "sourceOrdinal": 2,
                     "destinationLane": 4, "destinationOrdinal": 2,
                     "flipFaceUp": False, "trust": True},
                ],
                "defeatedParticipantId": None, "fledParticipantId": None,
            },
            {
                "order": 0, "kind": "shuffle-back", "banner": "",
                "participantId": 1, "lane": None,
                "affectedCards": [
                    {"cardId": 11, "sourceLane": 0, "sourceOrdinal": 1,
                     "destinationLane": -1, "destinationOrdinal": 0,
                     "flipFaceUp": False, "trust": False},
                ],
                "defeatedParticipantId": None, "fledParticipantId": None,
            },
        ]

        harness = FAKE_ELEMENT_DATASET_CORE + r"""
FakeElement.prototype.replaceChildren = function (...nodes) {
    this.children.splice(0, this.children.length);
    nodes.forEach((node) => this.appendChild(node));
};

let timerCounter = 0;
const pendingTimers = [];
const clock = { now: 0 };
const rafQueue = [];
const hrefAssignments = [];
let hrefValue = '';
global.performance = { now: () => clock.now };
global.requestAnimationFrame = (callback) => { rafQueue.push(callback); return rafQueue.length; };
global.window = {
    addEventListener() {}, removeEventListener() {},
    location: { pathname: '/MMM/game/1/board/2/' },
    setTimeout(callback, ms) {
        timerCounter += 1;
        pendingTimers.push({ id: timerCounter, at: clock.now + Math.max(0, ms || 0), callback });
        return timerCounter;
    },
    clearTimeout(id) {
        const index = pendingTimers.findIndex((task) => task.id === id);
        if (index !== -1) pendingTimers.splice(index, 1);
    },
    scrollTo() {},
};
Object.defineProperty(global.window.location, 'href', {
    get() { return hrefValue; },
    set(value) { hrefAssignments.push({ value, at: clock.now }); },
});
global.sessionStorage = { getItem: () => null, removeItem: () => {} };

const body = new FakeElement('body');
const playerScreen = new FakeElement('div', 'playerScreen playingCards rotateHand');
body.appendChild(playerScreen);
const matTable = new FakeElement('ul', 'basic-mat table');
playerScreen.appendChild(matTable);
const playerBoard = new FakeElement('li', 'playerBoard');
playerBoard.id = 'playerBoard';
playerBoard.dataset = { participantId: '1' };
matTable.appendChild(playerBoard);

const deckStack = new FakeElement('div', 'deck-stack own-deck-stack');
playerBoard.appendChild(deckStack);
const deckList = new FakeElement('ul', 'deck active-deck');
deckStack.appendChild(deckList);
const deckLi = new FakeElement('li');
deckList.appendChild(deckLi);
deckLi.appendChild(new FakeElement('div', 'card back'));

const lanesEl = new FakeElement('ul', 'lanes');
playerBoard.appendChild(lanesEl);
const resolveLane = new FakeElement('li', 'lane Resolve');
lanesEl.appendChild(resolveLane);
resolveLane.appendChild(new FakeElement('ul', 'hologramRow'));
const cardsRow = new FakeElement('ul', 'cardRow');
cardsRow.setAttribute('title', 'cards');
resolveLane.appendChild(cardsRow);
resolveLane.appendChild(new FakeElement('p', 'debug-overlay'));
const trustedRow = new FakeElement('ul', 'cardRow');
trustedRow.setAttribute('title', 'trustedCards');
resolveLane.appendChild(trustedRow);

const trustCardA = new FakeElement('li', 'cardContainer');
trustCardA.setAttribute('data-card-id', '9');
trustCardA.setAttribute('data-source-lane', '4');
trustCardA.setAttribute('data-source-ordinal', '1');
cardsRow.appendChild(trustCardA);
trustCardA.appendChild(new FakeElement('div', 'card smallCard'));
const trustCardB = new FakeElement('li', 'cardContainer');
trustCardB.setAttribute('data-card-id', '10');
trustCardB.setAttribute('data-source-lane', '4');
trustCardB.setAttribute('data-source-ordinal', '2');
cardsRow.appendChild(trustCardB);
trustCardB.appendChild(new FakeElement('div', 'card smallCard'));

const deckHand = new FakeElement('div', 'deckHand handContainer');
matTable.appendChild(deckHand);
deckHand.scrollIntoView = () => {};
const handScroll = new FakeElement('div', 'hand-scroll');
deckHand.appendChild(handScroll);
const handFan = new FakeElement('ul', 'hand hand-fan');
handFan.setAttribute('data-fan-index', '0');
handScroll.appendChild(handFan);
const drawnCard = new FakeElement('li', 'cardContainer loading');
drawnCard.setAttribute('data-card-id', '11');
drawnCard.setAttribute('data-source-lane', '-1');
drawnCard.setAttribute('data-source-ordinal', '0');
handFan.appendChild(drawnCard);
drawnCard.appendChild(new FakeElement('div', 'card smallCard'));
const endTurnForm = new FakeElement('form', 'cardActionForm');
handScroll.appendChild(endTurnForm);
endTurnForm.appendChild(new FakeElement('button', 'end-turn'));

const turnPhaseEl = new FakeElement('div');
turnPhaseEl.setAttribute('id', 'turnPhase');
turnPhaseEl.setAttribute('data-phase', 'playerMoves');
turnPhaseEl.dataset = { phase: 'playerMoves' };
body.appendChild(turnPhaseEl);
const boardNext = new FakeElement('div');
boardNext.setAttribute('id', 'boardNext');
boardNext.dataset = { nextUrl: '/MMM/game/1/board/2/' };
body.appendChild(boardNext);
const timelineScript = new FakeElement('script');
timelineScript.setAttribute('id', 'timelineSteps');
timelineScript.textContent = __TIMELINE_JSON__;
body.appendChild(timelineScript);

const documentListeners = {};
const fakeDocument = {
    documentElement: { contains: () => true },
    querySelector(selector) { return body.querySelector(selector); },
    querySelectorAll(selector) { return body.querySelectorAll(selector); },
    getElementsByClassName(className) {
        const names = String(className).split(/\s+/).filter(Boolean);
        const stack = [...body.children];
        const out = [];
        while (stack.length) {
            const node = stack.shift();
            out.push(node);
            stack.unshift(...node.children);
        }
        return out.filter((el) => names.every((name) => el.classList && el.classList.contains(name)));
    },
    getElementById(id) {
        const stack = [...body.children];
        while (stack.length) {
            const node = stack.shift();
            if (node.id === id) return node;
            stack.unshift(...node.children);
        }
        return null;
    },
    createElement: (tag) => new FakeElement(tag),
    addEventListener(event, handler) { (documentListeners[event] ??= []).push(handler); },
    removeEventListener(event, handler) {
        documentListeners[event] = (documentListeners[event] ?? []).filter((h) => h !== handler);
    },
    hidden: false,
    visibilityState: 'visible',
    readyState: 'complete',
    body,
    activeElement: null,
};
global.document = fakeDocument;
global.CSS = { escape: (value) => String(value) };

const classLog = [];
const watchClassList = (element, label) => {
    const original = element.classList;
    element.classList = {
        add: (...names) => { names.forEach((n) => classLog.push([label, 'add', n, clock.now])); original.add(...names); },
        remove: (...names) => { names.forEach((n) => classLog.push([label, 'remove', n, clock.now])); original.remove(...names); },
        contains: (name) => original.contains(name),
        toggle: (name) => original.toggle(name),
    };
};
watchClassList(trustCardA, 'card 9');
watchClassList(trustCardB, 'card 10');

const clonesLandedInCardsRow = [];
const recordCloneInsert = (inserter) => function (node, reference) {
    if (node.classList && node.classList.contains('duplicate')) {
        clonesLandedInCardsRow.push(node);
    }
    return inserter(node, reference);
};
const originalInsertBefore = cardsRow.insertBefore.bind(cardsRow);
const originalAppendChild = cardsRow.appendChild.bind(cardsRow);
cardsRow.insertBefore = recordCloneInsert(originalInsertBefore);
cardsRow.appendChild = recordCloneInsert(originalAppendChild);

const flushRaf = () => { while (rafQueue.length) rafQueue.shift()(); };
const advance = (ms) => {
    const target = clock.now + ms;
    for (;;) {
        flushRaf();
        pendingTimers.sort((a, b) => a.at - b.at || a.id - b.id);
        const next = pendingTimers[0];
        if (!next || next.at > target) { clock.now = target; return; }
        clock.now = next.at;
        pendingTimers.shift();
        next.callback();
    }
};

eval(__LOADING_JS__);
(documentListeners['DOMContentLoaded'] || []).forEach((handler) => handler());
if (!global.window.loadingAnimations) throw new Error('loadingAnimations not instantiated');

advance(12000);

const assert = (label, condition) => {
    if (!condition) throw new Error('FAILED: ' + label);
    console.log('ok: ' + label);
};

for (const [label, card] of [['card 9', trustCardA], ['card 10', trustCardB]]) {
    const events = classLog.filter((entry) => entry[0] === label);
    assert(`${label} lands in the lane's trusted row`, card.parentNode === trustedRow);
    assert(`${label} arrives revealed as a trusted card`,
        card.classList.contains('trustedCard') && !card.classList.contains('loading'));
    assert(`${label} hid while its clone flew`,
        events.some((entry) => entry[1] === 'add' && entry[2] === 'loading'));
    const glowAddedAt = events.find((entry) => entry[1] === 'add' && entry[2] === 'trust-glow');
    const glowRemovedAt = events.find((entry) => entry[1] === 'remove' && entry[2] === 'trust-glow');
    assert(`${label} settles with the trust glow`, Boolean(glowAddedAt));
    assert(`${label} glow runs its full pulse`,
        Boolean(glowRemovedAt)
        && Math.round(glowRemovedAt[3] - glowAddedAt[3]) >= 1500);
    const flight = clonesLandedInCardsRow.find(
        (clone) => clone.getAttribute('data-card-id') === card.getAttribute('data-card-id')
    );
    assert(`${label} departs its lane slot as a clone`, Boolean(flight));
    assert(`${label} clone flies rotated into the trusted presentation`,
        flight.classList.contains('trust-flight') && flight.classList.contains('to-original'));
    assert(`${label} clone gives way to the trusted card`, flight.removed);
    assert(`${label} clone stays upright at its source`,
        !flight.classList.contains('faceDown') && !flight.classList.contains('flipFaceUp'));
}

assert('the sequence finishes by reloading the board', hrefAssignments.length > 0);

console.log('trust flight into the trusted row ok');
""".replace('__TIMELINE_JSON__', repr(json.dumps(timeline))).replace(
            '__LOADING_JS__', repr(loading_js)
        )

        self.assertIn('trust flight into the trusted row ok', _run_node_harness(
            harness, 'trust card-effect flight'))

    def test_viewport_fit_stages_zoom_compact_and_collapse_the_enemy_board(self):
        stacking_js = _read_static_asset('laneStacking.js')

        harness = r"""
const matchPart = (el, part) => {
    if (!el || !el.tagName) return false;
    const tagMatch = part.match(/^[a-zA-Z][\w-]*/);
    if (tagMatch && el.tagName.toLowerCase() !== tagMatch[0].toLowerCase()) return false;
    const idMatch = part.match(/#([\w-]+)/);
    if (idMatch && (el.id || '') !== idMatch[1]) return false;
    for (const cls of part.match(/\.([\w-]+)/g) || []) {
        if (!el.classList || !el.classList.contains(cls.slice(1))) return false;
    }
    const attrRe = /\[([\w-]+)(?:="([^"]*)")?\]/g;
    let match;
    while ((match = attrRe.exec(part))) {
        const value = el.getAttribute ? el.getAttribute(match[1]) : null;
        if (match[2] === undefined) {
            if (value === null) return false;
        } else if (String(value) !== match[2]) return false;
    }
    const notRe = /:not\(\.([\w-]+)\)/g;
    while ((match = notRe.exec(part))) {
        if (el.classList && el.classList.contains(match[1])) return false;
    }
    if (part.replace(/:not\([^)]*\)/g, '').includes(':')) return false;
    return true;
};
const matchChainFrom = (el, tokens) => {
    const last = tokens[tokens.length - 1];
    if (!matchPart(el, last.part)) return false;
    if (tokens.length === 1) return true;
    const rest = tokens.slice(0, -1);
    if (last.combinator === '>') {
        return Boolean(el.parentNode) && matchChainFrom(el.parentNode, rest);
    }
    let node = el.parentNode;
    while (node) {
        if (matchChainFrom(node, rest)) return true;
        node = node.parentNode;
    }
    return false;
};
const tokenizeChain = (chain) => {
    const tokens = [];
    const re = /(\s*>\s*|\s+)?([^>\s]+)/g;
    let match;
    while ((match = re.exec(chain)) !== null) {
        let combinator = null;
        if (match[1] && match[1].includes('>')) combinator = '>';
        else if (match[1] && match[1].trim() !== '') combinator = ' ';
        tokens.push({ part: match[2], combinator });
    }
    if (tokens.length > 0 && tokens[0].part === ':scope') {
        const [head, ...rest] = tokens;
        rest[0].combinator = '>';
        return rest;
    }
    return tokens;
};
const descendantsInOrder = (root) => {
    const result = [];
    const stack = [...root.children];
    while (stack.length) {
        const node = stack.shift();
        result.push(node);
        stack.unshift(...node.children);
    }
    return result;
};

class FakeElement {
    constructor(tag, className = '') {
        this.tagName = String(tag).toUpperCase();
        this.classes = new Set(String(className).split(/\s+/).filter(Boolean));
        this.attributes = new Map();
        this.dataset = {};
        this.children = [];
        this.parentNode = null;
        this.id = '';
        this.title = '';
        this.clientWidth = 100;
        this.eventHandlers = {};
        const self = this;
        this.classList = {
            add: (...names) => names.forEach((name) => this.classes.add(name)),
            remove: (...names) => names.forEach((name) => this.classes.delete(name)),
            contains: (name) => this.classes.has(name),
        };
        this.style = {
            setProperty: () => {},
            getPropertyValue: () => '',
            getPropertyPriority: () => '',
            removeProperty: () => {},
        };
        this.getBoundingClientRect = () => ({
            left: 0,
            top: 0,
            width: 100,
            height: fakeLayout.heightOf(self),
        });
    }
    get className() { return [...this.classes].join(' '); }
    set className(value) {
        this.classes = new Set(String(value).split(/\s+/).filter(Boolean));
    }
    get offsetWidth() { return 60; }
    matches(selector) {
        return String(selector).split(',').some((part) => part.trim() &&
            matchChainFrom(this, tokenizeChain(part.trim())));
    }
    closest(selector) {
        let node = this;
        while (node) {
            if (node.matches(selector)) return node;
            node = node.parentNode;
        }
        return null;
    }
    querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; }
    querySelectorAll(selector) {
        const alternatives = String(selector).split(',').map((part) => tokenizeChain(part.trim()));
        return descendantsInOrder(this).filter((candidate) =>
            alternatives.some((tokens) => matchChainFrom(candidate, tokens)));
    }
    appendChild(child) {
        if (child.parentNode) {
            const index = child.parentNode.children.indexOf(child);
            if (index !== -1) child.parentNode.children.splice(index, 1);
        }
        this.children.push(child);
        child.parentNode = this;
        return child;
    }
    insertBefore(newNode, reference) {
        if (newNode.parentNode) {
            const index = newNode.parentNode.children.indexOf(newNode);
            if (index !== -1) newNode.parentNode.children.splice(index, 1);
        }
        let index = reference ? this.children.indexOf(reference) : this.children.length;
        if (index === -1) index = this.children.length;
        this.children.splice(index, 0, newNode);
        newNode.parentNode = this;
        return newNode;
    }
    setAttribute(name, value) {
        this.attributes.set(name, String(value));
        if (name === 'id') this.id = String(value);
        if (name === 'title') this.title = String(value);
        if (/^[a-zA-Z][\w-]*$/.test(name)) this[name] = String(value);
    }
    getAttribute(name) { return this.attributes.has(name) ? this.attributes.get(name) : null; }
    removeAttribute(name) { this.attributes.delete(name); }
    addEventListener(name, handler) { (this.eventHandlers[name] ??= []).push(handler); }
    removeEventListener(name, handler) {
        this.eventHandlers[name] = (this.eventHandlers[name] ?? []).filter((h) => h !== handler);
    }
}

const fakeLayout = {
    viewport: 900,
    zoneHeights: new Map(),
    compactShrink: new Map(),
    heightOf(element) {
        const stored = this.zoneHeights.get(element) ?? 0;
        if (stored === 0) return 0;
        if (element.classList.contains('enemy-board-fit-compact')) {
            return this.compactShrink.get(element) ?? stored;
        }
        return stored;
    },
};

const documentListeners = {};
const windowListeners = {};
const body = new FakeElement('body');
const playerScreen = new FakeElement('div', 'playerScreen');
body.appendChild(playerScreen);
const playersHeader = new FakeElement('div', 'players');
playerScreen.appendChild(playersHeader);
const enemyZone = new FakeElement('ul', 'enemyBoards basic-mat table');
playerScreen.appendChild(enemyZone);
const enemyBoard = new FakeElement('li', 'enemyBoard');
enemyZone.appendChild(enemyBoard);
enemyBoard.appendChild(new FakeElement('h2'));
const enemyDeckHand = new FakeElement('div', 'enemyDeckHand');
enemyBoard.appendChild(enemyDeckHand);
const enemyLanes = new FakeElement('ul', 'lanes');
enemyBoard.appendChild(enemyLanes);
const enemyLane = new FakeElement('li', 'lane Intelligence');
enemyLane.clientWidth = 30;
enemyLanes.appendChild(enemyLane);
const enemyCardRow = new FakeElement('ul', 'cardRow');
enemyCardRow.setAttribute('title', 'cards');
enemyLane.appendChild(enemyCardRow);
for (let index = 0; index < 3; index++) {
    enemyCardRow.appendChild(new FakeElement('li', 'cardContainer'));
}
const playerMat = new FakeElement('ul', 'basic-mat table');
playerScreen.appendChild(playerMat);
const playerBoard = new FakeElement('li', 'playerBoard');
playerMat.appendChild(playerBoard);
const playerLanes = new FakeElement('ul', 'lanes');
playerBoard.appendChild(playerLanes);
const playerLane = new FakeElement('li', 'lane Resolve');
playerLane.clientWidth = 30;
playerLanes.appendChild(playerLane);
const playerCardRow = new FakeElement('ul', 'cardRow');
playerCardRow.setAttribute('title', 'cards');
playerLane.appendChild(playerCardRow);
for (let index = 0; index < 3; index++) {
    playerCardRow.appendChild(new FakeElement('li', 'cardContainer'));
}
const deckHand = new FakeElement('div', 'deckHand');
playerScreen.appendChild(deckHand);

fakeLayout.zoneHeights.set(playersHeader, 120);
fakeLayout.zoneHeights.set(enemyZone, 200);
fakeLayout.compactShrink.set(enemyZone, 140);
fakeLayout.zoneHeights.set(playerBoard, 250);
fakeLayout.zoneHeights.set(deckHand, 150);

const fakeDocument = {
    createElement: (tag) => new FakeElement(tag),
    documentElement: { contains: () => true, clientHeight: 900 },
    querySelector(selector) { return body.querySelector(selector); },
    querySelectorAll(selector) { return body.querySelectorAll(selector); },
    getComputedStyle: () => ({ fontSize: '10px' }),
    addEventListener(event, handler) { (documentListeners[event] ??= []).push(handler); },
    removeEventListener(event, handler) {
        documentListeners[event] = (documentListeners[event] ?? []).filter((h) => h !== handler);
    },
    readyState: 'complete',
    body,
    hidden: false,
    visibilityState: 'visible',
    activeElement: null,
};

global.document = fakeDocument;
global.getComputedStyle = fakeDocument.getComputedStyle;
const pendingTimers = [];
let nextTimerId = 1;
global.window = {
    addEventListener(event, handler) { (windowListeners[event] ??= []).push(handler); },
    removeEventListener() {},
    innerHeight: 900,
    laneCardStacking: null,
    boardViewportFit: null,
};
global.setTimeout = (callback) => {
    pendingTimers.push({ id: nextTimerId, callback });
    return nextTimerId++;
};
global.clearTimeout = (id) => {
    const index = pendingTimers.findIndex((task) => task.id === id);
    if (index !== -1) pendingTimers.splice(index, 1);
};

eval(__STACKING_JS__);
(documentListeners['DOMContentLoaded'] || []).forEach((entry) => entry());
const stacking = global.window.laneCardStacking;
const fit = global.window.boardViewportFit;
if (!stacking || !fit) throw new Error('lane stacking or viewport fit not instantiated');

const assert = (label, condition) => {
    if (!condition) throw new Error('FAILED: ' + label);
    console.log('ok: ' + label);
};
const flushTimers = () => {
    for (const task of pendingTimers.splice(0)) task.callback();
};
const applyResize = () => {
    for (const handler of windowListeners['resize'] ?? []) handler();
    flushTimers();
};
const setViewport = (height) => {
    fakeLayout.viewport = height;
    global.window.innerHeight = height;
    global.document.documentElement.clientHeight = height;
};
const enemyCollapsed = () => enemyBoard.classList.contains('enemy-board-fit-hidden');
const compactActive = () => enemyZone.classList.contains('enemy-board-fit-compact');
const splitRows = (row) => row.parentNode.querySelectorAll('ul.cardRow.overflow-row').length;

assert('both boards overflow-row split through the shared reflow',
    splitRows(enemyCardRow) === 2 && splitRows(playerCardRow) === 2);
assert('a roomy viewport keeps the enemy board fully rendered',
    !enemyCollapsed() && !compactActive());

flushTimers();
assert('loading settle rechecks the fit without new stages',
    !enemyCollapsed() && !compactActive());

setViewport(900);
applyResize();
assert('a very long board stays untouched above the compact threshold',
    !enemyCollapsed() && !compactActive());

setViewport(760);
applyResize();
assert('the confident fit keeps every enemy board at the first compact stage',
    !enemyCollapsed() && !compactActive());

setViewport(700);
applyResize();
assert('zooming changes the enemy board by compacting it while the player stays intact',
    compactActive() && !enemyCollapsed());
assert('the player board never receives a compact or hidden fit class',
    !playerBoard.classList.contains('enemy-board-fit-compact') &&
    !playerBoard.classList.contains('enemy-board-fit-hidden'));

setViewport(560);
applyResize();
assert('when the compact board still overlaps the player zone it collapses completely',
    enemyCollapsed() && !compactActive());
assert('the collapsed enemy zone keeps its list while each board hides fully',
    enemyZone.children.length === 1 && enemyZone.children[0] === enemyBoard &&
    enemyBoard.parentNode === enemyZone);

assert('re-applying the fit gives the same overlap decision', (fit.apply(), enemyCollapsed()));

setViewport(900);
applyResize();
assert('zooming back out restores the complete enemy board',
    !enemyCollapsed() && !compactActive());

console.log('board viewport fit ok');
""".replace('__STACKING_JS__', repr(stacking_js))

        self.assertIn('board viewport fit ok', _run_node_harness(
            harness, 'board viewport fit rehearsal'))


class BoardViewportShortcutEndToEndTests(BattleBoardFixture):
    """End turn across loading phases keeps the deferred bot flow reachable and shipped."""

    def test_board_page_ships_the_full_frontend_asset_set(self):
        """The board page references every frontend module it depends on, and
        every asset it references actually exists in static storage."""
        self.client.post(reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id]))
        response = self.client.get(reverse("MMM:viewBoard", args=[self.game.id, self.human.id]))
        self.assertEqual(response.status_code, 200)

        html = response.content.decode()
        scripts = re.findall(r'<script[^>]*src="[^"]*?/static/([a-zA-Z0-9._-]+)"', html)
        links = re.findall(r'<link[^>]*href="[^"]*?/static/([a-zA-Z0-9._-]+)"', html)
        referenced_assets = sorted(set(scripts + links))
        missing = [name for name in referenced_assets if finders.find(name) is None]
        self.assertEqual(missing, [], f"Board references missing static assets: {missing}")

        for asset in (
            'cardDragDrop.js',
            'cardDragDrop.css',
            'loadingAnimations.js',
            'laneStacking.js',
            'boardScroll.js',
            'hoverCooldown.js',
            'cardZoom.js',
            'cardZoom.css',
        ):
            self.assertIn(asset, referenced_assets)

        self.assertRegex(
            html,
            r'<li class="playerBoard[^"]*"[^>]*\bid="playerBoard"',
            "the rendered player board must carry the id the scroll script targets",
        )

    def test_end_turn_release_flow_keeps_deferred_bot_once_and_reachable_button(self):
        confirm_url = reverse("MMM:confirmChallenge", args=[self.game.id, self.human.id])
        end_turn_url = reverse("MMM:boardAction", args=[self.game.id, self.human.id])
        board_url = reverse("MMM:viewBoard", args=[self.game.id, self.human.id])

        self.client.post(confirm_url)
        response = self.client.get(board_url)
        plain_content = response.content.decode()
        self.assertNotIn('id="turnPhase"', plain_content)
        self.assertContains(response, 'class="end-turn"')
        self.assertRegex(plain_content, r'<button[^>]*class="end-turn"[^>]*autofocus')

        response = self.client.post(end_turn_url, {"action": "end_turn"})
        self.assertEqual(response.status_code, 200)
        moved_content = response.content.decode()
        self.assertNotContains(response, "Action error")
        self.assertIn('data-phase="playerMoves"', moved_content)
        self.assertContains(response, 'class="end-turn"')

        self.game.refresh_from_db()
        bot_lane_before = GameCard.objects.filter(
            game_id=self.game.id,
            user_id=self.bot_participant.id,
            state__lane__gt=0,
        ).count()

        response = self.client.get(board_url)
        enemy_content = response.content.decode()
        self.assertIn('data-phase="enemy"', enemy_content)
        self.assertNotRegex(
            enemy_content,
            r'<button[^>]*class="end-turn"[^>]*autofocus',
        )

        response = self.client.get(board_url)
        player_content = response.content.decode()
        self.assertIn('data-phase="player"', player_content)
        self.assertRegex(player_content, r'<button[^>]*class="end-turn"[^>]*autofocus')

        self.game.refresh_from_db()
        self.assertEqual(self.game.roundNumber, 2)
        bot_lane_after = GameCard.objects.filter(
            game_id=self.game.id,
            user_id=self.bot_participant.id,
            state__lane__gt=0,
        ).count()
        self.assertGreater(bot_lane_after, bot_lane_before)

        settled_content = self.client.get(board_url).content.decode()
        self.assertNotIn('id="turnPhase"', settled_content)
        self.assertRegex(settled_content, r'<button[^>]*class="end-turn"[^>]*autofocus')
        self.assertEqual(Game.objects.get(pk=self.game.id).roundNumber, 2)


class SettingsDeploymentEnvironmentTests(TestCase):
    """mysite settings take their deployment values from MMM_* environment
    variables and keep the local development defaults when those are unset."""

    deployment_environment = {
        "MMM_SECRET_KEY": "settings-test-secret-key",
        "MMM_DEBUG": "false",
        "MMM_ALLOWED_HOSTS": "pr-12.paintedpillars.com,127.0.0.1,localhost",
        "MMM_CSRF_TRUSTED_ORIGINS": "https://pr-12.paintedpillars.com",
        "MMM_SECURE_COOKIES": "true",
        "MMM_DB_PATH": "/tmp/opencode/settings-tests-pr-12.sqlite3",
        "MMM_GOOGLE_CLIENT_ID": "settings-test-google-client-id",
        "MMM_GOOGLE_CLIENT_SECRET": "settings-test-google-client-secret",
        "MMM_ADMIN_EMAIL": "bandadmin@example.com",
        "MMM_ACCOUNT_HTTP_PROTOCOL": "http",
    }
    development_secret_key = 'django-insecure-+40#iiit+*fsij6s#-+8r)#==w-y$@daw)jf%a&dcanwfwj&ly'

    def reload_settings(self, environment):
        with mock.patch.dict(os.environ, environment, clear=True):
            return importlib.reload(mysite.settings)

    def test_deployment_values_come_from_the_environment(self):
        settings_module = self.reload_settings(self.deployment_environment)

        self.assertEqual(settings_module.SECRET_KEY, "settings-test-secret-key")
        self.assertFalse(settings_module.DEBUG)
        self.assertEqual(settings_module.ALLOWED_HOSTS, [
            "pr-12.paintedpillars.com", "127.0.0.1", "localhost",
        ])
        self.assertEqual(settings_module.CSRF_TRUSTED_ORIGINS, [
            "https://pr-12.paintedpillars.com",
        ])
        self.assertTrue(settings_module.SESSION_COOKIE_SECURE)
        self.assertTrue(settings_module.CSRF_COOKIE_SECURE)
        self.assertEqual(
            Path(settings_module.DATABASES["default"]["NAME"]).as_posix(),
            "/tmp/opencode/settings-tests-pr-12.sqlite3",
        )
        self.assertFalse(hasattr(settings_module, "SESSION_COOKIE_DOMAIN"))
        google_app = settings_module.SOCIALACCOUNT_PROVIDERS["google"]["APP"]
        self.assertEqual(google_app["client_id"], "settings-test-google-client-id")
        self.assertEqual(google_app["secret"], "settings-test-google-client-secret")
        self.assertEqual(settings_module.ADMIN_EMAIL, "bandadmin@example.com")
        self.assertEqual(settings_module.ACCOUNT_DEFAULT_HTTP_PROTOCOL, "http")

    def test_local_development_defaults_without_environment(self):
        settings_module = self.reload_settings({})

        self.assertEqual(settings_module.SECRET_KEY, self.development_secret_key)
        self.assertTrue(settings_module.DEBUG)
        self.assertEqual(settings_module.ALLOWED_HOSTS, [])
        self.assertEqual(settings_module.CSRF_TRUSTED_ORIGINS, [])
        self.assertFalse(settings_module.SESSION_COOKIE_SECURE)
        self.assertFalse(settings_module.CSRF_COOKIE_SECURE)
        self.assertEqual(
            settings_module.DATABASES["default"]["NAME"],
            settings_module.BASE_DIR / "db.sqlite3",
        )
        self.assertFalse(hasattr(settings_module, "SESSION_COOKIE_DOMAIN"))
        google_app = settings_module.SOCIALACCOUNT_PROVIDERS["google"]["APP"]
        self.assertEqual(google_app["client_id"], "")
        self.assertEqual(google_app["secret"], "")
        self.assertEqual(settings_module.ADMIN_EMAIL, "paintedpillars@gmail.com")
        self.assertEqual(settings_module.ACCOUNT_DEFAULT_HTTP_PROTOCOL, "https")

    def test_empty_environment_values_fall_back_to_the_defaults(self):
        settings_module = self.reload_settings(
            {name: "" for name in self.deployment_environment}
        )

        self.assertEqual(settings_module.SECRET_KEY, self.development_secret_key)
        self.assertTrue(settings_module.DEBUG)
        self.assertEqual(settings_module.ALLOWED_HOSTS, [])
        self.assertEqual(
            settings_module.DATABASES["default"]["NAME"],
            settings_module.BASE_DIR / "db.sqlite3",
        )
        google_app = settings_module.SOCIALACCOUNT_PROVIDERS["google"]["APP"]
        self.assertEqual(google_app["client_id"], "")
        self.assertEqual(settings_module.ADMIN_EMAIL, "paintedpillars@gmail.com")
        self.assertEqual(settings_module.ACCOUNT_DEFAULT_HTTP_PROTOCOL, "https")

    def tearDown(self):
        self.reload_settings({})


class SessionCookieHostScopeTests(TestCase):
    """Session cookies stay host-only, so a PR environment never shares a
    cookie scope with production or with another PR environment."""

    def test_title_page_sets_a_host_only_session_cookie(self):
        self.assertIsNone(settings.SESSION_COOKIE_DOMAIN)

        response = self.client.get(reverse("MMM:titlePage"))

        session_cookie = response.cookies[settings.SESSION_COOKIE_NAME]
        self.assertEqual(session_cookie["domain"], "")
        self.assertTrue(session_cookie.value)


class _DashboardCandidateLists(HTMLParser):
    """Walks the rendered dashboard and records, for every candidate file
    block, the candidates.md path it edits, the section it renders in,
    whether it renders outside every file disclosure, and whether it
    carries a reorder list — so the priority lists are asserted as
    rendered structure: always visible, in their own top-level section.
    For every reorder form it also records the file path from its hidden
    input and the candidates in document order with their
    data-candidate-index — so the priority order each candidates.md
    renders is asserted as rendered structure too."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = {}
        self.lists = {}
        self._details_depth = 0
        self._section_id = None
        self._in_candidate_form = False
        self._path = None
        self._index = None
        self._title_chars = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == 'section':
            self._section_id = attributes.get('id')
        elif tag == 'details':
            self._details_depth += 1
        elif tag == 'div' and 'dashboardCandidateFile' in (attributes.get('class') or '').split():
            self.blocks[attributes.get('data-path')] = {
                'section': self._section_id,
                'visible': self._details_depth == 0,
                'hasList': False,
            }
        elif tag == 'form':
            self._in_candidate_form = 'dashboardCandidateForm' in (attributes.get('class') or '').split()
        elif tag == 'input' and self._in_candidate_form and attributes.get('name') == 'path':
            self._path = attributes.get('value')
            self.lists[self._path] = []
            self.blocks[self._path]['hasList'] = True
        elif tag == 'li' and 'dashboardCandidate' in (attributes.get('class') or '').split():
            self._index = attributes.get('data-candidate-index')
        elif tag == 'span' and 'dashboardCandidateTitle' in (attributes.get('class') or '').split():
            self._title_chars = []

    def handle_data(self, data):
        if self._title_chars is not None:
            self._title_chars.append(data)

    def handle_endtag(self, tag):
        if tag == 'span' and self._title_chars is not None:
            self.lists[self._path].append((self._index, ''.join(self._title_chars)))
            self._title_chars = None
        elif tag == 'form':
            self._in_candidate_form = False
        elif tag == 'details':
            self._details_depth -= 1
        elif tag == 'section':
            self._section_id = None


class _DashboardFileForms(HTMLParser):
    """Walks the rendered dashboard and records, for every per-file edit
    form, the file path from its hidden input, the section that renders
    it, and the textarea content it would save — so every displayed file
    being editable, in the section that shows it, is asserted as
    rendered structure. A form whose path input is still empty — the
    mindmap sidebar's editor shell, filled when a goal is selected — is
    no per-file form yet and is not recorded."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms = {}
        self._section_id = None
        self._form = None
        self._content_chars = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == 'section':
            self._section_id = attributes.get('id')
        elif tag == 'form' and 'dashboardFileForm' in (attributes.get('class') or '').split():
            self._form = {'section': self._section_id}
        elif self._form is not None and tag == 'input' and attributes.get('name') == 'path':
            path = attributes.get('value')
            if path:
                self._form['path'] = path
                self.forms[path] = self._form
        elif self._form is not None and tag == 'textarea':
            self._content_chars = []

    def handle_data(self, data):
        if self._content_chars is not None:
            self._content_chars.append(data)

    def handle_endtag(self, tag):
        if tag == 'textarea' and self._content_chars is not None:
            self._form['content'] = ''.join(self._content_chars)
            self._content_chars = None
        elif tag == 'form' and self._form is not None:
            self._form = None
        elif tag == 'section':
            self._section_id = None


def _mindmap_style_value(style, name):
    """One custom property's value from a rendered style attribute."""
    match = re.search(rf"{re.escape(name)}:\s*([^;]+)", style)
    return match.group(1).strip() if match else None


class _DashboardMindmap(HTMLParser):
    """Walks the rendered dashboard and records, for every mindmap node,
    its path with the parent node's path, its document position among
    the map's nodes, its planning state, the size and descendant count
    it carries, the priority color and node scale in its style, the
    description file a drag of it saves, whether it carries the
    selection control deletion needs, and whether it carries the deeper
    control the drill-down needs — so the mindmap's structure is
    asserted as rendered structure: every goal a node beneath its
    parent, the roadmap areas the top-level nodes, completed subgoals
    hanging beneath the goal being worked on, sized by its goal's
    descendant count or its description's annotation, colored by its
    priority position, deletable exactly where the roadmap, not the
    delivered history, is, and drillable exactly where subgoals exist.
    The delete form's action is recorded beside the drag form's."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.nodes = {}
        self.roots = set()
        self.formAction = None
        self.deleteFormAction = None
        self._section = None
        self._node_stack = []
        self._counter = 0

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = (attributes.get("class") or "").split()
        if tag == "section":
            self._section = attributes.get("id")
        elif tag == "form" and "dashboardMindmapForm" in classes:
            self.formAction = attributes.get("action")
        elif tag == "form" and "dashboardMindmapDeleteForm" in classes:
            self.deleteFormAction = attributes.get("action")
        elif tag == "div":
            if "dashboardMindmapNode" in classes:
                path = attributes.get("data-path")
                self._counter += 1
                self.nodes[path] = {
                    "section": self._section,
                    "parent": next(
                        (open_path for open_path in reversed(self._node_stack) if open_path is not None),
                        None,
                    ),
                    "index": self._counter,
                    "state": attributes.get("data-state"),
                    "size": attributes.get("data-size"),
                    "descendants": attributes.get("data-descendants"),
                    "orderPath": attributes.get("data-order-path"),
                    "draggable": attributes.get("draggable") == "true",
                    "selectable": False,
                    "deeper": False,
                    "color": _mindmap_style_value(attributes.get("style") or "", "--node-color"),
                    "scale": _mindmap_style_value(attributes.get("style") or "", "--node-scale"),
                }
                if "dashboardMindmapRoot" in classes:
                    self.roots.add(path)
                self._node_stack.append(path)
            else:
                self._node_stack.append(None)
        elif (
            self._node_stack
            and self._node_stack[-1] is not None
        ):
            if tag == "input" and "dashboardMindmapSelect" in classes:
                self.nodes[self._node_stack[-1]]["selectable"] = True
            elif tag == "button" and "dashboardMindmapDeeper" in classes:
                self.nodes[self._node_stack[-1]]["deeper"] = True

    def handle_endtag(self, tag):
        if tag == "div" and self._node_stack:
            self._node_stack.pop()
        elif tag == "section":
            self._section = None


class _DashboardMindmapDetails(HTMLParser):
    """Reads the JSON payload the mindmap section ships to the browser:
    for every goal node its name, its planning state, the description
    file its edit form saves, the prose the sidebar shows, and the raw
    description content — so the per-goal data behind the sidebar is
    asserted as what the page actually serves, a valid size annotation
    never reading as prose and the raw file still saving whole."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.details = {}
        self._in_details_script = False
        self._script_chars = []

    def handle_starttag(self, tag, attrs):
        if tag == "script" and dict(attrs).get("id") == "dashboardMindmapDetails":
            self._in_details_script = True

    def handle_data(self, data):
        if self._in_details_script:
            self._script_chars.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self._in_details_script:
            self.details = json.loads("".join(self._script_chars))
            self._in_details_script = False


class _DashboardSections(HTMLParser):
    """Walks the rendered dashboard and records, for every section, its
    id, whether the server rendered it as the initially shown one, its
    visible text, and the section every element inside it navigates to
    — the overview's mode summaries and the sections' back and sub-page
    links — so which view the dashboard opens on, and the page-to-page
    navigation its views offer, are asserted as rendered structure."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.sections = {}
        self._section_id = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == 'section':
            self._section_id = attributes.get('id')
            self.sections[self._section_id] = {
                'active': 'active' in (attributes.get('class') or '').split(),
                'text': [],
                'navTargets': [],
            }
        elif self._section_id is not None and attributes.get('data-section') is not None:
            self.sections[self._section_id]['navTargets'].append(attributes.get('data-section'))

    def handle_data(self, data):
        if self._section_id is not None:
            self.sections[self._section_id]['text'].append(data)

    def handle_endtag(self, tag):
        if tag == 'section':
            self._section_id = None


class _DashboardOverviewModes(HTMLParser):
    """Walks the rendered dashboard's overview section and records each
    mode summary as the user reads it: the mode's title, the page a
    click anywhere on the summary opens, the goals in progress with
    the priority color each carries and the subgoals that follow each
    of them — each subgoal's path, state, and color — the recent
    sessions with the read-only history each links and whether each is
    marked running, the steering line
    the summary quotes, the open rule candidates with the file each
    lives in, and the memory ladder entries with the path and excerpt
    each shows — the landing view's whole text beside them, so the
    summaries carrying each mode's live data, painted with the
    priority colors, and opening that mode, are asserted as rendered
    structure."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.modes = []
        self._in_overview = False
        self._mode = None
        self._div_stack = []
        self._title_chars = None
        self._goal = None
        self._subgoal = None
        self._name_owner = None
        self._session = None
        self._candidate = None
        self._entry = None
        self._text_field = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = (attributes.get('class') or '').split()
        if not self._in_overview:
            if tag == 'section' and attributes.get('id') == 'overview':
                self._in_overview = True
            return
        if tag == 'div':
            if self._mode is None:
                if 'dashboardModeSummary' in classes:
                    self._mode = {
                        'title': None,
                        'opens': attributes.get('data-section'),
                        'goals': [],
                        'sessions': [],
                        'quote': [],
                        'candidates': [],
                        'memoryEntries': [],
                        'text': [],
                    }
                    self._div_stack.append('mode')
                return
            if 'dashboardOverviewGoal' in classes:
                self._goal = {
                    'name': [],
                    'path': None,
                    'color': _mindmap_style_value(
                        attributes.get('style') or '', '--goal-color'
                    ),
                    'subgoals': [],
                }
                self._div_stack.append('goal')
            elif 'dashboardOverviewMemoryEntry' in classes:
                self._entry = {'path': [], 'excerpt': []}
                self._div_stack.append('entry')
            else:
                self._div_stack.append('other')
            return
        if self._mode is None:
            return
        if tag == 'h3' and 'dashboardModeTitle' in classes:
            self._title_chars = []
        elif tag == 'li':
            if 'dashboardOverviewSubgoal' in classes:
                self._subgoal = {
                    'name': [],
                    'path': None,
                    'state': attributes.get('data-state'),
                    'color': _mindmap_style_value(
                        attributes.get('style') or '', '--subgoal-color'
                    ),
                }
            elif 'dashboardOverviewSessionRow' in classes:
                self._session = {'label': [], 'time': [], 'href': None, 'running': False}
            elif 'dashboardOverviewCandidate' in classes:
                self._candidate = {'title': [], 'path': []}
        elif tag == 'button' and 'dashboardModeGoal' in classes:
            self._name_owner = self._subgoal if self._subgoal is not None else self._goal
            if self._name_owner is not None:
                self._name_owner['path'] = attributes.get('data-goal-path')
        elif tag == 'a' and 'dashboardModeSession' in classes and self._session is not None:
            self._session['href'] = attributes.get('href')
            self._text_field = ('session', 'label')
        elif tag == 'p':
            if 'dashboardModeQuote' in classes:
                self._text_field = ('mode', 'quote')
            elif 'dashboardOverviewMemoryText' in classes and self._entry is not None:
                self._text_field = ('entry', 'excerpt')
            elif 'dashboardTreePath' in classes and self._entry is not None:
                self._text_field = ('entry', 'path')
        elif tag == 'span':
            if 'dashboardModeTime' in classes and self._session is not None:
                self._text_field = ('session', 'time')
            elif 'dashboardModeRunning' in classes and self._session is not None:
                self._session['running'] = True
            elif 'dashboardOverviewCandidateTitle' in classes and self._candidate is not None:
                self._text_field = ('candidate', 'title')
            elif 'dashboardModePath' in classes and self._candidate is not None:
                self._text_field = ('candidate', 'path')

    def handle_data(self, data):
        if self._mode is not None:
            self._mode['text'].append(data)
        if self._title_chars is not None:
            self._title_chars.append(data)
        elif self._text_field is not None:
            owner = {
                'session': self._session,
                'candidate': self._candidate,
                'entry': self._entry,
                'mode': self._mode,
            }[self._text_field[0]]
            owner[self._text_field[1]].append(data)
        elif self._name_owner is not None:
            self._name_owner['name'].append(data)

    def handle_endtag(self, tag):
        if tag == 'section' and self._in_overview:
            self._in_overview = False
        elif self._mode is None:
            return
        elif tag == 'div':
            kind = self._div_stack.pop() if self._div_stack else None
            if kind == 'mode':
                self._mode['quote'] = ' '.join(''.join(self._mode['quote']).split())
                self.modes.append(self._mode)
                self._mode = None
            elif kind == 'goal':
                self._mode['goals'].append(
                    {
                        'name': ' '.join(''.join(self._goal['name']).split()),
                        'path': self._goal['path'],
                        'color': self._goal['color'],
                        'subgoals': self._goal['subgoals'],
                    }
                )
                self._goal = None
                self._name_owner = None
            elif kind == 'entry':
                self._mode['memoryEntries'].append(
                    (
                        ' '.join(''.join(self._entry['path']).split()),
                        ''.join(self._entry['excerpt']),
                    )
                )
                self._entry = None
        elif tag == 'h3' and self._title_chars is not None:
            self._mode['title'] = ''.join(self._title_chars).strip()
            self._title_chars = None
        elif tag == 'li':
            if self._subgoal is not None:
                self._goal['subgoals'].append(
                    {
                        'name': ' '.join(''.join(self._subgoal['name']).split()),
                        'path': self._subgoal['path'],
                        'state': self._subgoal['state'],
                        'color': self._subgoal['color'],
                    }
                )
                self._subgoal = None
                self._name_owner = None
            elif self._session is not None:
                self._mode['sessions'].append(
                    {
                        'href': self._session['href'],
                        'label': ' '.join(''.join(self._session['label']).split()),
                        'time': ' '.join(''.join(self._session['time']).split()),
                        'running': self._session['running'],
                    }
                )
                self._session = None
            elif self._candidate is not None:
                self._mode['candidates'].append(
                    (
                        ' '.join(''.join(self._candidate['title']).split()),
                        ' '.join(''.join(self._candidate['path']).split()),
                    )
                )
                self._candidate = None
        elif tag in ('span', 'p', 'a'):
            self._text_field = None


class _DashboardPriorityForms(HTMLParser):
    """Walks the rendered dashboard and records, for every
    current-planning priority toggle form, the section it renders in,
    the endpoint it posts to, the file path and candidate name it marks,
    the section its save returns to, and whether its checkbox renders
    checked — so every rule and candidate row carrying its checkbox, and
    the top-priorities section listing only the marked ones, are
    asserted as rendered structure."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms = []
        self._section = None
        self._form = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = (attributes.get('class') or '').split()
        if tag == 'section':
            self._section = attributes.get('id')
        elif tag == 'form' and 'dashboardPriorityForm' in classes:
            self._form = {
                'section': self._section,
                'action': attributes.get('action'),
                'checked': False,
            }
        elif self._form is not None and tag == 'input':
            name = attributes.get('name')
            if name in ('path', 'candidate', 'from'):
                self._form[name] = attributes.get('value')
            elif 'dashboardPriorityToggle' in classes:
                self._form['checked'] = 'checked' in attributes

    def handle_endtag(self, tag):
        if tag == 'form' and self._form is not None:
            self.forms.append(self._form)
            self._form = None
        elif tag == 'section':
            self._section = None


class _DashboardSessions(HTMLParser):
    """Walks the rendered dashboard's sessions section and records the
    listing table's column labels, every row's title with its created
    and updated clock times, its summary, and the history link it
    opens, the empty state's text when no session renders, and every
    anchor of the section with the target it opens — so the listing's
    concise shape is asserted as rendered structure: no session id, no
    agent, no model, no message count among its columns, the date
    fields nothing but the clock time, only the day's sessions listed
    initially, and the older ones reachable through the control that
    follows the table."""

    ROW_FIELDS = ("title", "created", "updated", "summary")

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.headers = []
        self.rows = []
        self.emptyText = None
        self.links = []
        self._section = None
        self._in_listing_table = False
        self._in_thead = False
        self._header_chars = None
        self._row = None
        self._cell_chars = None
        self._history_href = None
        self._empty_chars = None
        self._link_href = None
        self._link_chars = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = (attributes.get('class') or '').split()
        if tag == 'section':
            self._section = attributes.get('id')
            return
        if self._section != 'sessions':
            return
        if tag == 'table':
            self._in_listing_table = 'dashboardSessions' in classes
        elif not self._in_listing_table:
            if tag == 'a':
                self._link_href = attributes.get('href')
                self._link_chars = []
            elif tag == 'p' and 'dashboardEmpty' in classes:
                self._empty_chars = []
        elif tag == 'thead':
            self._in_thead = True
        elif tag == 'th':
            self._header_chars = []
        elif tag == 'tr' and not self._in_thead:
            self._row = {'cells': [], 'history': ''}
            self._history_href = None
        elif tag == 'td' and self._row is not None:
            self._cell_chars = []
        elif tag == 'a':
            self._link_href = attributes.get('href')
            self._link_chars = []
            if 'dashboardSessionLink' in classes:
                self._history_href = self._link_href
        elif tag == 'p' and 'dashboardEmpty' in classes:
            self._empty_chars = []

    def handle_data(self, data):
        if self._header_chars is not None:
            self._header_chars.append(data)
        elif self._cell_chars is not None:
            self._cell_chars.append(data)
        elif self._link_chars is not None:
            self._link_chars.append(data)
        elif self._empty_chars is not None:
            self._empty_chars.append(data)

    def handle_endtag(self, tag):
        if tag == 'th' and self._header_chars is not None:
            self.headers.append(''.join(self._header_chars).strip())
            self._header_chars = None
        elif tag == 'td' and self._cell_chars is not None:
            self._row['cells'].append(''.join(self._cell_chars).strip())
            self._cell_chars = None
        elif tag == 'a' and self._link_chars is not None:
            self.links.append((self._link_href, ''.join(self._link_chars).strip()))
            self._link_chars = None
        elif tag == 'tr' and self._row is not None:
            cells = self._row.pop('cells')
            for field, value in zip(self.ROW_FIELDS, cells):
                self._row[field] = value
            self._row['history'] = self._history_href or ''
            self.rows.append(self._row)
            self._row = None
        elif tag == 'thead':
            self._in_thead = False
        elif tag == 'table':
            self._in_listing_table = False
        elif tag == 'p' and self._empty_chars is not None:
            self.emptyText = ''.join(self._empty_chars).strip()
            self._empty_chars = None
        elif tag == 'section':
            self._section = None


class _DashboardRunningSessions(HTMLParser):
    """Walks the rendered dashboard's sessions section and records the
    running-sessions block: every running session's row — the title with
    the read-only history it opens, the agent and model working it with
    the tokens it has consumed, and the clock time it was last updated
    — and the block's quiet note when nothing runs or the server does
    not answer, so the live view of which sessions run right now is
    asserted as rendered structure."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.note = None
        self._section = None
        self._in_block = False
        self._heading_chars = None
        self._row = None
        self._text_field = None
        self._text_chars = None
        self._note_chars = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = (attributes.get('class') or '').split()
        if tag == 'section':
            self._section = attributes.get('id')
            return
        if self._section != 'sessions':
            return
        if tag == 'h3':
            self._heading_chars = []
        elif self._heading_chars is not None or not self._in_block:
            return
        elif tag == 'li' and 'dashboardRunningSession' in classes:
            self._row = {'title': [], 'href': None, 'meta': [], 'time': []}
        elif tag == 'p' and 'dashboardEmpty' in classes and self._row is None:
            self._note_chars = []
        elif self._row is None:
            return
        elif tag == 'a' and 'dashboardModeSession' in classes:
            self._row['href'] = attributes.get('href')
            self._text_field = 'title'
            self._text_chars = []
        elif tag == 'span' and 'dashboardRunningSessionMeta' in classes:
            self._text_field = 'meta'
            self._text_chars = []
        elif tag == 'span' and 'dashboardModeTime' in classes:
            self._text_field = 'time'
            self._text_chars = []

    def handle_data(self, data):
        if self._heading_chars is not None:
            self._heading_chars.append(data)
        elif self._text_chars is not None:
            self._text_chars.append(data)
        if self._note_chars is not None:
            self._note_chars.append(data)

    def handle_endtag(self, tag):
        if tag == 'h3' and self._heading_chars is not None:
            self._in_block = ''.join(self._heading_chars).strip() == 'Running sessions'
            self._heading_chars = None
        elif tag in ('span', 'a') and self._text_chars is not None:
            self._row[self._text_field].extend(self._text_chars)
            self._text_field = None
            self._text_chars = None
        elif tag == 'li' and self._row is not None:
            self.rows.append(
                {
                    'title': ' '.join(''.join(self._row['title']).split()),
                    'href': self._row['href'],
                    'meta': ' '.join(''.join(self._row['meta']).split()),
                    'time': ' '.join(''.join(self._row['time']).split()),
                }
            )
            self._row = None
        elif tag == 'p' and self._note_chars is not None:
            self.note = ''.join(self._note_chars).strip()
            self._note_chars = None
        elif tag == 'section':
            self._section = None


class _DashboardPromptForm(HTMLParser):
    """Walks the rendered dashboard's sessions section and records the
    prompt block: the confirmation note the last send left, the error
    note a failed send left, and the form itself — the prompt textarea
    with its required mark, the endpoint it posts to, the send-to
    choices it offers with the day-fresh session each names, the agent
    choices its picker offers with the default each surrounds them,
    the optional title field with the hint it carries, and its submit
    button — so the agent-loop write is asserted as rendered
    structure."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.savedNote = None
        self.errorNote = None
        self.action = None
        self.textareaRequired = False
        self.options = []
        self.selectedSession = None
        self.agentOptions = []
        self.titlePlaceholder = None
        self.titleRequired = False
        self.buttonLabel = []
        self._section = None
        self._in_block = False
        self._heading_chars = None
        self._saved_chars = None
        self._error_chars = None
        self._select_name = None
        self._option_value = None
        self._option_chars = None
        self._button_chars = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = (attributes.get('class') or '').split()
        if tag == 'section':
            self._section = attributes.get('id')
            return
        if self._section != 'sessions':
            return
        if tag == 'h3':
            self._heading_chars = []
            return
        if self._heading_chars is not None or not self._in_block:
            return
        if tag == 'p' and 'dashboardSavedNote' in classes:
            self._saved_chars = []
        elif tag == 'p' and 'dashboardErrorNote' in classes:
            self._error_chars = []
        elif tag == 'form' and 'dashboardPromptForm' in classes:
            self.action = attributes.get('action')
        elif tag == 'textarea' and attributes.get('name') == 'prompt':
            self.textareaRequired = 'required' in attributes
        elif tag == 'select' and attributes.get('name') in ('session', 'agent'):
            self._select_name = attributes.get('name')
            self._option_value = ''
        elif tag == 'option' and self._option_value is not None:
            self._option_value = attributes.get('value')
            if 'selected' in attributes and self._select_name == 'session':
                self.selectedSession = self._option_value
            self._option_chars = []
        elif tag == 'input' and attributes.get('name') == 'title':
            self.titlePlaceholder = attributes.get('placeholder')
            self.titleRequired = 'required' in attributes
        elif tag == 'button' and attributes.get('type') == 'submit':
            self._button_chars = []

    def handle_data(self, data):
        if self._heading_chars is not None:
            self._heading_chars.append(data)
        elif self._option_chars is not None:
            self._option_chars.append(data)
        elif self._button_chars is not None:
            self._button_chars.append(data)
        if self._saved_chars is not None:
            self._saved_chars.append(data)
        elif self._error_chars is not None:
            self._error_chars.append(data)

    def handle_endtag(self, tag):
        if tag == 'h3' and self._heading_chars is not None:
            self._in_block = ''.join(self._heading_chars).strip() == 'Send a prompt'
            self._heading_chars = None
        elif tag == 'option' and self._option_chars is not None:
            option = (self._option_value, ' '.join(''.join(self._option_chars).split()))
            (self.options if self._select_name == 'session' else self.agentOptions).append(
                option
            )
            self._option_chars = None
        elif tag == 'select' and self._option_value is not None:
            self._option_value = None
            self._select_name = None
        elif tag == 'button' and self._button_chars is not None:
            self.buttonLabel = self._button_chars
            self._button_chars = None
        elif tag == 'p' and self._saved_chars is not None:
            self.savedNote = ' '.join(''.join(self._saved_chars).split())
            self._saved_chars = None
        elif tag == 'p' and self._error_chars is not None:
            self.errorNote = ' '.join(''.join(self._error_chars).split())
            self._error_chars = None
        elif tag == 'section':
            self._section = None


class _DashboardParkedQuestions(HTMLParser):
    """Walks the rendered dashboard's sessions section and records the
    parked-questions queue: one row per 'Parked question:' line — the
    goal's name with the mindmap path its button opens, absent for an
    ideas.md row, the file's repository path, the question text it
    parks, and the reply link that opens the prompt form on the
    session whose last message states the question, absent when no
    day-fresh session states it — in queue order, with the quiet note
    that renders while no question is parked, so the queue is
    asserted as rendered structure."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.note = None
        self._section = None
        self._in_block = False
        self._heading_chars = None
        self._row = None
        self._goal_chars = None
        self._path_chars = None
        self._text_chars = None
        self._reply_chars = None
        self._note_chars = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = (attributes.get('class') or '').split()
        if tag == 'section':
            self._section = attributes.get('id')
            return
        if self._section != 'sessions':
            return
        if tag == 'h3':
            self._heading_chars = []
            return
        if self._heading_chars is not None or not self._in_block:
            return
        if tag == 'li' and 'dashboardParkedQuestion' in classes:
            self._row = {
                'goal': None,
                'goalPath': None,
                'path': None,
                'text': None,
                'replyHref': None,
                'replyLabel': None,
            }
            self.rows.append(self._row)
        elif tag == 'button' and self._row is not None and 'dashboardParkedGoal' in classes:
            self._row['goalPath'] = attributes.get('data-goal-path')
            self._goal_chars = []
        elif tag == 'p' and self._row is not None and 'dashboardTreePath' in classes:
            self._path_chars = []
        elif tag == 'pre' and self._row is not None and 'dashboardParkedQuestionText' in classes:
            self._text_chars = []
        elif tag == 'a' and self._row is not None and 'dashboardParkedReply' in classes:
            self._row['replyHref'] = attributes.get('href')
            self._reply_chars = []
        elif tag == 'p' and 'dashboardEmpty' in classes:
            self._note_chars = []

    def handle_data(self, data):
        if self._heading_chars is not None:
            self._heading_chars.append(data)
        elif self._goal_chars is not None:
            self._goal_chars.append(data)
        elif self._path_chars is not None:
            self._path_chars.append(data)
        elif self._text_chars is not None:
            self._text_chars.append(data)
        elif self._reply_chars is not None:
            self._reply_chars.append(data)
        if self._note_chars is not None:
            self._note_chars.append(data)

    def handle_endtag(self, tag):
        if tag == 'h3' and self._heading_chars is not None:
            self._in_block = ''.join(self._heading_chars).strip() == 'Parked questions'
            self._heading_chars = None
        elif tag == 'button' and self._goal_chars is not None:
            self._row['goal'] = ''.join(self._goal_chars)
            self._goal_chars = None
        elif tag == 'p' and self._path_chars is not None:
            self._row['path'] = ''.join(self._path_chars)
            self._path_chars = None
        elif tag == 'pre' and self._text_chars is not None:
            self._row['text'] = ''.join(self._text_chars)
            self._text_chars = None
        elif tag == 'a' and self._reply_chars is not None:
            self._row['replyLabel'] = ' '.join(''.join(self._reply_chars).split())
            self._reply_chars = None
        elif tag == 'p' and self._note_chars is not None:
            self.note = ' '.join(''.join(self._note_chars).split())
            self._note_chars = None
        elif tag == 'section':
            self._section = None


class _DashboardUsage(HTMLParser):
    """Walks the rendered dashboard's sessions section and records the
    token-usage block: the usage table's column labels with one row per
    period — its label with the token figures and cost the server's
    statistics reported for that range — the workspace the usage limits
    belong to with the activity page they open, every Go meter with how
    full it is, whether it has limited the account, and when it resets,
    the budgets with their spent figures, and the block's quiet note
    when the limits are unavailable, so the consumption view is asserted
    as rendered structure."""

    ROW_FIELDS = ('label', 'input', 'output', 'reasoning', 'cacheRead', 'cost')

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.headers = []
        self.rows = []
        self.workspace = None
        self.meters = []
        self.budgets = []
        self.note = None
        self._section = None
        self._in_block = False
        self._heading_chars = None
        self._in_thead = False
        self._header_chars = None
        self._row = None
        self._cell_chars = None
        self._meter = None
        self._text_field = None
        self._text_chars = None
        self._budget_chars = None
        self._note_chars = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = (attributes.get('class') or '').split()
        if tag == 'section':
            self._section = attributes.get('id')
            return
        if self._section != 'sessions':
            return
        if tag == 'h3':
            self._heading_chars = []
        elif self._heading_chars is not None or not self._in_block:
            return
        elif tag == 'thead':
            self._in_thead = True
        elif tag == 'th':
            self._header_chars = []
        elif tag == 'tr' and not self._in_thead:
            self._row = {'cells': []}
        elif tag == 'td' and self._row is not None:
            self._cell_chars = []
        elif tag == 'div' and 'dashboardUsageMeter' in classes:
            self._meter = {
                'limited': 'dashboardUsageMeterLimited' in classes,
                'label': [],
                'percent': [],
                'resets': [],
            }
        elif tag == 'a' and 'dashboardUsageWorkspace' in classes:
            self.workspace = {'label': [], 'href': attributes.get('href')}
            self._text_field = ('label', self.workspace)
            self._text_chars = []
        elif tag == 'p' and 'dashboardUsageBudget' in classes:
            self._budget_chars = []
        elif tag == 'p' and 'dashboardEmpty' in classes:
            self._note_chars = []
        elif self._meter is not None and tag == 'span':
            if 'dashboardUsageMeterLabel' in classes:
                self._text_field = ('label', self._meter)
                self._text_chars = []
            elif 'dashboardUsageMeterPercent' in classes:
                self._text_field = ('percent', self._meter)
                self._text_chars = []
            elif 'dashboardUsageMeterResets' in classes:
                self._text_field = ('resets', self._meter)
                self._text_chars = []

    def handle_data(self, data):
        if self._heading_chars is not None:
            self._heading_chars.append(data)
        elif self._header_chars is not None:
            self._header_chars.append(data)
        elif self._cell_chars is not None:
            self._cell_chars.append(data)
        elif self._text_chars is not None:
            self._text_chars.append(data)
        if self._budget_chars is not None:
            self._budget_chars.append(data)
        if self._note_chars is not None:
            self._note_chars.append(data)

    def handle_endtag(self, tag):
        if tag == 'h3' and self._heading_chars is not None:
            self._in_block = ''.join(self._heading_chars).strip() == 'Token usage'
            self._heading_chars = None
        elif tag == 'th' and self._header_chars is not None:
            self.headers.append(''.join(self._header_chars).strip())
            self._header_chars = None
        elif tag == 'td' and self._cell_chars is not None:
            self._row['cells'].append(''.join(self._cell_chars).strip())
            self._cell_chars = None
        elif tag == 'tr' and self._row is not None:
            cells = self._row.pop('cells')
            self.rows.append(dict(zip(self.ROW_FIELDS, cells)))
            self._row = None
        elif tag == 'thead':
            self._in_thead = False
        elif tag == 'span' and self._text_chars is not None:
            self._text_field[1][self._text_field[0]].extend(self._text_chars)
            self._text_field = None
            self._text_chars = None
        elif tag == 'a' and self._text_chars is not None:
            self.workspace['label'] = ' '.join(''.join(self._text_chars).split())
            self._text_field = None
            self._text_chars = None
        elif tag == 'div' and self._meter is not None:
            self.meters.append(
                {
                    'label': ' '.join(''.join(self._meter['label']).split()),
                    'percent': ' '.join(''.join(self._meter['percent']).split()),
                    'limited': self._meter['limited'],
                    'resets': ' '.join(''.join(self._meter['resets']).split()),
                }
            )
            self._meter = None
        elif tag == 'p' and self._budget_chars is not None:
            self.budgets.append(' '.join(''.join(self._budget_chars).split()))
            self._budget_chars = None
        elif tag == 'p' and self._note_chars is not None:
            self.note = ''.join(self._note_chars).strip()
            self._note_chars = None
        elif tag == 'section':
            self._section = None


class _DashboardDoneItems(HTMLParser):
    """Walks the rendered dashboard's memory section and records every
    done item in document order: its name, the sessions it links with
    their history targets and stamps, and whether it carries the
    description edit field — beside the goal tree the items nest: every
    subgoal with the goal it hangs beneath and the prose it shows,
    every file edit form with the goal it renders under, and whether
    every item and subgoal renders collapsed — so the done work's
    newest-session-first presentation, its session attribution, its
    hidden nested subgoals, and the memory ladder files placed under
    their goals are asserted as rendered structure."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items = []
        self.subgoals = {}
        self.fileParents = {}
        self.collapsed = True
        self._section = None
        self._item = None
        self._item_depth = 0
        self._goal_paths = []
        self._goal_depths = []
        self._prose_owner = None
        self._summary_chars = None
        self._prose_chars = None
        self._in_sessions = False
        self._session_href = None
        self._session_chars = None
        self._in_file_form = False
        self._file_form_goal = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = (attributes.get('class') or '').split()
        if tag == 'section':
            self._section = attributes.get('id')
            return
        if self._section != 'memory':
            return
        if tag == 'details':
            if 'dashboardDoneItem' in classes or 'dashboardDoneSubgoal' in classes:
                self.collapsed = self.collapsed and 'open' not in attributes
            if self._item is None:
                if 'dashboardDoneItem' in classes:
                    self._item = {
                        'summary': None,
                        'path': attributes.get('data-path'),
                        'sessions': [],
                        'hasForm': False,
                    }
                    self._item_depth = 1
                    self._goal_paths = [self._item['path']]
                    self._goal_depths = [1]
            else:
                self._item_depth += 1
                if 'dashboardDoneSubgoal' in classes:
                    subgoal = {
                        'parent': self._goal_paths[-1],
                        'prose': None,
                    }
                    self.subgoals[attributes.get('data-path')] = subgoal
                    self._goal_paths.append(attributes.get('data-path'))
                    self._goal_depths.append(self._item_depth)
                    self._prose_owner = subgoal
        elif self._item is not None:
            if tag == 'summary' and self._item['summary'] is None:
                self._summary_chars = []
            elif tag == 'ul' and 'dashboardDoneSessions' in classes:
                self._in_sessions = True
            elif tag == 'li' and self._in_sessions:
                self._session_href = None
                self._session_chars = []
            elif tag == 'a' and self._session_chars is not None:
                self._session_href = attributes.get('href')
        if tag == 'pre' and 'dashboardItemContent' in classes and (
            self._prose_owner is not None and self._prose_owner['prose'] is None
        ):
            self._prose_chars = []
        if tag == 'form' and 'dashboardFileForm' in classes:
            self._in_file_form = True
            self._file_form_goal = self._goal_paths[-1] if self._goal_paths else None
            if self._item is not None:
                self._item['hasForm'] = True
        elif self._in_file_form and tag == 'input' and attributes.get('name') == 'path':
            self.fileParents[attributes.get('value')] = self._file_form_goal

    def handle_data(self, data):
        if self._summary_chars is not None:
            self._summary_chars.append(data)
        elif self._session_chars is not None:
            self._session_chars.append(data)
        elif self._prose_chars is not None:
            self._prose_chars.append(data)

    def handle_endtag(self, tag):
        if tag == 'summary' and self._summary_chars is not None:
            self._item['summary'] = ''.join(self._summary_chars).strip()
            self._summary_chars = None
        elif tag == 'pre' and self._prose_chars is not None:
            self._prose_owner['prose'] = ''.join(self._prose_chars)
            self._prose_chars = None
        elif tag == 'li' and self._session_chars is not None:
            self._item['sessions'].append(
                (self._session_href, ''.join(self._session_chars).strip())
            )
            self._session_chars = None
        elif tag == 'ul' and self._in_sessions:
            self._in_sessions = False
        elif tag == 'form' and self._in_file_form:
            self._in_file_form = False
            self._file_form_goal = None
        elif tag == 'details' and self._item is not None:
            self._item_depth -= 1
            if self._goal_depths and self._goal_depths[-1] > self._item_depth:
                self._goal_depths.pop()
                self._goal_paths.pop()
            if self._item_depth == 0:
                self.items.append(self._item)
                self._item = None
        elif tag == 'section':
            self._section = None


class _DashboardIdeas(HTMLParser):
    """Walks the rendered dashboard's memory section and records the idea
    capture: the endpoint the capture form posts to and whether its
    textarea is required, and every captured idea the list beneath the
    form shows, in document order, with the heading text and body it
    stored — so the improving page's idea capture and its captured-ideas
    list are asserted as rendered structure."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.formAction = None
        self.textareaRequired = False
        self.ideas = []
        self._section = None
        self._idea = None
        self._title_chars = None
        self._body_chars = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = (attributes.get('class') or '').split()
        if tag == 'section':
            self._section = attributes.get('id')
        elif self._section == 'memory':
            if tag == 'form' and 'dashboardIdeaForm' in classes:
                self.formAction = attributes.get('action')
            elif tag == 'textarea' and attributes.get('name') == 'idea':
                self.textareaRequired = 'required' in attributes
            elif tag == 'li' and 'dashboardIdea' in classes:
                self._idea = {'title': None, 'body': None}
            elif self._idea is not None and tag == 'span' and 'dashboardIdeaTitle' in classes:
                self._title_chars = []
            elif self._idea is not None and tag == 'pre':
                self._body_chars = []

    def handle_data(self, data):
        if self._title_chars is not None:
            self._title_chars.append(data)
        elif self._body_chars is not None:
            self._body_chars.append(data)

    def handle_endtag(self, tag):
        if tag == 'span' and self._title_chars is not None:
            self._idea['title'] = ''.join(self._title_chars)
            self._title_chars = None
        elif tag == 'pre' and self._body_chars is not None:
            self._idea['body'] = ''.join(self._body_chars)
            self._body_chars = None
        elif tag == 'li' and self._idea is not None:
            self.ideas.append(self._idea)
            self._idea = None
        elif tag == 'section':
            self._section = None


def _expected_clock_text(epoch_ms):
    """The clock time the dashboard renders for one session epoch: the
    hour and minute of that instant in the deployment's local time —
    the only date detail the concise session rows show."""
    return timezone.localtime(
        datetime.fromtimestamp(epoch_ms / 1000, tz=clock_timezone.utc)
    ).strftime("%H:%M")


_SHORT_STAMP_MONTHS = (
    "jan", "feb", "mrt", "apr", "mei", "jun",
    "jul", "aug", "sep", "okt", "nov", "dec",
)


def _expected_session_stamp(epoch_ms):
    """The day-and-clock stamp the dashboard renders for one recorded
    epoch: that instant's local day and Dutch short month beside its
    clock time — the date a date field carries where the dashboard's
    own rows show only the clock."""
    local = timezone.localtime(
        datetime.fromtimestamp(epoch_ms / 1000, tz=clock_timezone.utc)
    )
    return f"{local.day} {_SHORT_STAMP_MONTHS[local.month - 1]} {local:%H:%M}"


class _BrowserDom:
    """The rendered page as a browser builds it, not as Python's lenient
    html.parser tolerates it: a minimal tokenizer that follows the
    browser's rule an attribute value runs to its closing quote — a
    '>' inside a quoted value is value text, not the tag's end — so
    markup whose quotes never close shows up as the swallowed labels
    and mis-nested subtree the browser would actually build. Produces
    a plain element tree {tag, attributes, children} with text pieces
    as {'text': ...} children."""

    VOID_TAGS = frozenset(
        ("area", "base", "br", "col", "embed", "hr", "img", "input",
         "link", "meta", "param", "source", "track", "wbr")
    )
    RAW_TEXT_TAGS = frozenset(("script", "style", "textarea", "title"))
    ATTRIBUTE_NAME = re.compile(r"[^\s/>=]+")
    UNQUOTED_VALUE = re.compile(r"[^\s>]*")
    TAG_NAME = re.compile(r"[a-zA-Z][a-zA-Z0-9-]*")

    def __init__(self, page_html):
        self._html = page_html
        self.root = {"tag": "#document", "attributes": {}, "children": []}

    def parse(self):
        html = self._html
        length = len(html)
        stack = [self.root]
        pending_text = []
        position = 0
        while position < length:
            next_tag = html.find("<", position)
            if next_tag == -1:
                pending_text.append(html[position:])
                break
            if next_tag > position:
                pending_text.append(html[position:next_tag])
            position = next_tag
            if html.startswith("<!--", position):
                end = html.find("-->", position)
                position = length if end == -1 else end + 3
                continue
            if html.startswith("<!", position) or html.startswith("<?", position):
                end = html.find(">", position)
                position = length if end == -1 else end + 1
                continue
            if html.startswith("</", position):
                if pending_text:
                    stack[-1]["children"].append({"text": "".join(pending_text)})
                    pending_text.clear()
                end = html.find(">", position)
                name = html[position + 2:end].strip().lower() if end != -1 else ""
                for depth in range(len(stack) - 1, 0, -1):
                    if stack[depth]["tag"] == name:
                        del stack[depth:]
                        break
                position = length if end == -1 else end + 1
                continue
            name_match = self.TAG_NAME.match(html, position + 1)
            if name_match is None:
                pending_text.append("<")
                position += 1
                continue
            tag = name_match.group(0).lower()
            attributes, position = self._scan_attributes(name_match.end())
            element = {"tag": tag, "attributes": attributes, "children": []}
            if pending_text:
                stack[-1]["children"].append({"text": "".join(pending_text)})
                pending_text.clear()
            stack[-1]["children"].append(element)
            if tag in self.RAW_TEXT_TAGS:
                close = html.lower().find(f"</{tag}", position)
                if close == -1:
                    element["children"].append({"text": html[position:]})
                    position = length
                else:
                    element["children"].append({"text": html[position:close]})
                    end = html.find(">", close)
                    position = length if end == -1 else end + 1
            elif tag not in self.VOID_TAGS:
                stack.append(element)
        if pending_text:
            stack[-1]["children"].append({"text": "".join(pending_text)})
        return self

    def _scan_attributes(self, position):
        html = self._html
        length = len(html)
        attributes = {}
        while position < length:
            while position < length and html[position] in " \t\n\r\f":
                position += 1
            if position >= length:
                break
            char = html[position]
            if char == ">":
                return attributes, position + 1
            if char == "/":
                position += 1
                continue
            name_match = self.ATTRIBUTE_NAME.match(html, position)
            if name_match is None:
                position += 1
                continue
            name = name_match.group(0).lower()
            position = name_match.end()
            while position < length and html[position] in " \t\n\r\f":
                position += 1
            value = ""
            if position < length and html[position] == "=":
                position += 1
                while position < length and html[position] in " \t\n\r\f":
                    position += 1
                if position < length and html[position] in "\"'":
                    quote = html[position]
                    end_quote = html.find(quote, position + 1)
                    if end_quote == -1:
                        value = html[position + 1:]
                        position = length
                    else:
                        value = html[position + 1:end_quote]
                        position = end_quote + 1
                else:
                    value_match = self.UNQUOTED_VALUE.match(html, position)
                    value = value_match.group(0)
                    position = value_match.end()
            attributes.setdefault(name, value)
        return attributes, position

    def elements(self, root=None):
        """Every element in the tree, document order, as (element, parent)."""
        found = []

        def walk(element, parent):
            for child in element["children"]:
                if "tag" in child:
                    found.append((child, element))
                    walk(child, element)

        walk(root or self.root, None)
        return found

    def element_by_id(self, element_id, root=None):
        for element, _ in self.elements(root):
            if element["attributes"].get("id") == element_id:
                return element
        return None

    def first_element(self, class_name, root=None):
        for element, _ in self.elements(root):
            if class_name in (element["attributes"].get("class") or "").split():
                return element
        return None

    def text_of(self, element):
        pieces = []

        def gather(node):
            for child in node["children"]:
                if "text" in child:
                    pieces.append(child["text"])
                else:
                    gather(child)

        gather(element)
        return "".join(pieces)

    def mindmap_nodes(self, container):
        """The mindmap as the browser nests it: one entry per node div with
        its label's text, its parent node's path, and its child nodes."""
        nodes = {}

        def walk(element, parent_path):
            for child in element["children"]:
                if "tag" not in child:
                    continue
                classes = (child["attributes"].get("class") or "").split()
                if "dashboardMindmapNode" not in classes:
                    continue
                path = child["attributes"].get("data-path")
                label = ""
                children_container = None
                for grandchild in child["children"]:
                    if "tag" not in grandchild:
                        continue
                    grandchild_classes = (grandchild["attributes"].get("class") or "").split()
                    if "dashboardMindmapLabel" in grandchild_classes:
                        label = self.text_of(grandchild)
                    elif "dashboardMindmapChildren" in grandchild_classes:
                        children_container = grandchild
                nodes[path] = {
                    "label": label,
                    "parent": parent_path,
                    "draggable": child["attributes"].get("draggable") == "true",
                    "orderPath": child["attributes"].get("data-order-path"),
                    "root": "dashboardMindmapRoot" in classes,
                    "children": [],
                }
                if parent_path is not None:
                    nodes[parent_path]["children"].append(path)
                if children_container is not None:
                    walk(children_container, path)

        walk(container, None)
        return nodes

    def as_json(self):
        return self.root


_MINDMAP_DOM_STUB_JS = r"""
// A minimal DOM built from the browser-parsed page, enough for the real
// dashboard.js to collect the mindmap, slice it by level, drill into its
// goals, navigate the map from the selected goal's breadcrumb segments,
// drag its areas and goals by mouse or touch, save their order, and
// open a selected goal in the detail sidebar.
const HARNESS_GOAL_ORDER_URL = '__GOAL_ORDER_URL__';
const HARNESS_DELETE_URL = '__DELETE_GOALS_URL__';
const HARNESS_CREATE_URL = '__CREATE_GOAL_URL__';
const HARNESS_SESSION_URL = '__SESSION_HISTORY_URL__';
const DOM = __DOM_JSON__;

const matchPart = (element, part) => {
    let rest = part;
    const tag = /^([a-zA-Z][a-zA-Z0-9-]*)/.exec(rest);
    if (tag) {
        if (element.tagName !== tag[1].toUpperCase()) return false;
        rest = rest.slice(tag[1].length);
    }
    while (rest.length > 0) {
        if (rest.startsWith(':not(')) {
            const negation = /^:not\((\.[\w-]+)\)/.exec(rest);
            if (!negation || element.classes.has(negation[1].slice(1))) return false;
            rest = rest.slice(negation[0].length);
        } else if (rest[0] === '.') {
            const className = /^\.([\w-]+)/.exec(rest);
            if (!className || !element.classes.has(className[1])) return false;
            rest = rest.slice(className[0].length);
        } else if (rest[0] === '[') {
            const attribute = /^\[([\w-]+)(?:="([^"]*)")?\]/.exec(rest);
            if (!attribute) return false;
            const value = element.getAttribute(attribute[1]);
            if (value === null || (attribute[2] !== undefined && value !== attribute[2])) {
                return false;
            }
            rest = rest.slice(attribute[0].length);
        } else {
            return false;
        }
    }
    return true;
};

const tokenizeChain = (chain) => {
    const tokens = [];
    const pattern = /(\s*>\s*|\s+)?([^>\s]+)/g;
    let match;
    while ((match = pattern.exec(chain)) !== null) {
        tokens.push({ part: match[2], child: Boolean(match[1] && match[1].includes('>')) });
    }
    if (tokens.length > 1 && tokens[0].part === ':scope') {
        tokens.splice(0, 1);
        tokens[0].scopeChild = true;
    }
    return tokens;
};

const matchChainFrom = (element, tokens, context) => {
    if (!matchPart(element, tokens[tokens.length - 1].part)) return false;
    if (tokens.length === 1) {
        return !tokens[0].scopeChild || element.parentNode === context;
    }
    const rest = tokens.slice(0, -1);
    if (tokens[tokens.length - 1].child) {
        return element.parentNode !== null && matchChainFrom(element.parentNode, rest, context);
    }
    let ancestor = element.parentNode;
    while (ancestor !== null) {
        if (matchChainFrom(ancestor, rest, context)) return true;
        ancestor = ancestor.parentNode;
    }
    return false;
};

const descendantsInOrder = (root) => {
    const result = [];
    const stack = [...root.children];
    while (stack.length) {
        const element = stack.shift();
        result.push(element);
        stack.unshift(...element.children);
    }
    return result;
};

const scaleOf = (element) => {
    const match = /--node-scale:\s*([\d.]+)/.exec(element.getAttribute('style') || '');
    return match ? parseFloat(match[1]) : 1;
};

class FakeElement {
    constructor(tag) {
        this.tagName = String(tag).toUpperCase();
        this.attributes = new Map();
        this.classes = new Set();
        this.dataset = {};
        this.children = [];
        this.texts = [];
        this.parentNode = null;
        this.handlers = {};
        this.style = {};
        this.id = '';
        this.hidden = false;
        this.open = false;
        this.draggable = false;
        this.value = '';
        this.classList = {
            add: (...names) => names.forEach((name) => this.classes.add(name)),
            remove: (...names) => names.forEach((name) => this.classes.delete(name)),
            contains: (name) => this.classes.has(name),
            toggle: (name, force) => {
                const open = force === undefined ? !this.classes.has(name) : force;
                if (open) this.classes.add(name);
                else this.classes.delete(name);
                return open;
            },
        };
    }

    get textContent() {
        const pieces = [];
        const gather = (element) => {
            pieces.push(...element.texts);
            for (const child of element.children) gather(child);
        };
        gather(this);
        return pieces.join('');
    }

    set textContent(value) {
        this.texts = [String(value)];
        this.children = [];
    }

    get className() {
        return Array.from(this.classes).join(' ');
    }

    set className(value) {
        this.classes = new Set(String(value).split(/\s+/).filter(Boolean));
    }

    get offsetWidth() {
        return Math.round((this.textContent.length * 7 + 24) * scaleOf(this));
    }

    get offsetHeight() {
        return Math.round(30 * scaleOf(this));
    }

    get offsetLeft() {
        return parseFloat(this.style.left) || 0;
    }

    getBoundingClientRect() {
        const top = parseFloat(this.style.top) || 0;
        return {
            top,
            left: this.offsetLeft,
            width: this.offsetWidth,
            height: this.offsetHeight,
            bottom: top + this.offsetHeight,
            right: this.offsetLeft + this.offsetWidth,
        };
    }

    get nextSibling() {
        if (this.parentNode === null) return null;
        return this.parentNode.children[this.parentNode.children.indexOf(this) + 1] || null;
    }

    get nextElementSibling() {
        return this.nextSibling;
    }

    get previousElementSibling() {
        if (this.parentNode === null) return null;
        return this.parentNode.children[this.parentNode.children.indexOf(this) - 1] || null;
    }

    contains(other) {
        let node = other;
        while (node !== null) {
            if (node === this) return true;
            node = node.parentNode;
        }
        return false;
    }

    addEventListener(type, handler) {
        (this.handlers[type] = this.handlers[type] || []).push(handler);
    }

    getAttribute(name) {
        return this.attributes.has(name) ? this.attributes.get(name) : null;
    }

    setAttribute(name, value) {
        this.attributes.set(name, value);
    }

    removeAttribute(name) {
        this.attributes.delete(name);
    }

    appendChild(child) {
        if (child.parentNode !== null) {
            const index = child.parentNode.children.indexOf(child);
            if (index !== -1) child.parentNode.children.splice(index, 1);
        }
        this.children.push(child);
        child.parentNode = this;
        return child;
    }

    insertBefore(newNode, reference) {
        if (newNode.parentNode !== null) {
            const index = newNode.parentNode.children.indexOf(newNode);
            if (index !== -1) newNode.parentNode.children.splice(index, 1);
        }
        let position = reference ? this.children.indexOf(reference) : this.children.length;
        if (position === -1) position = this.children.length;
        this.children.splice(position, 0, newNode);
        newNode.parentNode = this;
        return newNode;
    }

    querySelectorAll(selector) {
        const alternatives = String(selector).split(',').map((part) => tokenizeChain(part.trim()));
        return descendantsInOrder(this).filter((candidate) =>
            alternatives.some((tokens) => matchChainFrom(candidate, tokens, this)));
    }

    querySelector(selector) {
        return this.querySelectorAll(selector)[0] || null;
    }

    focus() {}

    scrollIntoView() {}

    submit() {
        const values = {};
        for (const input of this.querySelectorAll('input')) {
            values[input.getAttribute('name')] = input.value;
        }
        window.__formSubmissions.push({
            action: this.getAttribute('action'),
            values,
        });
    }
}

const buildElement = (data, parent) => {
    const element = new FakeElement(data.tag);
    for (const [name, value] of Object.entries(data.attributes || {})) {
        element.attributes.set(name, value);
        if (name.startsWith('data-')) {
            const key = name.slice(5).replace(/-(.)/g, (match, letter) => letter.toUpperCase());
            element.dataset[key] = value;
        }
        if (name === 'class') {
            String(value).split(/\s+/).filter(Boolean).forEach((name2) => element.classes.add(name2));
        }
        if (name === 'id') element.id = value;
        if (name === 'value') element.value = value;
        if (name === 'hidden') element.hidden = true;
        if (name === 'draggable') element.draggable = value === 'true';
    }
    element.parentNode = parent;
    for (const child of data.children || []) {
        if ('text' in child) element.texts.push(child.text);
        else element.children.push(buildElement(child, element));
    }
    return element;
};

const documentRoot = buildElement(DOM, null);
const documentListeners = {};
const document = {
    body: null,
    querySelectorAll: (selector) => documentRoot.querySelectorAll(selector),
    querySelector: (selector) => documentRoot.querySelectorAll(selector)[0] || null,
    getElementById: (elementId) =>
        descendantsInOrder(documentRoot).find((element) => element.id === elementId) || null,
    createElement: (tag) => new FakeElement(tag),
    addEventListener: (type, handler) => {
        (documentListeners[type] = documentListeners[type] || []).push(handler);
    },
    removeEventListener: (type, handler) => {
        const handlers = documentListeners[type] || [];
        const position = handlers.indexOf(handler);
        if (position !== -1) {
            handlers.splice(position, 1);
        }
    },
};
document.body = descendantsInOrder(documentRoot).find((element) => element.tagName === 'BODY');

const window = {
    addEventListener() {},
    __formSubmissions: [],
};
const location = {
    hash: '#mindmap',
    search: '?saved=__SAVED_DESCRIPTION_PATH__',
};
const history = { replaceState() {} };
const CSS = { escape: (value) => value };
const setTimeout = () => 0;

class URLSearchParams {
    constructor(query) {
        this.pairs = [];
        for (const pair of String(query || '').replace(/^\?/, '').split('&')) {
            if (!pair) continue;
            const [key, ...rest] = pair.split('=');
            this.pairs.push([decodeURIComponent(key), decodeURIComponent(rest.join('='))]);
        }
    }

    get(name) {
        const pair = this.pairs.find(([key]) => key === name);
        return pair === undefined ? null : pair[1];
    }
}

const fireElement = (element, type, event) => {
    for (const handler of element.handlers[type] || []) {
        handler(event || {});
    }
};
"""

_MINDMAP_DOM_DRIVER_JS = r"""
// ---- driver: what the user sees and does on the rendered dashboard ----
const assert = (condition, message) => {
    if (!condition) {
        throw new Error('mindmap harness assertion failed: ' + message);
    }
};

const allNodes = document.querySelectorAll('.dashboardMindmapNode');
assert(allNodes.length >= 9, 'the mindmap renders its goals as nodes');
const nodesByPath = new Map(allNodes.map((node) => [node.dataset.path, node]));
const visiblePaths = () => document.querySelectorAll('.dashboardMindmapNode')
    .filter((node) => !node.hidden).map((node) => node.dataset.path);
const breadcrumb = document.getElementById('dashboardMindmapBreadcrumb');
const breadcrumbTexts = () => Array.from(breadcrumb.children).map((element) => element.textContent);
const levelSelect = document.getElementById('dashboardMindmapLevelSelect');
const newGoalForm = document.querySelector('.dashboardMindmapNewGoalForm');
const newGoalButton = newGoalForm.querySelector('.dashboardMindmapNewGoal');

// The page opens from a description save — the redirect every save lands
// on — so the saved goal is open in the sidebar, and because it lives one
// level beneath the top one, the map has drilled into the area that holds
// it: only that area's children render, each without its own children,
// the traversed path leading back as a breadcrumb.
const placeholder = document.querySelector('.dashboardGoalDetailPlaceholder');
const detailBody = document.querySelector('.dashboardGoalDetailBody');
const detailName = document.querySelector('.dashboardGoalDetailName');
const detailState = document.querySelector('.dashboardGoalDetailState');
const detailBreadcrumbs = document.querySelector('.dashboardGoalDetail .dashboardBreadcrumbs');
const editForm = document.querySelector('.dashboardGoalDetail .dashboardFileForm');
const detailTextarea = editForm.querySelector('textarea[name="content"]');
assert(!detailBody.hidden && placeholder.hidden, 'a saved description re-opens its goal in the sidebar');
assert(detailName.textContent === 'roadmap-done-mindmap', 'the re-opened goal is the saved one');
assert(Array.from(detailBreadcrumbs.children).map((element) => element.textContent).join('|')
        === 'roadmap|›|dashboard-usability|›|roadmap-done-mindmap',
    'the sidebar breadcrumbs identify the goal by its repository-relative path');
assert(detailState.hidden, 'a planned goal carries no state tag');
assert(detailTextarea.value === 'Probe: planned mindmap goal.\n\nsize: 3\nsize: 5\n',
    'the description itself is the editable field, raw annotations included');
assert(!editForm.hidden, 'an existing description keeps its edit field');
assert(editForm.querySelector('input[name="path"]').value
        === 'roadmap/dashboard-usability/roadmap-done-mindmap/description.txt',
    'the edit field saves the goal\'s description file');
assert(editForm.querySelector('textarea[name="content"]').value
        === 'Probe: planned mindmap goal.\n\nsize: 3\nsize: 5\n',
    'the edit form saves the raw description, annotations included');
assert(visiblePaths().join('|') === [
    'roadmap/dashboard-usability/unified-project-tree',
    'roadmap/dashboard-usability/roadmap-done-mindmap',
    'roadmap/dashboard-usability/memory-and-candidate-priorities/candidate-evidence',
    'done/dashboard-usability/agent-session-history',
].join('|'),
    'the map shows only the sibling goals of the level the saved goal lives in:'
        + ' ' + visiblePaths().join('|'));
assert(breadcrumbTexts().join('|') === '‹ Level 2|›|dashboard-usability',
    'the traversed path leads as a breadcrumb: ' + breadcrumbTexts().join('|'));
assert(allNodes.filter((node) => node.classList.contains('dashboardMindmapOpen')).length === 1
        && nodesByPath.get('roadmap/dashboard-usability/roadmap-done-mindmap')
            .classList.contains('dashboardMindmapOpen'),
    'exactly the re-opened goal is marked open');
assert(document.body.classes.has('dashboardPlanningBoard'),
    'the planning view pins the page against touch scrolling while it is shown');

// The selected goal links the sessions of the last week whose titles name it.
const sessionsBlock = document.querySelector('.dashboardGoalSessions');
const sessionLinks = document.querySelectorAll('.dashboardGoalSessionList a');
assert(!sessionsBlock.hidden, 'a goal a recent session names shows its recent sessions');
assert(sessionLinks.length === 1, 'exactly the matching session renders for the selected goal');
assert(sessionLinks[0].getAttribute('href') === HARNESS_SESSION_URL,
    'the matching session links to its read-only history');
assert(sessionLinks[0].textContent === 'Recolor the roadmap-done-mindmap priority pills',
    'the link names the session it opens');
assert(nodesByPath.get('done/unrelated') === undefined
        && allNodes.find((node) => node.dataset.path.startsWith('done/unrelated')) === undefined,
    'a done goal of an area the roadmap no longer tracks never renders');

// Selecting the completed subgoal of the work-in-progress area.
const completedNode = nodesByPath.get('done/dashboard-usability/agent-session-history');
assert(completedNode !== undefined, 'a completed subgoal of a work-in-progress goal renders');
assert(!completedNode.draggable, 'a delivered subgoal cannot be dragged');
assert(completedNode.querySelector('.dashboardMindmapDeeper') === null,
    'a goal without subgoals carries no deeper control');
const unifiedNode = nodesByPath.get('roadmap/dashboard-usability/unified-project-tree');
assert(unifiedNode.querySelector('.dashboardMindmapDeeper') !== null,
    'a goal with subgoals carries its deeper control');
fireElement(completedNode, 'click');
assert(detailName.textContent === 'agent-session-history', 'selecting the completed subgoal opens it');
assert(!detailState.hidden && detailState.textContent === 'Completed',
    'a delivered subgoal is marked completed');
assert(detailTextarea.value === 'Probe: delivered session history.',
    'the completed subgoal shows the description it was delivered with');
assert(editForm.querySelector('input[name="path"]').value
        === 'done/dashboard-usability/agent-session-history/description.txt',
    'the completed subgoal\'s description stays editable');
assert(visiblePaths().join('|') === [
    'roadmap/dashboard-usability/unified-project-tree',
    'roadmap/dashboard-usability/roadmap-done-mindmap',
    'roadmap/dashboard-usability/memory-and-candidate-priorities/candidate-evidence',
    'done/dashboard-usability/agent-session-history',
].join('|'),
    'selecting a visible goal keeps the level the user is looking at');
assert(sessionsBlock.hidden, 'a goal no recent session names shows no sessions');

// The deeper control drills into one node's children, and the breadcrumb
// leads back up the traversed path.
fireElement(unifiedNode.querySelector('.dashboardMindmapDeeper'), 'click', { stopPropagation() {} });
assert(visiblePaths().join('|') === 'roadmap/dashboard-usability/unified-project-tree/description-paths',
    'the deeper control shows only that node\'s subgoals: ' + visiblePaths().join('|'));
assert(breadcrumbTexts().join('|') === '‹ Level 3|›|dashboard-usability|›|unified-project-tree',
    'the breadcrumb carries the whole traversed path: ' + breadcrumbTexts().join('|'));
const leafNode = nodesByPath.get('roadmap/dashboard-usability/unified-project-tree/description-paths');
fireElement(leafNode, 'click');
assert(detailName.textContent === 'description-paths', 'selecting the leaf goal opens it');

// The sidebar's breadcrumbs navigate the map's traversal: every goal
// segment is a link that drills the view into that goal, making it the
// current node with its children shown beneath it — the selected goal's
// own segment included, a goal without subgoals visibly blocked with its
// reason, and the sidebar keeping the selected goal open throughout.
const areaChildrenPaths = [
    'roadmap/dashboard-usability/unified-project-tree',
    'roadmap/dashboard-usability/roadmap-done-mindmap',
    'roadmap/dashboard-usability/memory-and-candidate-priorities/candidate-evidence',
    'done/dashboard-usability/agent-session-history',
];
const detailSegment = (name) => Array.from(detailBreadcrumbs.children)
    .find((element) => element.textContent === name);
assert(detailSegment('roadmap').tagName === 'SPAN'
        && detailSegment('dashboard-usability').tagName === 'BUTTON'
        && detailSegment('unified-project-tree').tagName === 'BUTTON',
    'every goal segment of the selected goal\'s path is a link');
const blockedLeaf = detailSegment('description-paths');
assert(blockedLeaf.tagName === 'BUTTON' && blockedLeaf.disabled === true
        && blockedLeaf.classList.contains('dashboardBreadcrumbBlocked')
        && blockedLeaf.getAttribute('title') === 'description-paths has no subgoals to show.',
    'the selected leaf, with no subgoals to traverse to, is visibly blocked with its reason');
fireElement(blockedLeaf, 'click');
assert(visiblePaths().join('|') === 'roadmap/dashboard-usability/unified-project-tree/description-paths',
    'the blocked segment navigates nowhere');
const areaJump = detailSegment('dashboard-usability');
assert(areaJump.getAttribute('title') === 'Show dashboard-usability\'s subgoals',
    'the root-level goal segment names the view it opens');
fireElement(areaJump, 'click');
assert(visiblePaths().join('|') === areaChildrenPaths.join('|'),
    'the root-level goal segment filters the view to that goal\'s children:'
        + ' ' + visiblePaths().join('|'));
assert(breadcrumbTexts().join('|') === '‹ Level 2|›|dashboard-usability',
    'the root-level goal is the current node the map shows the children of');
assert(detailName.textContent === 'description-paths',
    'the sidebar keeps the selected goal open while its breadcrumbs navigate the map');
const ancestorJump = detailSegment('unified-project-tree');
assert(ancestorJump.getAttribute('title') === 'Show unified-project-tree\'s subgoals',
    'the earlier goal segment names the view it opens');
fireElement(ancestorJump, 'click');
assert(visiblePaths().join('|') === 'roadmap/dashboard-usability/unified-project-tree/description-paths',
    'the earlier segment navigates back to the view where that goal was the current node');
assert(breadcrumbTexts().join('|') === '‹ Level 3|›|dashboard-usability|›|unified-project-tree',
    'the traversed path the segment returns to leads the map: ' + breadcrumbTexts().join('|'));

// A goal delivered but not yet accepted — its roadmap copy still in the
// plan, its done counterpart delivered — opens marked in progress, and
// its own breadcrumb segment drills the map into it.
fireElement(areaJump, 'click');
assert(visiblePaths().join('|') === areaChildrenPaths.join('|'),
    'the root-level goal segment returns to its filtered view');
fireElement(unifiedNode, 'click');
assert(detailName.textContent === 'unified-project-tree', 'selecting the in-progress goal opens it');
assert(!detailState.hidden && detailState.textContent === 'In progress',
    'a goal delivered but not yet accepted is marked in progress');
assert(visiblePaths().join('|') === areaChildrenPaths.join('|'),
    'selecting a visible goal keeps the view where it is');
assert(detailSegment('unified-project-tree').tagName === 'BUTTON',
    'the selected goal\'s own segment is a link when it has subgoals');
fireElement(detailSegment('unified-project-tree'), 'click');
assert(visiblePaths().join('|') === 'roadmap/dashboard-usability/unified-project-tree/description-paths',
    'the selected goal\'s own segment drills the map into that goal');
assert(detailName.textContent === 'unified-project-tree',
    'the sidebar keeps the selected goal open while the map drills into it');
const mapJump = Array.from(breadcrumb.children).find(
    (element) => element.tagName === 'BUTTON' && element.textContent === 'dashboard-usability');
assert(mapJump !== undefined, 'an ancestor of the traversed path is a map breadcrumb jump');
fireElement(mapJump, 'click');
assert(visiblePaths().join('|') === areaChildrenPaths.join('|'),
    'the map breadcrumb jump reopens the ancestor\'s children');
assert(breadcrumbTexts().join('|') === '‹ Level 2|›|dashboard-usability',
    'the traversed path shortens with the jump: ' + breadcrumbTexts().join('|'));

// The level selector shows every goal of one depth at once; the
// breadcrumb's leading control returns to it from a drill.
const backToLevel = breadcrumb.children[0];
assert(backToLevel.tagName === 'BUTTON' && backToLevel.textContent === '‹ Level 2',
    'the breadcrumb leads with the way back to the level view');
fireElement(backToLevel, 'click');
const levelTwoPaths = [
    'roadmap/dashboard-usability/unified-project-tree',
    'roadmap/dashboard-usability/roadmap-done-mindmap',
    'roadmap/dashboard-usability/memory-and-candidate-priorities/candidate-evidence',
    'done/dashboard-usability/agent-session-history',
    'roadmap/second-area/second-leaf',
    'roadmap/second-area/another-leaf',
];
assert(visiblePaths().join('|') === levelTwoPaths.join('|'),
    'the level view shows every level-2 goal across the areas: ' + visiblePaths().join('|'));
assert(breadcrumb.children.length === 0, 'the level view carries no traversed path');
assert(levelSelect !== null, 'the map carries its depth-level selector');
assert(Array.from(levelSelect.children).map((option) => option.value).join(',') === '1,2,3',
    'the selector offers the depth levels the tree reaches');
assert(levelSelect.value === '2', 'the selector shows the level the map is on');

// The root nodes drag into a new saved order, saving the roadmap's own
// area listing, and the save carries the level it happened at.
levelSelect.value = '1';
fireElement(levelSelect, 'change');
assert(visiblePaths().join('|') === 'roadmap/dashboard-usability|roadmap/second-area',
    'the selector shows the chosen level alone, without their children');
assert(newGoalButton.disabled === false
        && newGoalForm.querySelector('input[name="parent"]').value === 'roadmap',
    'at the top level the new-goal form creates a new area');
const areaFirst = nodesByPath.get('roadmap/dashboard-usability');
const areaSecond = nodesByPath.get('roadmap/second-area');
assert(areaFirst.draggable && areaSecond.draggable, 'the roadmap areas themselves are draggable');
const dragEvent = () => ({
    preventDefault() {},
    dataTransfer: { setData() {}, dropEffect: null, effectAllowed: null },
});
let submissionsBefore = window.__formSubmissions.length;
fireElement(areaSecond, 'dragstart', dragEvent());
fireElement(areaFirst, 'dragover', { ...dragEvent(), clientY: areaFirst.getBoundingClientRect().top });
assert(visiblePaths().join('|') === 'roadmap/second-area|roadmap/dashboard-usability',
    'the dragged area visibly takes its new position');
fireElement(areaSecond, 'dragend', dragEvent());
const rootCapture = window.__formSubmissions[window.__formSubmissions.length - 1];
assert(window.__formSubmissions.length === submissionsBefore + 1, 'the root drag posts the new order');
assert(rootCapture.action === HARNESS_GOAL_ORDER_URL, 'the root drag posts to the goal-order endpoint');
assert(rootCapture.values.path === 'roadmap/description.txt',
    'the root drag saves the roadmap\'s own area listing');
assert(rootCapture.values.order === 'second-area,dashboard-usability',
    'the posted order is the dragged order');
assert(rootCapture.values.level === '1' && rootCapture.values.focus === '',
    'the save carries the level it happened at');

// Dragging a listed goal at a deeper level saves its area's own
// description, and the save carries that level.
levelSelect.value = '2';
fireElement(levelSelect, 'change');
const childDragged = nodesByPath.get('roadmap/dashboard-usability/roadmap-done-mindmap');
const childReference = nodesByPath.get('roadmap/dashboard-usability/unified-project-tree');
submissionsBefore = window.__formSubmissions.length;
fireElement(childDragged, 'dragstart', dragEvent());
fireElement(childReference, 'dragover', { ...dragEvent(), clientY: childReference.getBoundingClientRect().top });
assert(visiblePaths().indexOf('roadmap/dashboard-usability/roadmap-done-mindmap')
        < visiblePaths().indexOf('roadmap/dashboard-usability/unified-project-tree'),
    'the dragged goal visibly takes its new position');
fireElement(childDragged, 'dragend', dragEvent());
const childCapture = window.__formSubmissions[window.__formSubmissions.length - 1];
assert(window.__formSubmissions.length === submissionsBefore + 1, 'the child drag posts the new order');
assert(childCapture.values.path === 'roadmap/dashboard-usability/description.txt',
    'the save targets the area description the dragged goal lists');
assert(childCapture.values.order === 'roadmap-done-mindmap,unified-project-tree',
    'the posted order is the dragged order');
assert(childCapture.values.level === '2' && childCapture.values.focus === '',
    'the save carries the level it happened at');

// The new-goal control: blocked on a level deeper than the top one,
// aimed at the drilled goal once the map is inside one.
assert(newGoalButton.disabled === true
        && newGoalButton.getAttribute('title') === 'Drill into a goal to create one beneath it.',
    'a level deeper than the top one blocks the new-goal control and explains itself');
fireElement(nodesByPath.get('roadmap/second-area').querySelector('.dashboardMindmapDeeper'),
    'click', { stopPropagation() {} });
assert(newGoalButton.disabled === false, 'the goal the map is drilled into takes new goals');
assert(newGoalForm.querySelector('input[name="parent"]').value === 'roadmap/second-area',
    'the new-goal form targets the drilled goal');
newGoalForm.querySelector('input[name="name"]').value = 'driver-created-goal';
submissionsBefore = window.__formSubmissions.length;
newGoalForm.submit();
const createCapture = window.__formSubmissions[window.__formSubmissions.length - 1];
assert(window.__formSubmissions.length === submissionsBefore + 1, 'the new-goal form posts once');
assert(createCapture.action === HARNESS_CREATE_URL, 'the new-goal form posts to the create-goal endpoint');
assert(createCapture.values.parent === 'roadmap/second-area'
        && createCapture.values.name === 'driver-created-goal',
    'the posted creation names the parent and the new goal');

// Marking goals for deletion: a checkbox on every roadmap goal, none on
// the delivered subgoal's node, and the delete control posts the marked
// selection at one click.
fireElement(breadcrumb.children[0], 'click');
const levelTwoAfterDrag = [
    'roadmap/dashboard-usability/roadmap-done-mindmap',
    'roadmap/dashboard-usability/unified-project-tree',
    'roadmap/dashboard-usability/memory-and-candidate-priorities/candidate-evidence',
    'done/dashboard-usability/agent-session-history',
    'roadmap/second-area/second-leaf',
    'roadmap/second-area/another-leaf',
];
assert(visiblePaths().join('|') === levelTwoAfterDrag.join('|'),
    'the level view returns after the drill');
const deleteButton = document.querySelector('.dashboardMindmapDelete');
const selectInputs = document.querySelectorAll('.dashboardMindmapSelect');
assert(selectInputs.length === 8, 'every roadmap goal renders a selection control');
const selectOf = (path) => selectInputs.find((input) => input.dataset.path === path);
assert(selectOf('done/dashboard-usability/agent-session-history') === undefined,
    'a delivered subgoal carries no selection control');
assert(deleteButton.disabled === true, 'with nothing marked the delete control is blocked');
assert(deleteButton.getAttribute('title') === 'Select at least one goal to delete.',
    'the blocked delete control explains itself');
const unifiedSelect = selectOf('roadmap/dashboard-usability/unified-project-tree');
const roadmapDoneSelect = selectOf('roadmap/dashboard-usability/roadmap-done-mindmap');
const clickSelect = (input) => fireElement(input, 'click', { stopPropagation() {} });
clickSelect(unifiedSelect);
assert(unifiedSelect.checked === true
        && nodesByPath.get('roadmap/dashboard-usability/unified-project-tree')
            .classList.contains('dashboardMindmapSelected'),
    'a marked goal is visibly selected');
assert(deleteButton.disabled === false && deleteButton.textContent.includes('(1)'),
    'the delete control is available once a goal is marked');
clickSelect(unifiedSelect);
assert(unifiedSelect.checked === false
        && !nodesByPath.get('roadmap/dashboard-usability/unified-project-tree')
            .classList.contains('dashboardMindmapSelected'),
    'unmarking clears the selection');
assert(deleteButton.disabled === true, 'the delete control blocks again with nothing marked');
clickSelect(unifiedSelect);
clickSelect(roadmapDoneSelect);
submissionsBefore = window.__formSubmissions.length;
fireElement(deleteButton, 'click');
const deleteCapture = window.__formSubmissions[window.__formSubmissions.length - 1];
assert(window.__formSubmissions.length === submissionsBefore + 1,
    'the delete control posts the marked selection at one click');
assert(deleteCapture.action === HARNESS_DELETE_URL, 'the deletion posts to the delete-goals endpoint');
assert(deleteCapture.values.paths
        === 'roadmap/dashboard-usability/roadmap-done-mindmap,roadmap/dashboard-usability/unified-project-tree',
    'the posted deletion names exactly the marked goals');
assert(deleteCapture.values.level === '2' && deleteCapture.values.focus === '',
    'the deletion carries the level it happened at');

// Touch input orders the same goals the mouse drags order: the drag
// lifts once the finger moves past a small slop — from then on it
// blocks the page's scrolling — and it lands the reorder and posts
// the order where the finger releases; a tap without movement keeps
// the native click path that selects the goal; a cancelled or
// scroll-losing gesture posts nothing, and the page's scrolling
// returns once every gesture has ended.
const documentTouch = (type, touch, cancelable) => {
    const event = {
        touches: [touch],
        changedTouches: [touch],
        cancelable: cancelable === undefined ? true : cancelable,
        preventDefault() { this.prevented = true; },
    };
    for (const handler of documentListeners[type] || []) {
        handler(event);
    }
    return event;
};
const realDateNow = Date.now;
let harnessNow = realDateNow() + 500;
Date.now = () => harnessNow;
const secondLeafNode = nodesByPath.get('roadmap/second-area/second-leaf');
const anotherLeafNode = nodesByPath.get('roadmap/second-area/another-leaf');
secondLeafNode.style.top = '200px';
anotherLeafNode.style.top = '300px';
assert(secondLeafNode.draggable && anotherLeafNode.draggable,
    'the second area\'s listed leaves are draggable');
const anotherLeafFirst = () => visiblePaths().indexOf('roadmap/second-area/another-leaf')
    < visiblePaths().indexOf('roadmap/second-area/second-leaf');
assert(!anotherLeafFirst(), 'the leaves start in their listed order');
const tapTouch = { identifier: 20, clientX: 10, clientY: 315 };
fireElement(anotherLeafNode, 'touchstart', { changedTouches: [tapTouch] });
const tapEnd = documentTouch('touchend', tapTouch);
assert(!tapEnd.prevented, 'a plain tap keeps the default click path');
fireElement(anotherLeafNode, 'click');
assert(detailName.textContent === 'another-leaf',
    'a tap selects the goal exactly as a mouse click does');
submissionsBefore = window.__formSubmissions.length;
const dragTouch = { identifier: 21, clientX: 10, clientY: 315 };
fireElement(anotherLeafNode, 'touchstart', { changedTouches: [dragTouch] });
const nudgeMove = documentTouch('touchmove', { ...dragTouch, clientY: 313 });
assert(!nudgeMove.prevented && !anotherLeafFirst(),
    'a finger moving within the slop drags nothing and blocks no scrolling yet');
const dragMove = documentTouch('touchmove', { ...dragTouch, clientY: 210 });
assert(dragMove.prevented && anotherLeafFirst(),
    'the lifted drag blocks the page\'s scrolling and visibly reorders the goal');
const dragEnd = documentTouch('touchend', { ...dragTouch, clientY: 210 });
assert(dragEnd.prevented, 'the completed drag suppresses the click a drag would fire');
const touchCapture = window.__formSubmissions[window.__formSubmissions.length - 1];
assert(window.__formSubmissions.length === submissionsBefore + 1,
    'the touch drag posts the new order');
assert(touchCapture.action === HARNESS_GOAL_ORDER_URL,
    'the touch drag posts to the goal-order endpoint');
assert(touchCapture.values.path === 'roadmap/second-area/description.txt',
    'the touch drag saves the dragged leaf\'s area listing');
assert(touchCapture.values.order === 'another-leaf,second-leaf',
    'the posted order is the order the finger left');
assert(touchCapture.values.level === '2' && touchCapture.values.focus === '',
    'the touch save carries the level it happened at');
fireElement(secondLeafNode, 'click');
assert(detailName.textContent === 'another-leaf',
    'a click right after a completed touch drag opens nothing, as after a mouse drag');
const strayMove = documentTouch('touchmove', { identifier: 22, clientX: 10, clientY: 100 });
assert(!strayMove.prevented, 'after the gesture the page scrolls again');
assert((documentListeners['touchmove'] || []).length === 0,
    'the ended drag detaches its touch listeners');
const cancelTouch = { identifier: 23, clientX: 10, clientY: 210 };
fireElement(secondLeafNode, 'touchstart', { changedTouches: [cancelTouch] });
documentTouch('touchmove', { ...cancelTouch, clientY: 190 });
documentTouch('touchcancel', cancelTouch);
assert(window.__formSubmissions.length === submissionsBefore + 1,
    'a cancelled gesture posts no order');
const scrollTouch = { identifier: 24, clientX: 10, clientY: 210 };
fireElement(secondLeafNode, 'touchstart', { changedTouches: [scrollTouch] });
const scrollMove = documentTouch('touchmove', { ...scrollTouch, clientY: 170 }, false);
assert(!scrollMove.prevented && window.__formSubmissions.length === submissionsBefore + 1,
    'a gesture the browser already gave to scrolling cancels the drag without saving');
assert((documentListeners['touchmove'] || []).length === 0,
    'the scroll-losing gesture detaches its touch listeners');
Date.now = realDateNow;

// The improving page's candidate lists share the same touch drag: a
// finger reorders a rule candidate the same way, and the save button
// posts the order the finger left.
const candidateForm = document.querySelectorAll('.dashboardCandidateForm')
    .find((form) => form.querySelectorAll('.dashboardCandidate').length === 2);
assert(candidateForm !== undefined, 'the improving page renders a candidates list with two candidates');
const candidateList = candidateForm.querySelector('.dashboardCandidateList');
const firstCandidate = candidateList.children[0];
const draggedCandidateItem = candidateList.children[1];
assert(firstCandidate.dataset.candidateIndex === '0'
        && draggedCandidateItem.dataset.candidateIndex === '1',
    'the candidates render in their listed order');
firstCandidate.style.top = '400px';
draggedCandidateItem.style.top = '500px';
const candidateTouch = { identifier: 25, clientX: 10, clientY: 515 };
fireElement(draggedCandidateItem, 'touchstart', { changedTouches: [candidateTouch] });
const candidateMove = documentTouch('touchmove', { ...candidateTouch, clientY: 405 });
const candidateEnd = documentTouch('touchend', { ...candidateTouch, clientY: 405 });
assert(candidateMove.prevented && candidateEnd.prevented
        && candidateList.children[0] === draggedCandidateItem
        && candidateList.children[1] === firstCandidate,
    'the touch-dragged candidate visibly takes its new position');
fireElement(candidateForm, 'submit');
candidateForm.submit();
const candidateCapture = window.__formSubmissions[window.__formSubmissions.length - 1];
assert(candidateCapture.values.path
        === 'roadmap/dashboard-usability/memory-and-candidate-priorities/candidates.md',
    'the touch-dragged order saves to the candidates file the list belongs to');
assert(candidateCapture.values.order === '1,0',
    'the posted candidate order is the order the finger left');

// The landing view's mode summaries open their modes at a click, a goal
// in progress opens the mindmap with its own description, and the pages'
// links open the overview, the sub pages, and back.
const modeSummaries = document.querySelectorAll('.dashboardModeSummary');
assert(modeSummaries.length === 3, 'the overview renders the three mode summaries');
const activeSectionIds = () => document.querySelectorAll('.dashboardSection')
    .filter((section) => section.classList.contains('active'))
    .map((section) => section.id);
for (const mode of modeSummaries) {
    fireElement(mode, 'click');
    assert(activeSectionIds().join() === mode.dataset.section,
        'a click on the ' + mode.querySelector('.dashboardModeTitle').textContent
            + ' summary opens ' + mode.dataset.section);
}
assert(!document.body.classes.has('dashboardPlanningBoard'),
    'another mode frees the page\'s touch scrolling');
const wipGoalButton = document.querySelector('.dashboardModeGoal');
assert(wipGoalButton !== null, 'the planning summary lists the goals in progress');
fireElement(wipGoalButton, 'click', { stopPropagation() {} });
assert(activeSectionIds().join() === 'mindmap',
    'a goal in progress opens the planning mindmap');
assert(document.body.classes.has('dashboardPlanningBoard'),
    'the planning mindmap pins the page against touch scrolling');
assert(detailName.textContent === wipGoalButton.textContent,
    'the goal in progress opens with its own description in the sidebar');
assert(visiblePaths().join('|') === 'roadmap/second-area|roadmap/dashboard-usability',
    'opening a goal the current level hides shows the level it lives in, in the dragged order');
const driverSectionLinks = Array.from(document.querySelectorAll('.dashboardSectionLink'));
const sectionOf = (element) => {
    let node = element;
    while (node !== null && !node.classes.has('dashboardSection')) node = node.parentNode;
    return node;
};
const linkInside = (sectionId, target) => driverSectionLinks.find(
    (link) => link.dataset.section === target
        && sectionOf(link) !== null && sectionOf(link).id === sectionId);
assert(linkInside('mindmap', 'overview') !== null
        && linkInside('sessions', 'overview') !== null
        && linkInside('memory', 'overview') !== null,
    'every mode page links back to the overview');
const prioritiesLink = linkInside('mindmap', 'priorities');
assert(prioritiesLink !== null,
    'the planning page links the top priorities');
fireElement(prioritiesLink, 'click');
assert(activeSectionIds().join() === 'priorities',
    'the link opens the top priorities page');
assert(!document.body.classes.has('dashboardPlanningBoard'),
    'the top priorities page frees the page\'s touch scrolling');
const prioritiesBack = linkInside('priorities', 'mindmap');
assert(prioritiesBack !== null, 'the top priorities page links back to the planning page');
fireElement(prioritiesBack, 'click');
assert(activeSectionIds().join() === 'mindmap',
    'the back link returns to the planning page');
assert(document.body.classes.has('dashboardPlanningBoard'),
    'returning to the planning page pins the page against touch scrolling again');
const rulesLink = linkInside('memory', 'rules');
assert(rulesLink !== null, 'the improving page links the rules page');
fireElement(rulesLink, 'click');
assert(activeSectionIds().join() === 'rules',
    'the link opens the rules page');
const rulesBack = linkInside('rules', 'memory');
assert(rulesBack !== null, 'the rules page links back to the improving page');
fireElement(rulesBack, 'click');
assert(activeSectionIds().join() === 'memory',
    'the back link returns to the improving page');
const overviewBack = linkInside('memory', 'overview');
assert(overviewBack !== null, 'the improving page links back to the overview');
fireElement(overviewBack, 'click');
assert(activeSectionIds().join() === 'overview',
    'the back link returns to the overview');
console.log(JSON.stringify({
    rootPath: rootCapture.values.path,
    rootOrder: rootCapture.values.order,
    childPath: childCapture.values.path,
    childOrder: childCapture.values.order,
    touchPath: touchCapture.values.path,
    touchOrder: touchCapture.values.order,
    createParent: createCapture.values.parent,
    createName: createCapture.values.name,
    deletePaths: deleteCapture.values.paths,
}));
"""


class OrchestrationDashboardEndToEndTests(TestCase):
    """The orchestration dashboard serves one page per view to the
    designated admin account, opened from the overview: a deployment
    without the flag serves nothing of it, every other account is
    denied, and the admin landing page links the dashboard only where
    the deployment serves it. The overview is three mode summaries, a
    click anywhere on one opening its mode's page: planning the goals
    in progress in the priority order the roadmap's own listing gives
    them, each name painted with its mindmap priority color and each
    followed by its top subgoals in the priority order its own
    description's subgoal lines give them — a subgoal in progress
    emphasized, one delivered dimmed, an unlisted one muted — each
    name opening the mindmap on its own goal; operational the
    day-fresh sessions — the running ones marked live — each opening
    its read-only history, beside
    the line the agents' steering currently carries, nothing at all
    while no steering exists; improving the rule candidates as open
    points of criticism, nothing while none exist, beside the newest
    entry of every recently written scratchpad and lessons file — its
    first characters — so the user sees at a glance what the agents
    ran into and how they keep their notes; and a summary whose source
    holds nothing renders nothing, no counts and no placeholder text
    anywhere. Every mode page carries the way back to the overview,
    and the sub pages the way back to the mode page that links them —
    the planning page linking the top priorities, the improving page
    the rules and the agents — and the sidebar with links to every
    page is gone. Every displayed file — a goal's description, a
    memory ladder file, a rule, an agent definition, a context file —
    is always in edit mode: its content sits in the editable field
    with the save button beside it, no separate read-only display and
    no disclosure to open first.

    The planning page's mindmap shows the roadmap the user plans
    with, one level at a time so it fits the screen: every roadmap
    area a top-level node with its goals beneath it — never a
    roadmap/ or done/ root node — a goal that also exists under
    done/ marked in progress, the goals delivered beneath that
    goal's done counterpart hanging beneath it as completed subgoals,
    and a done area the roadmap no longer tracks rendered nowhere; a
    directory without its own description no node but its goals
    spliced beneath their nearest goal ancestor. The depth-level
    selector shows every goal of one depth at once, each node
    without its children, the areas of the top level by default; the
    deeper button beside a node shows only that node's subgoals, and
    the traversed path leads back as a breadcrumb whose segments and
    leading level control return to any level of it; the save of a
    drag or a deletion carries the level and drill focus it happened
    at, so the reloaded map reopens the same slice. Selecting a node
    opens its description as the editable field it always is in the
    sidebar beside the map with breadcrumbs that identify its
    repository-relative path and navigate the map's traversal — every
    goal segment drilling the view into that goal, making it the
    current node with its children shown beneath it, the selected
    goal's own segment included, a goal without subgoals visibly
    blocked with its reason — the
    page ships every goal's details as one payload so selection needs
    no reload — and the sidebar saves edits to the description file
    and re-opens the saved goal, while descriptions the map does not
    show are rejected as undisplayed. A node's size is its goal's
    descendant count unless a valid standalone 'size: N' line
    overrides it, and its color is its priority, the order of the
    subgoal lines in the listing description — the roadmap's own
    description.txt for the areas, the level-1 description.txt
    beneath it. Dragging a listed goal — or a listed area, whose
    root nodes drag like any other — saves its new order by
    rewriting only those subgoal or area-listing lines — each moved
    whole, every other line preserved, STEERING.md and every other
    file untouched — and the saved order drives the node colors
    after reload; a path outside the displayed level-1 descriptions
    and the roadmap's own listing, or an order that does not match
    the goals it lists, is rejected without writing anything. The
    new-goal form creates a child goal beneath the goal the map is
    drilled into, or a new area at the top level: a new directory
    with its own empty description, listed by a subgoal line
    appended to the parent's own description — creating that
    listing for the roadmap's areas or a goal without one — and the
    redirect opens the new goal in the sidebar; a parent outside the
    roadmap's goals, or a name that is not one safe unused directory
    segment, is rejected without creating anything. Every roadmap
    goal carries the selection control deletion needs and marking
    goals visibly distinguishes them — a delivered subgoal carries
    none, because the plan cannot delete its own history — and with
    at least one goal marked the delete control wakes and removes
    the marked selection at one click, subgoals included. Deleting
    the marked selection removes each selected goal's directory from
    the roadmap, subgoals and every file beneath it included — a
    goal also under done/ losing only its roadmap copy, its
    delivered record kept — and the subgoal-list lines that name
    them leave the listing description's plan text, the roadmap's
    own area listing included, so the deleted goals leave the plan —
    a deleted work-in-progress goal's delivered record surfacing
    under its area as a completed subgoal, the history the map
    keeps; a selection that names no goal, a delivered record, a
    file, or anything outside the roadmap's goal directories is
    rejected without deleting anything.

    The operational page combines the steering edit at its top with
    the machine's running sessions, the parked-questions queue, the
    prompt form, and the session listing: the
    steering form's save edits
    that repository's STEERING.md and lands back on the page; the
    running sessions are the live OpenCode server's report of which
    sessions run right now and what each works on — title, agent,
    model, and the tokens consumed, each opening the same read-only
    history the listing opens, a running session of another
    repository rendering nowhere; the parked-questions queue follows
    them, listing every open 'Parked question:' line of the roadmap
    goals' scratchpads and the roadmap's own ideas.md — the marker
    the devops agent leaves when a prompt is too vague to interpret,
    a decided one rewritten 'Resolved question:' and gone — the most
    recently written file first, each row opening the mindmap on the
    goal that holds it, an ideas row linking none, and, when a
    day-fresh session's last message states the question, carrying
    the reply link that opens the prompt form with that session
    chosen; no parked question leaves the queue quiet; the prompt
    form follows the queue, offering a new session and every
    day-fresh one as its target, an idle one resuming with the
    prompt: a prompt to a new session has the server create it in
    the working repository — under the title the form carries and
    the agent its picker names, the repository's agent definitions,
    both of which the create leaves out when the form carries
    neither — and deliver the typed text, a prompt to a named
    session delivers the text without creating anything, both
    landing back
    on the page with the confirmation naming the session the prompt
    reached and the new session joining the running ones — and the
    listing beneath carries
    the repository's day-fresh sessions, newest first
    and concise — no session id, agent, model, or message count
    among its columns, the created and updated fields nothing but
    the clock time, and each row's bounded summary of the session's
    agent-relevant text — prompts and assistant replies, never the
    tool or internal parts — with the control beneath it, present
    exactly when the repository holds older sessions, widening the
    listing to every recorded session and carrying its own control
    back to the day-fresh one. The token usage follows the listing:
    the day's, the calendar week's, and the calendar month's token
    figures and cost, each the statistics the server totals for that
    range of the deployment's local time, beside the signed-in
    workspace's usage limits — every Go meter's fill with when it
    resets, the meter that has limited the account saying so, and
    the budgets' spends — and a server that does not answer leaves
    every live block showing its unreachable state while the page
    keeps working, a prompt it cannot take answered the same way:
    the error note says the prompt went nowhere, a server that
    rejects a prompt because its session no longer exists says so
    too, and a prompt of nothing but whitespace is not sent at all.
    Every goal's view links the sessions
    of the last week whose titles name that goal, newest first and
    each opening its read-only history: a session older than the
    listing's day but inside that week still links from its goal, a
    week-stale one links from nowhere, and opening a session from
    the listing or from its goal shows its complete message history,
    every message type and part in message order, with the session's
    and the messages' agent identity. A session of another
    repository, an unknown id, and a session with no messages cannot
    leak or break: the first two answer not found, the third renders
    a clear empty history, and a machine with no OpenCode database
    keeps the dashboard usable with an empty session listing. Session
    data is local storage, never a repository file, and stays
    read-only.

    The improving page leads with the idea capture: a text the user
    types and saves appends as one new '## '-headed entry to the
    roadmap's own ideas.md — created by the first capture, the idea's
    first line the entry's heading and its remaining lines the body,
    the text stored verbatim — and the captured ideas list beneath the
    form shows every stored entry for later review, newest last, a
    repository that captured none listing nothing for them; a text of
    nothing but whitespace is answered with the validation message
    rather than stored. The delivered root goals of done/ follow,
    each with the description of its delivered work as the editable
    field it always is — the raw text, attribution line included, so
    editing that line moves the item in the view's order — the
    read-only histories of the sessions its standalone 'Sessions:'
    line names, an id this machine holds no recorded session of
    quietly absent, the items whose attributed sessions are the most
    recent first and the ones naming no recorded session following by
    their files' last modification time; its delivered subgoals nest
    collapsed inside it, in the order its own description lists them,
    each opening to its own description; and the memory ladder files
    — the scratchpad, lessons, and candidates files beneath roadmap/
    and done/ — place themselves under the goal they belong to, a
    file whose goal no done item carries staying in the view's own
    trailing list, every one always in edit mode. The view also
    promotes every candidates.md's rule candidates into its own
    always-visible draggable list — a candidates.md without
    candidates rendering nothing for them — so reordering needs no
    file disclosure; saving a reordered list rewrites only that
    candidates.md file, the other files' candidate order and
    STEERING.md stay as they were, and a path outside the displayed
    candidates.md files is rejected. The improving page's rules page
    shows the version log rules.md first, then every rule in rules/,
    and the agents page the agent definitions beside the context
    files agents read, every file always in edit mode. The planning
    page's top-priorities page lists the rules and rule candidates
    marked as needing extra attention for the current planning,
    identified as such, while the rules page and the improving page's
    candidate lists keep showing every item: every rule file in
    rules/ and every candidate row carries its marking checkbox, the
    rules.md version log none, because a log is not a rule. Marking
    writes a standalone 'priority: current' line into the rule's
    file or the candidate's own section, so the mark lives with its
    text and every editable field keeps it editable; the redirect
    returns to the section the marked row lives in, the section's
    rows render their checkboxes in the saved state, and unmarking
    from the top-priorities page removes the item from it. The
    existing candidates.md reorder keeps its contract with a mark
    present: the marked section moves whole with its line, every
    other byte preserved. A mark outside the rule files in rules/ —
    the version log, another displayed file, a missing file, a path
    outside the repository — or a candidate name the file does not
    hold exactly once is rejected without writing anything. Saving an
    edited displayed file rewrites that file and shows the updated
    content with a confirmation on reload, while paths that name no
    existing displayed file — missing, undisplayed, or outside the
    repository — are rejected without creating or changing anything.
    A repository with no roadmap goal descriptions renders the
    mindmap empty, and a repository whose roadmap goals all lost
    their done counterparts keeps rendering them as planned. The
    mindmap also works in a real browser's document: the served
    markup builds one labeled, correctly nested node per goal, so
    nothing is swallowed or misplaced; opening the page straight
    onto the mindmap — the view every drag's save lands on — shows
    one level at a time, the saved description's goal opened in the
    sidebar with only its level's siblings rendered and the
    traversed path leading back as a breadcrumb; the deeper button
    shows only that node's subgoals, a node without subgoals carries
    none, the depth-level selector shows every goal of one depth,
    and the breadcrumb's segments and leading level control lead
    back up the traversed path; selecting a node fills the sidebar
    with its breadcrumbs and description field, whose segments
    navigate the map's traversal — the root-level goal segment
    filtering the view to that goal's children, an earlier segment
    returning to the view where that goal was the current node, the
    selected goal's own segment drilling the map into that goal as
    well, and a goal without subgoals visibly blocked with its
    reason; dragging a listed area or goal
    visibly moves it, posts its order — the areas into the roadmap's
    own listing — and each order round-trips into the listing
    description's lines, driving the node colors after reload while
    every other line and STEERING.md stay untouched; the same drag
    works with touch input, lifting past the finger's slop, blocking
    the page's scrolling while it lasts, saving the order where the
    finger releases, a plain tap keeping the click path that selects
    the goal and a cancelled or scroll-losing gesture saving nothing,
    and the improving page's candidate lists sharing the same touch
    reordering; the new-goal form posts the drilled goal as its
    parent, blocked with an explanation on a level deeper than the
    top one. Marking a roadmap goal's checkbox visibly selects it and
    wakes the blocked delete control — a delivered subgoal carries no
    checkbox — and the delete control posts the marked selection at
    one click, whose deletion round-trips: the marked goals'
    directories and their subgoals vanish from the roadmap, the
    area's plan text loses their entries, their done records stay —
    a deleted work-in-progress goal's delivered record surfacing as
    a completed subgoal — and the reloaded map renders the plan
    without them; and the pages' links work in the same document —
    a mode summary opening its mode, a goal in progress opening the
    mindmap on its description, the planning page linking the top
    priorities and the improving page the rules, each page's back
    link returning to the page that leads it."""

    def _scratch_working_repo(self, repo_root):
        """A miniature working repository with one recognizable artefact per
        dashboard section — including the memory ladder's scratchpad,
        lessons, and three candidates.md files: two whose candidate order
        the journey reorders and one with no candidates yet, the
        roadmap-only second area carrying a scratchpad the memory view
        keeps in its own list of files no done root carries. Its planning
        mindmap exercises every relationship the map renders: the
        roadmap's own area listing that drag-orders the top-level nodes,
        a roadmap area that also exists under done/ — work in progress —
        with one subgoal delivered under it (a done-only directory),
        one subgoal delivered but not accepted (directories under both
        roots), a spliced goal beneath a container without its own
        description, a second area with its own drag-ordered pair, a
        done area the roadmap no longer tracks, and every size
        annotation the mindmap honors, ignores, or strips from prose.
        Its done/ root carries
        the deliveries the memory view orders: one attributing recent
        sessions through its 'Sessions:' line, one attributing older
        sessions beside an id this machine never recorded, and two
        naming no sessions whose files the fixture dates apart —
        standing in for the canonical working repository a production
        deployment reports on. Its scratchpads park the questions the
        operational page's queue lists under the 'Parked question:'
        marker: one goal's thread parks beside a resolved line the
        queue leaves out, another parks the question the
        message-filled session's last message states — the row the
        reply link belongs to — and a delivered goal's scratchpad
        parks one the queue never reaches."""
        (repo_root / "roadmap" / "dashboard-usability").mkdir(parents=True)
        (repo_root / "roadmap" / "description.txt").write_text(
            "Probe: the roadmap's own area listing, drag-ordered from the top level.\n\n"
            "- [ ] dashboard-usability\n"
            "- [ ] second-area\n"
        )
        (repo_root / "roadmap" / "dashboard-usability" / "description.txt").write_text(
            "Probe: freshly designed untracked roadmap area with drag-ordered subgoals.\n\n"
            "Subgoals:\n"
            "- [ ] unified-project-tree\n"
            "- [ ] roadmap-done-mindmap\n"
            "\n"
            "size: 9\n"
        )
        (repo_root / "roadmap" / "dashboard-usability" / "unified-project-tree").mkdir()
        (repo_root / "roadmap" / "dashboard-usability" / "unified-project-tree" / "description.txt").write_text(
            "Probe: planned unified project tree.\n\nsize: 0\n"
        )
        (repo_root / "roadmap" / "dashboard-usability" / "unified-project-tree" / "description-paths").mkdir()
        (repo_root / "roadmap" / "dashboard-usability" / "unified-project-tree" / "description-paths" / "description.txt").write_text(
            "Probe: leaf goal under the unified tree."
        )
        (repo_root / "roadmap" / "dashboard-usability" / "roadmap-done-mindmap").mkdir()
        (repo_root / "roadmap" / "dashboard-usability" / "roadmap-done-mindmap" / "description.txt").write_text(
            "Probe: planned mindmap goal.\n\nsize: 3\nsize: 5\n"
        )
        (repo_root / "roadmap" / "second-area").mkdir()
        (repo_root / "roadmap" / "second-area" / "description.txt").write_text(
            "Probe: second roadmap area.\n\nSubgoals:\n- [ ] second-leaf\n- [ ] another-leaf\n"
        )
        (repo_root / "roadmap" / "second-area" / "second-leaf").mkdir()
        (repo_root / "roadmap" / "second-area" / "second-leaf" / "description.txt").write_text(
            "Probe: leaf of the second area."
        )
        (repo_root / "roadmap" / "second-area" / "second-leaf" / "scratchpad.md").write_text(
            "Probe: scratchpad of a goal no done root carries.\n\n"
            "## 2026-11-26 — Probe parked question thread\n"
            "- Parked question: should the second leaf fold its probe"
            " into the area?\n"
        )
        (repo_root / "roadmap" / "second-area" / "another-leaf").mkdir()
        (repo_root / "roadmap" / "second-area" / "another-leaf" / "description.txt").write_text(
            "Probe: another leaf of the second area."
        )
        (repo_root / "done" / "dashboard-usability").mkdir(parents=True)
        (repo_root / "done" / "dashboard-usability" / "description.txt").write_text(
            "Probe: delivered dashboard usability groundwork.\n\n"
            "Subgoals:\n"
            "- [x] unified-project-tree\n"
            "- [x] agent-session-history\n"
        )
        (repo_root / "done" / "dashboard-usability" / "unified-project-tree").mkdir()
        (repo_root / "done" / "dashboard-usability" / "unified-project-tree" / "description.txt").write_text(
            "Probe: delivered unified tree."
        )
        (repo_root / "done" / "dashboard-usability" / "agent-session-history").mkdir()
        (repo_root / "done" / "dashboard-usability" / "agent-session-history" / "description.txt").write_text(
            "Probe: delivered session history."
        )
        (repo_root / "done" / "dashboard-usability" / "agent-session-history" / "scratchpad.md").write_text(
            "## 2026-11-21 — Probe delivered parked thread\n"
            "- Parked question: does the delivered history keep its"
            " probe sessions?\n"
        )
        (repo_root / "done" / "unrelated-done-area" / "stray-delivered").mkdir(parents=True)
        (
            repo_root / "done" / "unrelated-done-area" / "stray-delivered" / "description.txt"
        ).write_text("Probe: delivered goal of an area the roadmap no longer tracks.")
        (repo_root / "done" / "recent-delivery").mkdir()
        (repo_root / "done" / "recent-delivery" / "description.txt").write_text(
            "Probe: delivered with attributed sessions.\n\n"
            "Sessions: ses_emptyprobe, ses_goalprobe\n"
        )
        (repo_root / "done" / "older-delivery").mkdir()
        (repo_root / "done" / "older-delivery" / "description.txt").write_text(
            "Probe: delivered with one recorded and one unknown session.\n\n"
            "Sessions: ses_nosuchsession, ses_oldprobe\n"
        )
        (repo_root / "done" / "no-sessions-recent").mkdir()
        (repo_root / "done" / "no-sessions-recent" / "description.txt").write_text(
            "Probe: delivered work whose files changed recently.\n"
        )
        (repo_root / "done" / "no-sessions-older").mkdir()
        (repo_root / "done" / "no-sessions-older" / "description.txt").write_text(
            "Probe: delivered work whose files changed longer ago.\n"
        )
        unattributed_file_times = {
            repo_root / "done" / "no-sessions-recent" / "description.txt": time.time() - 3 * 3600,
            repo_root / "done" / "no-sessions-older" / "description.txt": time.time() - 2 * 86400,
        }
        for unattributed_file, file_time in unattributed_file_times.items():
            os.utime(unattributed_file, (file_time, file_time))
        (repo_root / "roadmap" / "dashboard-usability" / "unified-project-tree" / "scratchpad.md").write_text(
            "Probe: scratchpad of the planned goal.\n\n"
            "## 2026-11-27 — Probe earlier parked thread\n"
            "- Parked question: should the earlier probe thread keep"
            " its probe shape?\n"
            "- Resolved question: the earlier probe thread keeps its probe shape.\n\n"
            "## 2026-11-28 — Probe planned-goal thread\n"
            "- Parked question: which probe colour should the planned"
            " goal's pills carry?\n"
        )
        parked_file_times = {
            repo_root / "roadmap" / "second-area" / "second-leaf" / "scratchpad.md": time.time() - 1 * 3600,
            repo_root / "roadmap" / "dashboard-usability" / "unified-project-tree" / "scratchpad.md": time.time() - 2 * 3600,
            repo_root / "done" / "dashboard-usability" / "agent-session-history" / "scratchpad.md": time.time() - 30 * 3600,
        }
        for parked_file, file_time in parked_file_times.items():
            os.utime(parked_file, (file_time, file_time))
        (repo_root / "roadmap" / "dashboard-usability" / "lessons.md").write_text(
            "Probe: lesson distilled from the dashboard usability goals.\n\n"
            "## 2026-11-28 — Probe groundwork lesson\n"
            "- Probe lesson body.\n\n"
            "## 2026-11-29 — Probe latest lesson\n"
            "- Probe newest lesson body.\n"
        )
        (repo_root / "done" / "dashboard-usability" / "lessons.md").write_text(
            "## 2026-11-20 — Probe delivered lesson\n"
            "- Probe delivered lesson body.\n"
        )
        older_lessons_time = time.time() - 5 * 86400
        os.utime(
            repo_root / "done" / "dashboard-usability" / "lessons.md",
            (older_lessons_time, older_lessons_time),
        )
        (repo_root / "roadmap" / "dashboard-usability" / "memory-and-candidate-priorities").mkdir()
        (repo_root / "roadmap" / "dashboard-usability" / "memory-and-candidate-priorities" / "candidates.md").write_text(
            "# memory-and-candidate-priorities candidates\n\n"
            "## Probe first candidate\n"
            "- Pattern: probe pattern one.\n"
            "- Evidence: PR 40.\n\n"
            "## Probe second candidate\n"
            "- Pattern: probe pattern two.\n"
            "- Evidence: PR 41.\n"
        )
        (repo_root / "roadmap" / "dashboard-usability" / "memory-and-candidate-priorities" / "candidate-evidence").mkdir()
        (repo_root / "roadmap" / "dashboard-usability" / "memory-and-candidate-priorities" / "candidate-evidence" / "description.txt").write_text(
            "Probe: goal spliced beneath an unordered container."
        )
        (repo_root / "done" / "dashboard-usability" / "candidates.md").write_text(
            "## Delivered probe candidate\n"
            "- Pattern: delivered probe pattern.\n"
        )
        (repo_root / "roadmap" / "dashboard-usability" / "unified-project-tree" / "candidates.md").write_text(
            "Probe: candidates file with no candidates yet.\n"
        )
        (repo_root / "rules.md").write_text("Probe: version log of the rules.")
        (repo_root / "rules").mkdir()
        (repo_root / "rules" / "probe-rule.md").write_text("Probe: rule from the rules directory.")
        (repo_root / "AGENTS.md").write_text("Probe: repository guidance.")
        (repo_root / "STEERING.md").write_text("Probe: steering note from before.")
        (repo_root / ".opencode" / "agents").mkdir(parents=True)
        (repo_root / ".opencode" / "agents" / "probe-agent.md").write_text(
            "Probe: agent definition."
        )
        return repo_root

    def _fake_opencode_db(self, db_path, directory):
        """A copy of the storage shape the dashboard reads from OpenCode's
        local database, holding for the given working repository one
        message-filled session — whose final message ends on the
        question a roadmap scratchpad parks, so the parked-questions
        queue finds the session to reply to — one recent session whose
        title names a
        mindmap goal, one session with no messages, one session older
        than the listing's day but inside the goal links' week, and one
        older than that week — every age counted from the moment the
        fixture runs — beside one session of an unrelated directory.
        Returns the created and updated epochs it planted, so the times
        the dashboard renders for a session can be checked against what
        that session's row actually says."""
        now_ms = int(time.time() * 1000)
        minute_ms = 60 * 1000
        day_ms = 24 * 60 * minute_ms
        session_times = {
            "ses_goalprobe": (now_ms - 70 * minute_ms, now_ms - 10 * minute_ms),
            "ses_dashboardprobe": (now_ms - 120 * minute_ms, now_ms - 40 * minute_ms),
            "ses_emptyprobe": (now_ms - 65 * minute_ms, now_ms - 50 * minute_ms),
            "ses_oldprobe": (now_ms - 3 * day_ms, now_ms - 3 * day_ms),
            "ses_staleprobe": (now_ms - 9 * day_ms, now_ms - 9 * day_ms),
        }
        long_prompt = (
            "Fix the hover zoom so trusted cards zoom too. The board's trusted "
            "cards keep their size while every other card scales — trace the zoom "
            "handling, find the branch that skips trusted cards, and extend it so "
            "the trusted styling also responds to the zoom setting. "
            + "Work through the checklist: reproduce, fix, verify. " * 16
            + "SUMMARY-TAIL-MARKER"
        )
        connection = sqlite3.connect(db_path)
        connection.executescript(
            """
            CREATE TABLE session_v2 (
                id text PRIMARY KEY,
                slug text NOT NULL,
                directory text NOT NULL,
                title text,
                version text NOT NULL,
                agent text,
                model text,
                time_created integer NOT NULL,
                time_updated integer NOT NULL
            );
            CREATE TABLE session_message (
                id text PRIMARY KEY,
                session_id text NOT NULL,
                type text NOT NULL,
                seq integer NOT NULL,
                data text NOT NULL
            );
            """
        )
        for session_id, (created_ms, updated_ms) in session_times.items():
            connection.execute(
                "INSERT INTO session_v2 VALUES (?, 'probe', ?, ?, '1', 'coder', ?, ?, ?)",
                (
                    session_id,
                    str(directory),
                    {
                        "ses_goalprobe": "Recolor the roadmap-done-mindmap priority pills",
                        "ses_dashboardprobe": "Fix the trusted card hover zoom",
                        "ses_emptyprobe": "Empty probe session",
                        "ses_oldprobe": "Implement the unified-project-tree goal",
                        "ses_staleprobe": "unified-project-tree follow-up",
                    }[session_id],
                    '{"id": "glm-5.3"}',
                    created_ms,
                    updated_ms,
                ),
            )
        connection.execute(
            "INSERT INTO session_v2 VALUES (?, 'probe', '/home/lucas/other-repo', ?, '1', 'coder', ?, ?, ?)",
            (
                "ses_otherrepoprobe",
                "Unrelated other repo session",
                '{"id": "glm-5.3"}',
                now_ms - 30 * minute_ms,
                now_ms - 20 * minute_ms,
            ),
        )
        connection.executemany(
            "INSERT INTO session_message (id, session_id, type, seq, data) VALUES (?, ?, ?, ?, ?)",
            [
                ("msg_probe_user", "ses_dashboardprobe", "user", 1, json.dumps(
                    {
                        "text": long_prompt,
                        "time": {"created": session_times["ses_dashboardprobe"][0]},
                    }
                )),
                ("msg_probe_reasoned", "ses_dashboardprobe", "assistant", 2, json.dumps(
                    {
                        "agent": "coder",
                        "content": [
                            {
                                "type": "reasoning",
                                "text": "Weigh the zoom fix options against the trusted branch in the board styles.",
                            },
                            {
                                "type": "tool",
                                "name": "shell",
                                "state": {
                                    "status": "completed",
                                    "input": {"command": "cd repo; grep -R zoom var/www/static"},
                                    "content": [{"type": "text", "text": "zoom rules live in cards.css"}],
                                },
                            },
                        ],
                    }
                )),
                ("msg_probe_reply", "ses_dashboardprobe", "assistant", 3, json.dumps(
                    {
                        "agent": "coder",
                        "content": [
                            {
                                "type": "text",
                                "text": "Trusted cards zoom too now; the fix is in the board styles.",
                            }
                        ],
                    }
                )),
                ("msg_probe_synthetic", "ses_dashboardprobe", "synthetic", 4, json.dumps(
                    {
                        "text": "The server restarted while you were working.",
                        "description": "Continuing after restart",
                    }
                )),
                ("msg_probe_system", "ses_dashboardprobe", "system", 5, json.dumps(
                    {
                        "text": "The date is now: Sat Nov 28 2026",
                        "description": "Instructions updated: core/date",
                    }
                )),
                ("msg_probe_idle", "ses_dashboardprobe", "idle", 6, json.dumps({"outcome": "succeeded"})),
                ("msg_probe_parked", "ses_dashboardprobe", "assistant", 7, json.dumps(
                    {
                        "agent": "coder",
                        "content": [
                            {
                                "type": "text",
                                "text": "The zoom fix holds. Which probe colour should the"
                                        " planned goal's pills carry?",
                            }
                        ],
                    }
                )),
                ("msg_goal_user", "ses_goalprobe", "user", 1, json.dumps(
                    {"text": "Recolor the priority pills so the first goal stands out."}
                )),
                ("msg_goal_reply", "ses_goalprobe", "assistant", 2, json.dumps(
                    {
                        "agent": "coder",
                        "content": [
                            {
                                "type": "text",
                                "text": "The first goal's pill carries the hottest hue now.",
                            }
                        ],
                    }
                )),
                ("msg_old_user", "ses_oldprobe", "user", 1, json.dumps(
                    {"text": "Implement the unified project tree."}
                )),
                ("msg_old_reply", "ses_oldprobe", "assistant", 2, json.dumps(
                    {
                        "agent": "coder",
                        "content": [
                            {
                                "type": "text",
                                "text": "The tree is unified; every goal hangs beneath its area.",
                            }
                        ],
                    }
                )),
                ("msg_stale_user", "ses_staleprobe", "user", 1, json.dumps(
                    {"text": "Follow up on the unified project tree."}
                )),
            ],
        )
        connection.commit()
        connection.close()
        return session_times

    def _fake_opencode_server(self, scratch, working_repo, session_times):
        """A local HTTP stand-in for the OpenCode server's API, serving
        the probe payloads the dashboard's live blocks read: the running
        sessions it reports — one of the working repository, one of
        another directory — each running session's own info, the token
        statistics for every range the dashboard asks for, and the
        signed-in workspace's usage limits. It also takes the
        dashboard's write: a session the prompt form creates in the
        working repository starts reporting itself as running under the
        agent and title the create carried, its prompt is admitted, a
        prompt to the day-fresh idle session the picker offers is
        admitted too — the server resuming it — and every prompt to an
        id it never created or no longer holds is rejected. It answers
        only the Basic credentials the real server expects, records
        the ranges the statistics requests carried and the session
        creates and prompts the dashboard sent, and writes the service
        discovery file the dashboard reads the server's url and
        password from."""
        probe_now_ms = int(time.time() * 1000)
        hour_ms = 60 * 60 * 1000
        day_ms = 24 * hour_ms
        goalprobe_info = {
            "id": "ses_goalprobe",
            "projectID": "probe-project",
            "agent": "coder",
            "model": {"id": "glm-5.3", "providerID": "opencode-go", "variant": "max"},
            "cost": 1.25,
            "tokens": {
                "input": 1234567,
                "output": 234567,
                "reasoning": 34567,
                "cache": {"read": 45678901, "write": 123},
            },
            "time": {
                "created": session_times["ses_goalprobe"][0],
                "updated": session_times["ses_goalprobe"][1],
                "busy": session_times["ses_goalprobe"][1],
            },
            "title": "Recolor the roadmap-done-mindmap priority pills",
            "location": {"directory": str(working_repo)},
        }
        otherrepo_info = {
            "id": "ses_otherrepoprobe",
            "projectID": "other-project",
            "agent": "coder",
            "model": {"id": "glm-5.3", "providerID": "opencode-go", "variant": "max"},
            "cost": 0,
            "tokens": {"input": 10, "output": 20, "reasoning": 30, "cache": {"read": 40, "write": 0}},
            "time": {
                "created": probe_now_ms - 30 * 60 * 1000,
                "updated": probe_now_ms - 20 * 60 * 1000,
                "busy": probe_now_ms - 20 * 60 * 1000,
            },
            "title": "Unrelated other repo session",
            "location": {"directory": "/home/lucas/other-repo"},
        }
        promptprobe_info = {
            "id": "ses_promptprobe",
            "projectID": "probe-project",
            "agent": "coder",
            "model": {"id": "glm-5.3", "providerID": "opencode-go", "variant": "max"},
            "cost": 0,
            "tokens": {"input": 100, "output": 50, "reasoning": 10, "cache": {"read": 0, "write": 0}},
            "time": {
                "created": probe_now_ms,
                "updated": probe_now_ms,
                "busy": probe_now_ms,
            },
            "title": "Probe the dashboard prompt form",
            "location": {"directory": str(working_repo)},
        }
        probe_stats = {
            "sessions": 2,
            "subagents": 0,
            "prompts": 2,
            "steps": 12,
            "tokens": {
                "input": 1234567,
                "output": 234567,
                "reasoning": 34567,
                "cache": {"read": 45678901, "write": 123},
            },
            "cost": 1.25,
            "tools": {"mode": "summary", "totals": {"calls": 12, "succeeded": 12, "failed": 0, "unfinished": 0}},
            "activeDays": 1,
            "streak": 1,
            "activity": [],
            "models": [],
        }
        limits_payload = {
            "location": {"directory": "/home/lucas"},
            "data": {
                "workspace": {
                    "id": "wrk_probe",
                    "name": "Probe workspace",
                    "usageURL": "https://opencode.ai/console/wrk_probe/activity/overview",
                },
                "go": {
                    "rolling": {"percent": 13, "limited": False, "resetsAt": probe_now_ms + hour_ms},
                    "weekly": {"percent": 58, "limited": False, "resetsAt": probe_now_ms + 5 * day_ms},
                    "monthly": {"percent": 81, "limited": True, "resetsAt": probe_now_ms + 12 * day_ms},
                },
                "budgets": [
                    {"id": "bud_probe", "limit": 10, "spent": 2.5, "resetsAt": probe_now_ms + day_ms}
                ],
            },
        }
        expected_authorization = "Basic " + base64.b64encode(b"opencode:probepassword").decode()
        recorded_ranges = []
        captured_posts = []
        created_prompt_sessions = []
        created_session_infos = []

        class _ProbeHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_GET(self):
                if self.headers.get("Authorization") != expected_authorization:
                    self._answer(401, {"_tag": "UnauthorizedError", "message": "Authentication required"})
                    return
                parsed = urlsplit(self.path)
                if parsed.path == "/api/session/active":
                    payload = {
                        "data": {
                            "ses_goalprobe": {"type": "running"},
                            "ses_otherrepoprobe": {"type": "running"},
                            **{
                                session_id: {"type": "running"}
                                for session_id in created_prompt_sessions
                            },
                        }
                    }
                elif parsed.path == "/api/session/ses_goalprobe":
                    payload = {"data": goalprobe_info}
                elif parsed.path == "/api/session/ses_promptprobe" and created_session_infos:
                    payload = {"data": created_session_infos[-1]}
                elif parsed.path == "/api/session/ses_otherrepoprobe":
                    payload = {"data": otherrepo_info}
                elif parsed.path == "/api/experimental/session/stats":
                    query = parse_qs(parsed.query)
                    range_from = int(query["from"][0])
                    range_to = int(query["to"][0])
                    recorded_ranges.append((range_from, range_to))
                    payload = {
                        "data": {
                            **probe_stats,
                            "range": {"from": range_from, "to": range_to},
                        }
                    }
                elif parsed.path == "/api/experimental/usage/limits":
                    payload = limits_payload
                else:
                    payload = None
                if payload is None:
                    self._answer(404, {"_tag": "NotFoundError"})
                else:
                    self._answer(200, payload)

            def do_POST(self):
                if self.headers.get("Authorization") != expected_authorization:
                    self._answer(401, {"_tag": "UnauthorizedError", "message": "Authentication required"})
                    return
                parsed = urlsplit(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode()) if length else {}
                if parsed.path == "/api/session":
                    captured_posts.append({"endpoint": "create", "body": body})
                    created_prompt_sessions.append("ses_promptprobe")
                    created_info = dict(promptprobe_info)
                    created_info["agent"] = body.get("agent") or promptprobe_info["agent"]
                    created_info["title"] = body.get("title") or promptprobe_info["title"]
                    created_session_infos.append(created_info)
                    payload = {"data": created_info}
                elif (
                    parsed.path == "/api/session/ses_promptprobe/prompt"
                    and "ses_promptprobe" in created_prompt_sessions
                ):
                    captured_posts.append({"endpoint": "prompt", "session": "ses_promptprobe", "body": body})
                    payload = {
                        "data": {
                            "id": "msg_probe_newprompt",
                            "sessionID": "ses_promptprobe",
                            "type": "user",
                            "payload": {"text": body.get("text", "")},
                        }
                    }
                elif parsed.path == "/api/session/ses_goalprobe/prompt":
                    captured_posts.append({"endpoint": "prompt", "session": "ses_goalprobe", "body": body})
                    payload = {
                        "data": {
                            "id": "msg_probe_runningprompt",
                            "sessionID": "ses_goalprobe",
                            "type": "user",
                            "payload": {"text": body.get("text", "")},
                        }
                    }
                elif parsed.path == "/api/session/ses_dashboardprobe/prompt":
                    captured_posts.append(
                        {"endpoint": "prompt", "session": "ses_dashboardprobe", "body": body}
                    )
                    payload = {
                        "data": {
                            "id": "msg_probe_idleprompt",
                            "sessionID": "ses_dashboardprobe",
                            "type": "user",
                            "payload": {"text": body.get("text", "")},
                        }
                    }
                else:
                    payload = None
                if payload is None:
                    self._answer(404, {"_tag": "SessionNotFoundError"})
                else:
                    self._answer(200, payload)

            def _answer(self, status, payload):
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        http_server = ThreadingHTTPServer(("127.0.0.1", 0), _ProbeHandler)
        service_path = Path(scratch) / "opencode-service.json"
        service_path.write_text(
            json.dumps(
                {
                    "id": "probe-service",
                    "version": "2.4.3",
                    "url": f"http://127.0.0.1:{http_server.server_address[1]}",
                    "pid": 0,
                    "password": "probepassword",
                }
            )
        )
        threading.Thread(target=http_server.serve_forever, daemon=True).start()

        def close():
            http_server.shutdown()
            http_server.server_close()

        return SimpleNamespace(
            servicePath=service_path,
            statsRanges=recorded_ranges,
            capturedPosts=captured_posts,
            probeNowMs=probe_now_ms,
            close=close,
        )

    def test_the_admin_reads_every_section_and_saves_a_steering_note(self):
        dashboard_url = reverse("MMM:dashboard")
        save_url = reverse("MMM:saveSteering")
        capture_idea_url = reverse("MMM:captureIdea")
        candidate_order_url = reverse("MMM:saveCandidateOrder")
        toggle_priority_url = reverse("MMM:togglePlanningPriority")
        goal_order_url = reverse("MMM:saveGoalOrder")
        delete_goals_url = reverse("MMM:deleteGoals")
        create_goal_url = reverse("MMM:createGoal")
        file_save_url = reverse("MMM:saveFile")
        send_prompt_url = reverse("MMM:sendPrompt")
        session_history_url = reverse("MMM:sessionHistory", args=["ses_dashboardprobe"])
        admin = _verified_account("paintedpillars", ADMIN_ACCOUNT_EMAIL)

        self.client.force_login(admin)
        with override_settings(DASHBOARD_ENABLED=False):
            self.assertEqual(self.client.get(dashboard_url).status_code, 404)
            self.assertEqual(self.client.post(save_url, {"steering": "x"}).status_code, 404)
            self.assertEqual(
                self.client.post(capture_idea_url, {"idea": "x"}).status_code,
                404,
            )
            self.assertEqual(
                self.client.post(candidate_order_url, {"path": "x", "order": "0"}).status_code,
                404,
            )
            self.assertEqual(
                self.client.post(
                    toggle_priority_url, {"path": "x", "candidate": "", "mark": "true"}
                ).status_code,
                404,
            )
            self.assertEqual(
                self.client.post(goal_order_url, {"path": "x", "order": "y"}).status_code,
                404,
            )
            self.assertEqual(
                self.client.post(delete_goals_url, {"paths": "x"}).status_code,
                404,
            )
            self.assertEqual(
                self.client.post(create_goal_url, {"parent": "roadmap", "name": "x"}).status_code,
                404,
            )
            self.assertEqual(
                self.client.post(file_save_url, {"path": "x", "content": "y"}).status_code,
                404,
            )
            self.assertEqual(
                self.client.post(send_prompt_url, {"prompt": "x"}).status_code,
                404,
            )
            self.assertEqual(self.client.get(session_history_url).status_code, 404)
            admin_landing = self.client.get(reverse("MMM:index")).content.decode()
            self.assertNotIn(f'href="{dashboard_url}"', admin_landing)

        with override_settings(DASHBOARD_ENABLED=True):
            self.client.logout()
            self.assertRedirects(
                self.client.get(dashboard_url),
                f"{reverse('account_login')}?next={dashboard_url}",
            )
            self.assertRedirects(
                self.client.post(file_save_url, {"path": "x", "content": "y"}),
                f"{reverse('account_login')}?next={dashboard_url}",
            )
            self.assertRedirects(
                self.client.post(capture_idea_url, {"idea": "x"}),
                f"{reverse('account_login')}?next={dashboard_url}",
            )
            self.assertRedirects(
                self.client.post(send_prompt_url, {"prompt": "x"}),
                f"{reverse('account_login')}?next={dashboard_url}",
            )
            self.assertRedirects(
                self.client.post(goal_order_url, {"path": "x", "order": "y"}),
                f"{reverse('account_login')}?next={dashboard_url}",
            )
            self.assertRedirects(
                self.client.post(
                    toggle_priority_url, {"path": "x", "candidate": "", "mark": "true"}
                ),
                f"{reverse('account_login')}?next={dashboard_url}",
            )
            self.assertRedirects(
                self.client.post(delete_goals_url, {"paths": "x"}),
                f"{reverse('account_login')}?next={dashboard_url}",
            )
            self.assertRedirects(
                self.client.post(create_goal_url, {"parent": "roadmap", "name": "x"}),
                f"{reverse('account_login')}?next={dashboard_url}",
            )
            self.assertRedirects(
                self.client.get(session_history_url),
                f"{reverse('account_login')}?next={dashboard_url}",
            )

            self.client.force_login(_verified_account("someone.else", "someone.else@gmail.com"))
            self.assertEqual(self.client.get(dashboard_url).status_code, 403)
            self.assertEqual(self.client.post(save_url, {"steering": "x"}).status_code, 403)
            self.assertEqual(
                self.client.post(capture_idea_url, {"idea": "x"}).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(candidate_order_url, {"path": "x", "order": "0"}).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(
                    toggle_priority_url, {"path": "x", "candidate": "", "mark": "true"}
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(goal_order_url, {"path": "x", "order": "y"}).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(delete_goals_url, {"paths": "x"}).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(create_goal_url, {"parent": "roadmap", "name": "x"}).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(file_save_url, {"path": "x", "content": "y"}).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(send_prompt_url, {"prompt": "x"}).status_code,
                403,
            )
            self.assertEqual(self.client.get(session_history_url).status_code, 403)

            self.client.force_login(admin)
            admin_landing = self.client.get(reverse("MMM:index")).content.decode()
            self.assertIn(f'href="{dashboard_url}"', admin_landing)
            with tempfile.TemporaryDirectory() as scratch:
                working_repo = self._scratch_working_repo(Path(scratch) / "working-repo")
                db_path = Path(scratch) / "opencode.db"
                session_times = self._fake_opencode_db(db_path, working_repo)
                server = self._fake_opencode_server(scratch, working_repo, session_times)
                with mock.patch.object(
                    dashboard_data, "opencode_db_path", return_value=db_path
                ), mock.patch.object(
                    opencode_server, "opencode_service_path", return_value=server.servicePath
                ):
                    with override_settings(WORKING_REPO=working_repo):
                        page = self.client.get(dashboard_url).content.decode()
                        for section in (
                            "Planning",
                            "Top priorities",
                            "Operational",
                            "Improving",
                            "Rules",
                            "Agents",
                        ):
                            self.assertIn(section, page)
                        self.assertNotIn("Project tree", page)
                        self.assertNotIn(
                            "Contexts",
                            page,
                            "The separate contexts page, its navigation entry, and its overview"
                            " card are gone; the agents page owns the context files.",
                        )
                        overview = _DashboardSections()
                        overview.feed(page)
                        self.assertEqual(
                            set(overview.sections),
                            {"overview", "mindmap", "priorities", "sessions", "memory", "rules", "agents"},
                            "The dashboard's pages are the overview, the three mode pages, and the"
                            " sub pages the modes link — the steering page merged into the"
                            " operational one.",
                        )
                        self.assertNotIn(
                            '<nav class="dashboardNav">',
                            page,
                            "The sidebar with links to every page is gone; the mode pages link"
                            " their own sub pages.",
                        )
                        self.assertIn(
                            "Steering",
                            "".join(overview.sections["sessions"]["text"]),
                            "The operational page carries the steering edit at its top.",
                        )
                        self.assertIn(
                            "Probe: steering note from before.",
                            "".join(overview.sections["sessions"]["text"]),
                            "The steering edit shows the repository's current STEERING.md.",
                        )
                        self.assertNotIn(
                            "contexts",
                            overview.sections,
                            "The separate contexts section renders nowhere.",
                        )
                        self.assertEqual(
                            [section_id for section_id, section in overview.sections.items() if section["active"]],
                            ["overview"],
                            "The dashboard must open on the landing view, not a detail list.",
                        )
                        self.assertEqual(
                            set(overview.sections["overview"]["navTargets"]),
                            {"mindmap", "sessions", "memory"},
                            "The overview's three mode summaries open the three mode pages.",
                        )
                        self.assertEqual(
                            set(overview.sections["mindmap"]["navTargets"]),
                            {"overview", "priorities"},
                            "The planning page links back to the overview and to its top"
                            " priorities page.",
                        )
                        self.assertEqual(
                            set(overview.sections["priorities"]["navTargets"]),
                            {"mindmap"},
                            "The top priorities page links back to the planning page.",
                        )
                        self.assertEqual(
                            set(overview.sections["sessions"]["navTargets"]),
                            {"overview"},
                            "The operational page links back to the overview.",
                        )
                        self.assertEqual(
                            set(overview.sections["memory"]["navTargets"]),
                            {"overview", "rules", "agents"},
                            "The improving page links back to the overview and to its rules and"
                            " agents pages.",
                        )
                        self.assertEqual(
                            set(overview.sections["rules"]["navTargets"]),
                            {"memory"},
                            "The rules page links back to the improving page.",
                        )
                        self.assertEqual(
                            set(overview.sections["agents"]["navTargets"]),
                            {"memory"},
                            "The agents page links back to the improving page.",
                        )
                        overview_modes = _DashboardOverviewModes()
                        overview_modes.feed(page)
                        self.assertEqual(
                            [(mode["title"], mode["opens"]) for mode in overview_modes.modes],
                            [
                                ("Planning", "mindmap"),
                                ("Operational", "sessions"),
                                ("Improving", "memory"),
                            ],
                            "The landing view's main content is one summary per orchestration"
                            " mode, and each opens its mode's page.",
                        )
                        planning_summary = overview_modes.modes[0]
                        rendered_mindmap = _DashboardMindmap()
                        rendered_mindmap.feed(page)
                        self.assertEqual(
                            [(goal["name"], goal["path"]) for goal in planning_summary["goals"]],
                            [("dashboard-usability", "roadmap/dashboard-usability")],
                            "The planning summary lists the goals in progress in the priority"
                            " order the roadmap's own listing gives them.",
                        )
                        planning_goal = planning_summary["goals"][0]
                        self.assertEqual(
                            planning_goal["color"],
                            rendered_mindmap.nodes["roadmap/dashboard-usability"]["color"],
                            "The overview paints each goal in progress with the color its"
                            " priority position paints it in the mindmap.",
                        )
                        self.assertEqual(
                            [
                                (subgoal["name"], subgoal["path"], subgoal["state"])
                                for subgoal in planning_goal["subgoals"]
                            ],
                            [
                                (
                                    "unified-project-tree",
                                    "roadmap/dashboard-usability/unified-project-tree",
                                    "wip",
                                ),
                                (
                                    "roadmap-done-mindmap",
                                    "roadmap/dashboard-usability/roadmap-done-mindmap",
                                    "planned",
                                ),
                                (
                                    "candidate-evidence",
                                    "roadmap/dashboard-usability/memory-and-candidate-priorities"
                                    "/candidate-evidence",
                                    "planned",
                                ),
                                (
                                    "agent-session-history",
                                    "done/dashboard-usability/agent-session-history",
                                    "done",
                                ),
                            ],
                            "Each goal in progress is followed by its subgoals in the priority"
                            " order its own description gives them, the ones already delivered"
                            " among them, no counts and no filler text.",
                        )
                        self.assertEqual(
                            [subgoal["color"] for subgoal in planning_goal["subgoals"]],
                            [
                                rendered_mindmap.nodes[
                                    "roadmap/dashboard-usability/unified-project-tree"
                                ]["color"],
                                rendered_mindmap.nodes[
                                    "roadmap/dashboard-usability/roadmap-done-mindmap"
                                ]["color"],
                                None,
                                None,
                            ],
                            "A listed subgoal carries the color its priority position paints it;"
                            " an unlisted or delivered one carries none.",
                        )
                        self.assertNotIn(
                            "underway",
                            " ".join("".join(planning_summary["text"]).split()),
                            "The overview carries no subgoal counts.",
                        )
                        operational_summary = overview_modes.modes[1]
                        self.assertEqual(
                            [
                                (session["label"], session["href"], session["time"])
                                for session in operational_summary["sessions"]
                            ],
                            [
                                (
                                    "Recolor the roadmap-done-mindmap priority pills",
                                    reverse("MMM:sessionHistory", args=["ses_goalprobe"]),
                                    _expected_clock_text(session_times["ses_goalprobe"][1]),
                                ),
                                (
                                    "Fix the trusted card hover zoom",
                                    reverse("MMM:sessionHistory", args=["ses_dashboardprobe"]),
                                    _expected_clock_text(session_times["ses_dashboardprobe"][1]),
                                ),
                                (
                                    "Empty probe session",
                                    reverse("MMM:sessionHistory", args=["ses_emptyprobe"]),
                                    _expected_clock_text(session_times["ses_emptyprobe"][1]),
                                ),
                            ],
                            "The operational summary lists the repository's day-fresh sessions,"
                            " newest first, each opening its read-only history with the clock"
                            " time it was last updated.",
                        )
                        self.assertEqual(
                            operational_summary["quote"],
                            "Probe: steering note from before.",
                            "The operational summary shows the line the agents' steering"
                            " currently carries.",
                        )
                        self.assertEqual(
                            [session["running"] for session in operational_summary["sessions"]],
                            [True, False, False],
                            "The operational summary marks the sessions the server reports"
                            " running right now, so the landing view says which are live.",
                        )
                        running_view = _DashboardRunningSessions()
                        running_view.feed(page)
                        self.assertIsNone(running_view.note)
                        self.assertEqual(
                            running_view.rows,
                            [
                                {
                                    "title": "Recolor the roadmap-done-mindmap priority pills",
                                    "href": reverse("MMM:sessionHistory", args=["ses_goalprobe"]),
                                    "meta": "coder · glm-5.3 · 1.5M tokens",
                                    "time": _expected_clock_text(session_times["ses_goalprobe"][1]),
                                }
                            ],
                            "The running-sessions block shows the sessions the server reports"
                            " running right now — what each works on, opening the same read-only"
                            " history the listing opens — while a running session of another"
                            " repository renders nowhere.",
                        )
                        parked_view = _DashboardParkedQuestions()
                        parked_view.feed(page)
                        self.assertIsNone(parked_view.note)
                        self.assertEqual(
                            parked_view.rows,
                            [
                                {
                                    "goal": "second-leaf",
                                    "goalPath": "roadmap/second-area/second-leaf",
                                    "path": "roadmap/second-area/second-leaf/scratchpad.md",
                                    "text": "- Parked question: should the second leaf fold its probe"
                                    " into the area?",
                                    "replyHref": None,
                                    "replyLabel": None,
                                },
                                {
                                    "goal": "unified-project-tree",
                                    "goalPath": "roadmap/dashboard-usability/unified-project-tree",
                                    "path": "roadmap/dashboard-usability/unified-project-tree"
                                    "/scratchpad.md",
                                    "text": "- Parked question: should the earlier probe thread keep"
                                    " its probe shape?",
                                    "replyHref": None,
                                    "replyLabel": None,
                                },
                                {
                                    "goal": "unified-project-tree",
                                    "goalPath": "roadmap/dashboard-usability/unified-project-tree",
                                    "path": "roadmap/dashboard-usability/unified-project-tree"
                                    "/scratchpad.md",
                                    "text": "- Parked question: which probe colour should the"
                                    " planned goal's pills carry?",
                                    "replyHref": dashboard_url
                                    + "?reply=ses_dashboardprobe#sessions",
                                    "replyLabel": "Reply to Fix the trusted card hover zoom — it"
                                    " resumes that session",
                                },
                            ],
                            "The parked-questions queue lists every open 'Parked question:' line"
                            " of the roadmap goals' scratchpads, the most recently written file"
                            " first and each file's lines in their own order, every row linking"
                            " the goal it belongs to — a resolved line rewritten 'Resolved"
                            " question:' and a delivered goal's scratchpad stay out of it.",
                        )
                        self.assertEqual(
                            len(server.statsRanges),
                            3,
                            "The dashboard asks the server for the day's, the calendar week's,"
                            " and the calendar month's statistics.",
                        )
                        requested_from_values = [range_from for range_from, _ in server.statsRanges]
                        local_midnight = timezone.localtime().replace(
                            hour=0, minute=0, second=0, microsecond=0
                        )
                        self.assertEqual(
                            requested_from_values,
                            [
                                int(local_midnight.timestamp() * 1000),
                                int(
                                    (
                                        local_midnight
                                        - timedelta(days=local_midnight.weekday())
                                    ).timestamp()
                                    * 1000
                                ),
                                int(local_midnight.replace(day=1).timestamp() * 1000),
                            ],
                            "Each period reaches back to its own calendar boundary: this"
                            " morning's midnight, this week's Monday, the first of the month.",
                        )
                        now_ms = int(time.time() * 1000)
                        for range_from, range_to in server.statsRanges:
                            self.assertLess(range_from, range_to)
                            self.assertLessEqual(range_to, now_ms + 60 * 1000)
                            self.assertGreater(range_from, now_ms - 31 * 86400 * 1000)

                        usage_view = _DashboardUsage()
                        usage_view.feed(page)
                        self.assertIsNone(usage_view.note)
                        self.assertEqual(
                            usage_view.headers,
                            ["Period", "Input", "Output", "Reasoning", "Cache read", "Cost"],
                            "The token usage table keeps one concise row per period.",
                        )
                        self.assertEqual(
                            usage_view.rows,
                            [
                                {
                                    "label": "Today",
                                    "input": "1.2M",
                                    "output": "234.6k",
                                    "reasoning": "34.6k",
                                    "cacheRead": "45.7M",
                                    "cost": "$1.25",
                                },
                                {
                                    "label": "This week",
                                    "input": "1.2M",
                                    "output": "234.6k",
                                    "reasoning": "34.6k",
                                    "cacheRead": "45.7M",
                                    "cost": "$1.25",
                                },
                                {
                                    "label": "This month",
                                    "input": "1.2M",
                                    "output": "234.6k",
                                    "reasoning": "34.6k",
                                    "cacheRead": "45.7M",
                                    "cost": "$1.25",
                                },
                            ],
                            "The token usage table carries the day's, the calendar week's, and"
                            " the calendar month's token figures and cost, each the statistics"
                            " the server reported for that range.",
                        )
                        self.assertEqual(
                            usage_view.workspace,
                            {
                                "label": "Probe workspace",
                                "href": "https://opencode.ai/console/wrk_probe/activity/overview",
                            },
                            "The usage limits name the workspace they belong to, opening the"
                            " Console's own activity page.",
                        )
                        hour_ms = 60 * 60 * 1000
                        day_ms = 24 * hour_ms
                        self.assertEqual(
                            usage_view.meters,
                            [
                                {
                                    "label": "Rolling",
                                    "percent": "13%",
                                    "limited": False,
                                    "resets": "resets "
                                    + _expected_session_stamp(server.probeNowMs + hour_ms),
                                },
                                {
                                    "label": "Weekly",
                                    "percent": "58%",
                                    "limited": False,
                                    "resets": "resets "
                                    + _expected_session_stamp(server.probeNowMs + 5 * day_ms),
                                },
                                {
                                    "label": "Monthly",
                                    "percent": "81%",
                                    "limited": True,
                                    "resets": "limit reached · resets "
                                    + _expected_session_stamp(server.probeNowMs + 12 * day_ms),
                                },
                            ],
                            "Each Go meter shows how full it is and when it resets, the one that"
                            " has limited the account saying so beside its fill.",
                        )
                        self.assertEqual(
                            usage_view.budgets,
                            [
                                "$2.50 of $10.00 spent · resets "
                                + _expected_session_stamp(server.probeNowMs + day_ms)
                            ],
                            "Each budget shows how much of its spend limit is used and when"
                            " that resets.",
                        )

                        prompt_view = _DashboardPromptForm()
                        prompt_view.feed(page)
                        self.assertEqual(
                            prompt_view.action,
                            send_prompt_url,
                            "The prompt form posts to the prompt-send endpoint.",
                        )
                        self.assertTrue(
                            prompt_view.textareaRequired,
                            "The prompt textarea is required, so an empty prompt cannot be"
                            " submitted.",
                        )
                        self.assertEqual(
                            prompt_view.options,
                            [
                                ("", "A new session"),
                                ("ses_goalprobe", "Recolor the roadmap-done-mindmap priority pills"),
                                ("ses_dashboardprobe", "Fix the trusted card hover zoom"),
                                ("ses_emptyprobe", "Empty probe session"),
                            ],
                            "The prompt form offers a new session and every day-fresh session of"
                            " the working repository, the idle ones among them — a running"
                            " session of another repository nowhere among the choices.",
                        )
                        self.assertEqual(
                            prompt_view.agentOptions,
                            [("", "The default agent"), ("probe-agent", "probe-agent")],
                            "The prompt form's agent picker names every agent definition the"
                            " repository carries, beside the default it falls back to.",
                        )
                        self.assertFalse(
                            prompt_view.titleRequired,
                            "The title field is optional — a prompt without one still names a"
                            " session of the server's own choosing.",
                        )
                        self.assertIn(
                            "title",
                            (prompt_view.titlePlaceholder or "").lower(),
                            "The title field's hint names what it carries.",
                        )
                        self.assertEqual(
                            " ".join("".join(prompt_view.buttonLabel).split()),
                            "Send prompt",
                        )
                        self.assertIsNone(prompt_view.savedNote)
                        self.assertIsNone(prompt_view.errorNote)

                        reply_open = self.client.get(parked_view.rows[2]["replyHref"])
                        self.assertEqual(reply_open.status_code, 200)
                        reply_view = _DashboardPromptForm()
                        reply_view.feed(reply_open.content.decode())
                        self.assertEqual(
                            reply_view.selectedSession,
                            "ses_dashboardprobe",
                            "The queue's reply link opens the prompt form with the session that"
                            " parked the question already chosen, so the reply the user types"
                            " goes to the session that asked it.",
                        )

                        sent_new = self.client.post(
                            send_prompt_url,
                            {
                                "prompt": "Probe: greet the dashboard from a new agent session.",
                                "session": "",
                                "agent": "probe-agent",
                                "title": "Probe the titled agent session",
                            },
                        )
                        self.assertEqual(sent_new.status_code, 302)
                        self.assertEqual(
                            sent_new["Location"],
                            dashboard_url + "?prompted=ses_promptprobe#sessions",
                            "A prompt to a new session lands back on the operational page"
                            " naming the session the server started for it.",
                        )
                        self.assertEqual(
                            server.capturedPosts[0],
                            {
                                "endpoint": "create",
                                "body": {
                                    "location": {"directory": str(working_repo)},
                                    "agent": "probe-agent",
                                    "title": "Probe the titled agent session",
                                },
                            },
                            "The new-session send has the server create the session in the"
                            " working repository the dashboard reports on, running the chosen"
                            " agent under the given title.",
                        )
                        self.assertEqual(
                            server.capturedPosts[1],
                            {
                                "endpoint": "prompt",
                                "session": "ses_promptprobe",
                                "body": {"text": "Probe: greet the dashboard from a new agent session."},
                            },
                            "The new session receives the typed prompt as its text.",
                        )
                        sent_new_page = self.client.get(sent_new["Location"]).content.decode()
                        sent_new_view = _DashboardPromptForm()
                        sent_new_view.feed(sent_new_page)
                        self.assertEqual(
                            sent_new_view.savedNote,
                            "Prompt sent to Probe the titled agent session",
                            "The confirmation note names the session the prompt reached, under"
                            " the title the form gave it.",
                        )
                        self.assertIsNone(sent_new_view.errorNote)
                        sent_new_running = _DashboardRunningSessions()
                        sent_new_running.feed(sent_new_page)
                        self.assertIn(
                            "Probe the titled agent session",
                            [row["title"] for row in sent_new_running.rows],
                            "The session a prompt started shows among the running sessions"
                            " under the chosen agent and title, so the user can watch the agent"
                            " work it.",
                        )

                        sent_plain = self.client.post(
                            send_prompt_url,
                            {"prompt": "Probe: another prompt the default agent takes.", "session": ""},
                        )
                        self.assertEqual(sent_plain.status_code, 302)
                        self.assertEqual(
                            sent_plain["Location"],
                            dashboard_url + "?prompted=ses_promptprobe#sessions",
                            "A prompt that names no agent and no title lands back the same way.",
                        )
                        self.assertEqual(
                            server.capturedPosts[2],
                            {
                                "endpoint": "create",
                                "body": {"location": {"directory": str(working_repo)}},
                            },
                            "A prompt that names no agent and no title has the server create"
                            " the session without either, so its own defaults choose.",
                        )
                        sent_plain_view = _DashboardPromptForm()
                        sent_plain_view.feed(
                            self.client.get(sent_plain["Location"]).content.decode()
                        )
                        self.assertEqual(
                            sent_plain_view.savedNote,
                            "Prompt sent to Probe the dashboard prompt form",
                            "The confirmation names the session the server titled itself.",
                        )

                        sent_existing = self.client.post(
                            send_prompt_url,
                            {
                                "prompt": "Probe: keep recoloring the priority pills.",
                                "session": "ses_goalprobe",
                            },
                        )
                        self.assertEqual(sent_existing.status_code, 302)
                        self.assertEqual(
                            sent_existing["Location"],
                            dashboard_url + "?prompted=ses_goalprobe#sessions",
                            "A prompt to a running session lands back on the operational page"
                            " naming the session it reached.",
                        )
                        self.assertEqual(
                            len([post for post in server.capturedPosts if post["endpoint"] == "create"]),
                            2,
                            "Prompting a session the form names starts no new one.",
                        )
                        self.assertEqual(
                            server.capturedPosts[-1],
                            {
                                "endpoint": "prompt",
                                "session": "ses_goalprobe",
                                "body": {"text": "Probe: keep recoloring the priority pills."},
                            },
                            "The running session receives the typed prompt as its text.",
                        )
                        sent_existing_view = _DashboardPromptForm()
                        sent_existing_view.feed(
                            self.client.get(sent_existing["Location"]).content.decode()
                        )
                        self.assertEqual(
                            sent_existing_view.savedNote,
                            "Prompt sent to Recolor the roadmap-done-mindmap priority pills",
                            "The confirmation names the running session the prompt reached.",
                        )
                        self.assertIsNone(sent_existing_view.errorNote)

                        sent_idle = self.client.post(
                            send_prompt_url,
                            {
                                "prompt": "Probe: resume the idle session that asked.",
                                "session": "ses_dashboardprobe",
                            },
                        )
                        self.assertEqual(sent_idle.status_code, 302)
                        self.assertEqual(
                            sent_idle["Location"],
                            dashboard_url + "?prompted=ses_dashboardprobe#sessions",
                            "A prompt to an idle day-fresh session lands back on the"
                            " operational page naming the session it reached.",
                        )
                        self.assertEqual(
                            len([post for post in server.capturedPosts if post["endpoint"] == "create"]),
                            2,
                            "Prompting an idle session resumes it instead of starting a new one.",
                        )
                        self.assertEqual(
                            server.capturedPosts[-1],
                            {
                                "endpoint": "prompt",
                                "session": "ses_dashboardprobe",
                                "body": {"text": "Probe: resume the idle session that asked."},
                            },
                            "The idle session receives the typed prompt as its text, the"
                            " server resuming it with the reply.",
                        )
                        sent_idle_view = _DashboardPromptForm()
                        sent_idle_view.feed(
                            self.client.get(sent_idle["Location"]).content.decode()
                        )
                        self.assertEqual(
                            sent_idle_view.savedNote,
                            "Prompt sent to Fix the trusted card hover zoom",
                            "The confirmation names the idle session the prompt reached, the"
                            " one its day-fresh listing title shows.",
                        )
                        self.assertIsNone(sent_idle_view.errorNote)

                        self.assertEqual(
                            self.client.post(
                                send_prompt_url, {"prompt": "   ", "session": ""}
                            ).status_code,
                            400,
                            "A prompt of nothing but whitespace is not sent.",
                        )

                        rejected = self.client.post(
                            send_prompt_url,
                            {
                                "prompt": "Probe: a session that no longer exists.",
                                "session": "ses_vanishedprobe",
                            },
                        )
                        self.assertEqual(rejected.status_code, 302)
                        self.assertEqual(
                            rejected["Location"],
                            dashboard_url + "?promptError=rejected#sessions",
                            "A prompt the server rejects lands back on the operational page"
                            " carrying the error state instead of the confirmation.",
                        )
                        rejected_view = _DashboardPromptForm()
                        rejected_view.feed(
                            self.client.get(rejected["Location"]).content.decode()
                        )
                        self.assertIsNone(rejected_view.savedNote)
                        self.assertEqual(
                            rejected_view.errorNote,
                            "The OpenCode server rejected the prompt — it was not sent.",
                            "The error note says the prompt went nowhere.",
                        )

                        with mock.patch.object(
                            opencode_server,
                            "opencode_service_path",
                            return_value=Path(scratch) / "no-such-service.json",
                        ):
                            unsent = self.client.post(
                                send_prompt_url,
                                {"prompt": "Probe: no server to take this.", "session": ""},
                            )
                            self.assertEqual(unsent.status_code, 302)
                            self.assertEqual(
                                unsent["Location"],
                                dashboard_url + "?promptError=unreachable#sessions",
                                "A prompt no server answers for lands back on the"
                                " operational page carrying the error state instead of the"
                                " confirmation.",
                            )
                            unsent_view = _DashboardPromptForm()
                            unsent_view.feed(
                                self.client.get(unsent["Location"]).content.decode()
                            )
                            self.assertIsNone(unsent_view.savedNote)
                            self.assertEqual(
                                unsent_view.errorNote,
                                "The OpenCode server is unreachable — the prompt was not"
                                " sent.",
                                "The error note says the prompt went nowhere.",
                            )

                            unreachable = self.client.get(dashboard_url)
                            self.assertEqual(unreachable.status_code, 200)
                            unreachable_page = unreachable.content.decode()
                            self.assertIn(
                                "The OpenCode server is unreachable — it cannot say which"
                                " sessions are running.",
                                unreachable_page,
                                "A server that does not answer leaves the running-sessions"
                                " block showing its unreachable state.",
                            )
                            self.assertIn(
                                "The OpenCode server is unreachable — it cannot report token"
                                " usage.",
                                unreachable_page,
                                "A server that does not answer leaves the token-usage block"
                                " showing its unreachable state.",
                            )
                            unreachable_sessions = _DashboardSessions()
                            unreachable_sessions.feed(unreachable_page)
                            self.assertEqual(
                                [row["title"] for row in unreachable_sessions.rows],
                                [
                                    "Recolor the roadmap-done-mindmap priority pills",
                                    "Fix the trusted card hover zoom",
                                    "Empty probe session",
                                ],
                                "A server that does not answer never breaks the dashboard: the"
                                " local session listing keeps rendering beneath the"
                                " unreachable notes.",
                            )
                            for live_content in ("Probe workspace", "$1.25", "limit reached"):
                                self.assertNotIn(live_content, unreachable_page)
                        improving_summary = overview_modes.modes[2]
                        self.assertEqual(
                            improving_summary["candidates"],
                            [
                                (
                                    "Probe first candidate",
                                    "roadmap/dashboard-usability/memory-and-candidate-priorities"
                                    "/candidates.md",
                                ),
                                (
                                    "Probe second candidate",
                                    "roadmap/dashboard-usability/memory-and-candidate-priorities"
                                    "/candidates.md",
                                ),
                                ("Delivered probe candidate", "done/dashboard-usability/candidates.md"),
                            ],
                            "The improving summary lists the rule candidates as open points of"
                            " criticism, each beside the candidates.md that holds it — no counts.",
                        )
                        self.assertEqual(
                            improving_summary["memoryEntries"],
                            [
                                (
                                    "roadmap/dashboard-usability/lessons.md",
                                    "2026-11-29 — Probe latest lesson\n- Probe newest lesson body.\n",
                                ),
                                (
                                    "roadmap/second-area/second-leaf/scratchpad.md",
                                    "2026-11-26 — Probe parked question thread\n"
                                    "- Parked question: should the second leaf fold its probe"
                                    " into the area?\n",
                                ),
                                (
                                    "roadmap/dashboard-usability/unified-project-tree"
                                    "/scratchpad.md",
                                    "2026-11-28 — Probe planned-goal thread\n"
                                    "- Parked question: which probe colour should the planned"
                                    " goal's pills carry?\n",
                                ),
                                (
                                    "done/dashboard-usability/agent-session-history/scratchpad.md",
                                    "2026-11-21 — Probe delivered parked thread\n"
                                    "- Parked question: does the delivered history keep its"
                                    " probe sessions?\n",
                                ),
                                (
                                    "done/dashboard-usability/lessons.md",
                                    "2026-11-20 — Probe delivered lesson\n- Probe delivered lesson"
                                    " body.\n",
                                ),
                            ],
                            "The improving summary shows the newest entry of every recently"
                            " written scratchpad and lessons file — its first characters — the"
                            " most recently written file first, so the user sees at a glance"
                            " what the agents ran into.",
                        )
                        improving_summary_text = " ".join(
                            "".join(improving_summary["text"]).split()
                        )
                        for gone_summary in (
                            "rule in rules/",
                            "candidates in",
                            "agent definition beside",
                            "context files",
                        ):
                            self.assertNotIn(
                                gone_summary,
                                improving_summary_text,
                                f"The improving summary carries no counting filler text:"
                                f" {gone_summary!r} is gone.",
                            )
                        goal_details = _DashboardMindmapDetails()
                        goal_details.feed(page)
                        self.assertEqual(
                            set(goal_details.details),
                            {
                                "roadmap/dashboard-usability",
                                "roadmap/dashboard-usability/unified-project-tree",
                                "roadmap/dashboard-usability/unified-project-tree/description-paths",
                                "roadmap/dashboard-usability/roadmap-done-mindmap",
                                "roadmap/dashboard-usability/memory-and-candidate-priorities/candidate-evidence",
                                "done/dashboard-usability/agent-session-history",
                                "roadmap/second-area",
                                "roadmap/second-area/second-leaf",
                                "roadmap/second-area/another-leaf",
                            },
                            "The page ships every mindmap goal's details — the roadmap's goals, the"
                            " completed subgoal of the work-in-progress area, and no unrelated done goal.",
                        )
                        self.assertIn(
                            "size: 9",
                            goal_details.details["roadmap/dashboard-usability"]["content"],
                            "The shipped raw description keeps the annotation in the editable"
                            " field's content.",
                        )
                        self.assertEqual(
                            goal_details.details["roadmap/dashboard-usability/unified-project-tree"]["state"],
                            "wip",
                        )
                        self.assertEqual(
                            goal_details.details["done/dashboard-usability/agent-session-history"]["state"],
                            "done",
                        )
                        self.assertEqual(
                            goal_details.details["done/dashboard-usability/agent-session-history"][
                                "descriptionPath"
                            ],
                            "done/dashboard-usability/agent-session-history/description.txt",
                        )
                        self.assertEqual(
                            goal_details.details["roadmap/dashboard-usability/roadmap-done-mindmap"][
                                "sessions"
                            ],
                            [
                                {
                                    "id": "ses_goalprobe",
                                    "title": "Recolor the roadmap-done-mindmap priority pills",
                                    "time": _expected_clock_text(
                                        session_times["ses_goalprobe"][1]
                                    ),
                                    "url": reverse(
                                        "MMM:sessionHistory", args=["ses_goalprobe"]
                                    ),
                                }
                            ],
                            "A goal's view links the sessions of the last week whose titles"
                            " name it, each opening its read-only history.",
                        )
                        self.assertEqual(
                            [
                                session["id"]
                                for session in goal_details.details[
                                    "roadmap/dashboard-usability/unified-project-tree"
                                ]["sessions"]
                            ],
                            ["ses_oldprobe"],
                            "A session older than the listing's day still links from its goal"
                            " inside the goal links' week.",
                        )
                        for quiet_goal in (
                            "roadmap/dashboard-usability",
                            "roadmap/dashboard-usability/unified-project-tree/description-paths",
                            "roadmap/dashboard-usability/memory-and-candidate-priorities/candidate-evidence",
                            "done/dashboard-usability/agent-session-history",
                            "roadmap/second-area",
                            "roadmap/second-area/second-leaf",
                            "roadmap/second-area/another-leaf",
                        ):
                            self.assertEqual(
                                goal_details.details[quiet_goal]["sessions"],
                                [],
                                f"No recent session names this goal: {quiet_goal}",
                            )
                        self.assertIn("Probe: version log of the rules.", page)
                        self.assertIn("Probe: rule from the rules directory.", page)
                        self.assertIn("Fix the trusted card hover zoom", page)
                        self.assertNotIn("Unrelated other repo session", page)
                        self.assertNotIn(
                            "Probe: delivered goal of an area the roadmap no longer tracks.",
                            page,
                            "A done goal of an area the roadmap no longer tracks is displayed nowhere.",
                        )

                        self.assertIn("roadmap/dashboard-usability/unified-project-tree/scratchpad.md", page)
                        self.assertIn("Probe: scratchpad of the planned goal.", page)
                        self.assertIn("roadmap/dashboard-usability/lessons.md", page)
                        self.assertIn("Probe: lesson distilled from the dashboard usability goals.", page)
                        rendered_candidates = _DashboardCandidateLists()
                        rendered_candidates.feed(page)
                        self.assertEqual(
                            rendered_candidates.lists[
                                "roadmap/dashboard-usability/memory-and-candidate-priorities/candidates.md"
                            ],
                            [("0", "Probe first candidate"), ("1", "Probe second candidate")],
                        )
                        self.assertEqual(
                            rendered_candidates.lists["done/dashboard-usability/candidates.md"],
                            [("0", "Delivered probe candidate")],
                        )
                        self.assertEqual(
                            set(rendered_candidates.blocks),
                            {
                                "roadmap/dashboard-usability/memory-and-candidate-priorities/candidates.md",
                                "done/dashboard-usability/candidates.md",
                            },
                            "The candidate lists render only for the candidates.md files that"
                            " hold candidates; one without any renders nothing for them.",
                        )
                        for candidate_block in rendered_candidates.blocks.values():
                            self.assertEqual(
                                candidate_block["section"],
                                "memory",
                                "Every candidates.md's priority list renders in the memory view's rule candidates lists.",
                            )
                            self.assertTrue(
                                candidate_block["visible"],
                                "Every priority list renders always visible, outside every file disclosure.",
                            )
                            self.assertTrue(
                                all(block["hasList"] for block in rendered_candidates.blocks.values()),
                                "Every rendered candidate block carries its reorder list.",
                            )
                        self.assertNotIn(
                            "This candidates.md has no candidates yet.",
                            page,
                            "No placeholder text renders for a candidates.md without candidates.",
                        )

                        file_forms = _DashboardFileForms()
                        file_forms.feed(page)
                        self.assertEqual(
                            set(file_forms.forms),
                            {
                                "roadmap/dashboard-usability/unified-project-tree/scratchpad.md",
                                "roadmap/dashboard-usability/lessons.md",
                                "done/dashboard-usability/lessons.md",
                                "roadmap/dashboard-usability/memory-and-candidate-priorities/candidates.md",
                                "roadmap/dashboard-usability/unified-project-tree/candidates.md",
                                "done/dashboard-usability/candidates.md",
                                "done/dashboard-usability/agent-session-history/scratchpad.md",
                                "roadmap/second-area/second-leaf/scratchpad.md",
                                "done/dashboard-usability/description.txt",
                                "done/recent-delivery/description.txt",
                                "done/older-delivery/description.txt",
                                "done/no-sessions-recent/description.txt",
                                "done/no-sessions-older/description.txt",
                                "rules.md",
                                "rules/probe-rule.md",
                                "AGENTS.md",
                                "STEERING.md",
                                ".opencode/agents/probe-agent.md",
                            },
                            "The mindmap's own description files render no server-side edit"
                            " fields — its sidebar owns their editing — and every other displayed"
                            " file's content sits in its always-open editable field, the done"
                            " root goals' descriptions included.",
                        )
                        self.assertEqual(
                            file_forms.forms["rules/probe-rule.md"]["content"],
                            "Probe: rule from the rules directory.",
                        )
                        self.assertEqual(
                            file_forms.forms[".opencode/agents/probe-agent.md"]["content"],
                            "Probe: agent definition.",
                        )
                        for agent_page_file in (
                            "AGENTS.md",
                            "STEERING.md",
                            ".opencode/agents/probe-agent.md",
                        ):
                            self.assertEqual(
                                file_forms.forms[agent_page_file]["section"],
                                "agents",
                                f"The agents page renders {agent_page_file}'s editable field — the"
                                " context files and the agent definitions live there together.",
                            )
                        agents_page_text = " ".join(
                            "".join(overview.sections["agents"]["text"]).split()
                        )
                        for probe in (
                            "Probe: repository guidance.",
                            "Probe: steering note from before.",
                            "Probe: agent definition.",
                        ):
                            self.assertIn(
                                probe,
                                agents_page_text,
                                "The agents page keeps every context file and agent definition"
                                " editable after the contexts page folded into it.",
                            )

                        done_view = _DashboardDoneItems()
                        done_view.feed(page)
                        self.assertEqual(
                            [item["summary"] for item in done_view.items],
                            [
                                "recent-delivery — "
                                + _expected_session_stamp(session_times["ses_goalprobe"][1]),
                                "older-delivery — "
                                + _expected_session_stamp(session_times["ses_oldprobe"][1]),
                                "dashboard-usability",
                                "no-sessions-recent",
                                "no-sessions-older",
                            ],
                            "The memory view leads with the done items whose attributed sessions"
                            " are the most recent, and the ones naming no recorded session follow"
                            " by their files' last modification time.",
                        )
                        self.assertEqual(
                            done_view.items[0]["sessions"],
                            [
                                (
                                    reverse("MMM:sessionHistory", args=["ses_goalprobe"]),
                                    "Recolor the roadmap-done-mindmap priority pills — "
                                    + _expected_session_stamp(session_times["ses_goalprobe"][1]),
                                ),
                                (
                                    reverse("MMM:sessionHistory", args=["ses_emptyprobe"]),
                                    "Empty probe session — "
                                    + _expected_session_stamp(session_times["ses_emptyprobe"][1]),
                                ),
                            ],
                            "A done item links the histories of the sessions its own 'Sessions:'"
                            " line names, newest first.",
                        )
                        self.assertEqual(
                            done_view.items[1]["sessions"],
                            [
                                (
                                    reverse("MMM:sessionHistory", args=["ses_oldprobe"]),
                                    "Implement the unified-project-tree goal — "
                                    + _expected_session_stamp(session_times["ses_oldprobe"][1]),
                                )
                            ],
                            "An id this machine holds no recorded session of the repository for"
                            " renders nothing; the recorded one beside it still links.",
                        )
                        self.assertEqual(
                            file_forms.forms["done/recent-delivery/description.txt"]["content"],
                            "Probe: delivered with attributed sessions.\n\n"
                            "Sessions: ses_emptyprobe, ses_goalprobe\n",
                            "The item's editable field saves the raw description, attribution"
                            " line included, so the line stays editable through the ordinary"
                            " file save.",
                        )
                        for quiet_item in (2, 3, 4):
                            self.assertEqual(
                                done_view.items[quiet_item]["sessions"],
                                [],
                                "A done item naming no recorded sessions links none.",
                            )
                        self.assertTrue(
                            all(item["hasForm"] for item in done_view.items),
                            "Every done item carries the description's editable field.",
                        )
                        self.assertEqual(
                            done_view.subgoals,
                            {
                                "done/dashboard-usability/unified-project-tree": {
                                    "parent": "done/dashboard-usability",
                                    "prose": "Probe: delivered unified tree.",
                                },
                                "done/dashboard-usability/agent-session-history": {
                                    "parent": "done/dashboard-usability",
                                    "prose": "Probe: delivered session history.",
                                },
                            },
                            "A done item nests the subgoals delivered beneath it inside"
                            " itself, in the order its own description lists them, each"
                            " opening to its own delivered description.",
                        )
                        self.assertTrue(
                            done_view.collapsed,
                            "The done items and their nested subgoals render collapsed,"
                            " hidden until the user expands them.",
                        )
                        self.assertEqual(
                            done_view.fileParents,
                            {
                                "done/dashboard-usability/description.txt": "done/dashboard-usability",
                                "roadmap/dashboard-usability/lessons.md": "done/dashboard-usability",
                                "roadmap/dashboard-usability/memory-and-candidate-priorities/candidates.md": "done/dashboard-usability",
                                "roadmap/dashboard-usability/unified-project-tree/candidates.md": "done/dashboard-usability/unified-project-tree",
                                "roadmap/dashboard-usability/unified-project-tree/scratchpad.md": "done/dashboard-usability/unified-project-tree",
                                "done/dashboard-usability/candidates.md": "done/dashboard-usability",
                                "done/dashboard-usability/lessons.md": "done/dashboard-usability",
                                "done/dashboard-usability/agent-session-history/scratchpad.md": "done/dashboard-usability/agent-session-history",
                                "done/recent-delivery/description.txt": "done/recent-delivery",
                                "done/older-delivery/description.txt": "done/older-delivery",
                                "done/no-sessions-recent/description.txt": "done/no-sessions-recent",
                                "done/no-sessions-older/description.txt": "done/no-sessions-older",
                                "roadmap/second-area/second-leaf/scratchpad.md": None,
                            },
                            "Every memory ladder file renders under the goal it belongs"
                            " to — a delivered subgoal's under that subgoal, a roadmap"
                            " goal's under the delivered root it was delivered beneath"
                            " — and a file whose goal has no done item in the memory"
                            " view's own list, no done root carries it.",
                        )

                        edited_recent = self.client.post(
                            file_save_url,
                            {
                                "path": "done/recent-delivery/description.txt",
                                "content": "Probe: delivered work edited to drop its attribution.\n",
                            },
                        )
                        self.assertEqual(edited_recent.status_code, 302)
                        self.assertEqual(
                            edited_recent["Location"],
                            dashboard_url + "?saved=done/recent-delivery/description.txt#memory",
                            "A done root goal's description save lands back on the memory view"
                            " that shows it.",
                        )
                        self.assertEqual(
                            (
                                working_repo / "done" / "recent-delivery" / "description.txt"
                            ).read_text(),
                            "Probe: delivered work edited to drop its attribution.\n",
                        )
                        edited_page = self.client.get(edited_recent["Location"]).content.decode()
                        self.assertIn("Saved done/recent-delivery/description.txt", edited_page)
                        edited_items = _DashboardDoneItems()
                        edited_items.feed(edited_page)
                        self.assertEqual(
                            [item["summary"] for item in edited_items.items],
                            [
                                "older-delivery — "
                                + _expected_session_stamp(session_times["ses_oldprobe"][1]),
                                "recent-delivery",
                                "dashboard-usability",
                                "no-sessions-recent",
                                "no-sessions-older",
                            ],
                            "Removing the attribution line drops the item among the unattributed"
                            " ones, ordered by its just-saved file's modification time.",
                        )
                        self.assertEqual(
                            edited_items.items[1]["sessions"],
                            [],
                            "An item whose description names no sessions links none.",
                        )
                        restored_recent = self.client.post(
                            file_save_url,
                            {
                                "path": "done/recent-delivery/description.txt",
                                "content": "Probe: delivered with attributed sessions.\n\n"
                                "Sessions: ses_emptyprobe, ses_goalprobe\n",
                            },
                        )
                        self.assertEqual(restored_recent.status_code, 302)
                        restored_items = _DashboardDoneItems()
                        restored_items.feed(self.client.get(dashboard_url).content.decode())
                        self.assertEqual(
                            [item["summary"] for item in restored_items.items],
                            [
                                "recent-delivery — "
                                + _expected_session_stamp(session_times["ses_goalprobe"][1]),
                                "older-delivery — "
                                + _expected_session_stamp(session_times["ses_oldprobe"][1]),
                                "dashboard-usability",
                                "no-sessions-recent",
                                "no-sessions-older",
                            ],
                            "Re-adding the attribution line through the same edit form puts the"
                            " item back among the session-ordered ones, its newest session first.",
                        )
                        self.assertEqual(
                            restored_items.items[0]["sessions"],
                            done_view.items[0]["sessions"],
                            "The restored attribution links the same session histories again.",
                        )

                        sessions_view = _DashboardSessions()
                        sessions_view.feed(page)
                        self.assertEqual(
                            sessions_view.headers,
                            ["Title", "Created", "Updated", "Summary", "History"],
                            "The session listing keeps only concise columns — no session id,"
                            " agent, model, or message count among them.",
                        )
                        self.assertEqual(
                            [row["title"] for row in sessions_view.rows],
                            [
                                "Recolor the roadmap-done-mindmap priority pills",
                                "Fix the trusted card hover zoom",
                                "Empty probe session",
                            ],
                            "The initial listing holds exactly the repository's sessions of"
                            " the last 24 hours, newest first — nothing older loads.",
                        )
                        self.assertEqual(
                            [row["created"] for row in sessions_view.rows],
                            [
                                _expected_clock_text(session_times["ses_goalprobe"][0]),
                                _expected_clock_text(session_times["ses_dashboardprobe"][0]),
                                _expected_clock_text(session_times["ses_emptyprobe"][0]),
                            ],
                            "A row's created field shows only the session's clock time.",
                        )
                        self.assertEqual(
                            [row["updated"] for row in sessions_view.rows],
                            [
                                _expected_clock_text(session_times["ses_goalprobe"][1]),
                                _expected_clock_text(session_times["ses_dashboardprobe"][1]),
                                _expected_clock_text(session_times["ses_emptyprobe"][1]),
                            ],
                            "A row's updated field shows only the session's clock time.",
                        )
                        self.assertEqual(
                            [row["history"] for row in sessions_view.rows],
                            [
                                reverse("MMM:sessionHistory", args=["ses_goalprobe"]),
                                session_history_url,
                                reverse("MMM:sessionHistory", args=["ses_emptyprobe"]),
                            ],
                            "Every row opens its own session's read-only history.",
                        )
                        self.assertIn(
                            "user: Fix the hover zoom so trusted cards zoom too.",
                            sessions_view.rows[1]["summary"],
                        )
                        self.assertIn(
                            "assistant: Trusted cards zoom too now",
                            sessions_view.rows[1]["summary"],
                        )
                        for internal_text in (
                            "Weigh the zoom fix options",
                            "cd repo; grep -R zoom var/www/static",
                            "zoom rules live in cards.css",
                            "The server restarted while you were working.",
                            "The date is now: Sat Nov 28 2026",
                            "SUMMARY-TAIL-MARKER",
                        ):
                            self.assertNotIn(internal_text, page)
                        self.assertIn(
                            (
                                dashboard_url + "?sessions=all#sessions",
                                "Show sessions older than 24 hours",
                            ),
                            sessions_view.links,
                            "The listing carries the control that widens it beyond its day,"
                            " because the repository holds older sessions.",
                        )

                        all_sessions = self.client.get(
                            dashboard_url + "?sessions=all#sessions"
                        )
                        self.assertEqual(all_sessions.status_code, 200)
                        all_sessions_view = _DashboardSessions()
                        all_sessions_view.feed(all_sessions.content.decode())
                        self.assertEqual(
                            [row["title"] for row in all_sessions_view.rows],
                            [
                                "Recolor the roadmap-done-mindmap priority pills",
                                "Fix the trusted card hover zoom",
                                "Empty probe session",
                                "Implement the unified-project-tree goal",
                                "unified-project-tree follow-up",
                            ],
                            "The control widens the listing to every recorded session of the"
                            " repository, newest first.",
                        )
                        self.assertIn(
                            (dashboard_url + "#sessions", "Show only the last 24 hours"),
                            all_sessions_view.links,
                            "The widened listing carries the control back to the day-fresh one.",
                        )
                        all_overview_modes = _DashboardOverviewModes()
                        all_overview_modes.feed(all_sessions.content.decode())
                        self.assertEqual(
                            [
                                session["label"]
                                for session in all_overview_modes.modes[1]["sessions"]
                            ],
                            [
                                "Recolor the roadmap-done-mindmap priority pills",
                                "Fix the trusted card hover zoom",
                                "Empty probe session",
                                "Implement the unified-project-tree goal",
                            ],
                            "A widened listing keeps the overview's recent sessions bounded to"
                            " its own few, newest first, without counting what it leaves out.",
                        )
                        old_history = self.client.get(
                            reverse("MMM:sessionHistory", args=["ses_oldprobe"])
                        )
                        self.assertEqual(old_history.status_code, 200)
                        self.assertIn(
                            "The tree is unified; every goal hangs beneath its area.",
                            old_history.content.decode(),
                            "A session older than the listing's day keeps its complete history"
                            " once the listing is widened.",
                        )

                        history = self.client.get(session_history_url)
                        self.assertEqual(history.status_code, 200)
                        history_page = history.content.decode()
                        self.assertIn("Fix the trusted card hover zoom", history_page)
                        self.assertIn("coder", history_page)
                        self.assertIn("glm-5.3", history_page)
                        self.assertIn("SUMMARY-TAIL-MARKER", history_page)
                        history_meta = _BrowserDom(history_page).parse()
                        history_meta_text = history_meta.text_of(
                            history_meta.first_element("dashboardHistoryMeta")
                        )
                        self.assertIn(
                            _expected_session_stamp(session_times["ses_dashboardprobe"][0]),
                            history_meta_text,
                            "The history view's created field shows the day and the short"
                            " month beside the clock time.",
                        )
                        self.assertIn(
                            _expected_session_stamp(session_times["ses_dashboardprobe"][1]),
                            history_meta_text,
                            "The history view's updated field shows the day and the short"
                            " month beside the clock time.",
                        )
                        self.assertNotRegex(
                            history_meta_text,
                            r"\d{4}",
                            "No year renders where the user reads it — the day and the short"
                            " month carry the date, the hover title the full one.",
                        )
                        self.assertEqual(
                            history_meta.text_of(
                                history_meta.first_element("dashboardMessageTime")
                            ),
                            _expected_session_stamp(session_times["ses_dashboardprobe"][0]),
                            "A message's own time shows the day and the short month beside its"
                            " clock time, so a session that runs past midnight stays readable.",
                        )
                        message_positions = [
                            history_page.find(text)
                            for text in (
                                "Fix the hover zoom so trusted cards zoom too.",
                                "Weigh the zoom fix options",
                                "cd repo; grep -R zoom var/www/static",
                                "zoom rules live in cards.css",
                                "Trusted cards zoom too now; the fix is in the board styles.",
                                "Continuing after restart",
                                "The server restarted while you were working.",
                                "The date is now: Sat Nov 28 2026",
                                "succeeded",
                            )
                        ]
                        self.assertEqual(
                            message_positions,
                            sorted(message_positions),
                            "The session history must render every message in message order.",
                        )
                        self.assertNotIn(-1, message_positions)
                        history_forms = _DashboardFileForms()
                        history_forms.feed(history_page)
                        self.assertEqual(history_forms.forms, {})

                        empty_history = self.client.get(
                            reverse("MMM:sessionHistory", args=["ses_emptyprobe"])
                        )
                        self.assertEqual(empty_history.status_code, 200)
                        empty_history_page = empty_history.content.decode()
                        self.assertIn("Empty probe session", empty_history_page)
                        self.assertIn("This session has no recorded messages.", empty_history_page)

                        self.assertEqual(
                            self.client.get(
                                reverse("MMM:sessionHistory", args=["ses_otherrepoprobe"])
                            ).status_code,
                            404,
                        )
                        self.assertEqual(
                            self.client.get(
                                reverse("MMM:sessionHistory", args=["ses_nosuchsession"])
                            ).status_code,
                            404,
                        )

                        reordered = self.client.post(
                            candidate_order_url,
                            {
                                "path": "roadmap/dashboard-usability/memory-and-candidate-priorities/candidates.md",
                                "order": "1,0",
                            },
                        )
                        self.assertEqual(reordered.status_code, 302)
                        self.assertEqual(reordered["Location"], dashboard_url + "#memory")
                        self.assertEqual(
                            (
                                working_repo
                                / "roadmap"
                                / "dashboard-usability"
                                / "memory-and-candidate-priorities"
                                / "candidates.md"
                            ).read_text(),
                            "# memory-and-candidate-priorities candidates\n\n"
                            "## Probe second candidate\n"
                            "- Pattern: probe pattern two.\n"
                            "- Evidence: PR 41.\n"
                            "## Probe first candidate\n"
                            "- Pattern: probe pattern one.\n"
                            "- Evidence: PR 40.\n\n",
                        )
                        reloaded_candidates = _DashboardCandidateLists()
                        reloaded_candidates.feed(self.client.get(dashboard_url).content.decode())
                        self.assertEqual(
                            reloaded_candidates.lists[
                                "roadmap/dashboard-usability/memory-and-candidate-priorities/candidates.md"
                            ],
                            [("0", "Probe second candidate"), ("1", "Probe first candidate")],
                        )
                        self.assertEqual(
                            reloaded_candidates.lists["done/dashboard-usability/candidates.md"],
                            [("0", "Delivered probe candidate")],
                        )
                        self.assertEqual(
                            (working_repo / "STEERING.md").read_text(),
                            "Probe: steering note from before.",
                        )
                        rejected = self.client.post(
                            candidate_order_url,
                            {"path": "STEERING.md", "order": "1,0"},
                        )
                        self.assertEqual(rejected.status_code, 400)
                        self.assertEqual(
                            (working_repo / "STEERING.md").read_text(),
                            "Probe: steering note from before.",
                        )

                        idea_view = _DashboardIdeas()
                        idea_view.feed(page)
                        self.assertEqual(
                            idea_view.formAction,
                            capture_idea_url,
                            "The improving page's capture form posts to the idea-capture endpoint.",
                        )
                        self.assertTrue(
                            idea_view.textareaRequired,
                            "The capture textarea is required, so an empty idea cannot be submitted.",
                        )
                        self.assertEqual(
                            idea_view.ideas,
                            [],
                            "A repository that captured no ideas lists none — no placeholder text.",
                        )
                        captured_idea = self.client.post(
                            capture_idea_url,
                            {"idea": "Probe: an idea to pick up later, without a goal yet."},
                        )
                        self.assertEqual(captured_idea.status_code, 302)
                        self.assertEqual(
                            captured_idea["Location"],
                            dashboard_url + "#memory",
                            "An idea's capture lands back on the improving page that lists it.",
                        )
                        self.assertEqual(
                            (working_repo / "roadmap" / "ideas.md").read_text(),
                            "## Probe: an idea to pick up later, without a goal yet.\n",
                            "The first captured idea creates the roadmap's own ideas.md holding"
                            " the idea verbatim as one '## '-headed entry.",
                        )
                        captured_idea_page = self.client.get(dashboard_url).content.decode()
                        captured_idea_view = _DashboardIdeas()
                        captured_idea_view.feed(captured_idea_page)
                        self.assertEqual(
                            captured_idea_view.ideas,
                            [
                                {
                                    "title": "Probe: an idea to pick up later, without a goal yet.",
                                    "body": None,
                                }
                            ],
                            "The captured idea lists beneath the capture form for later review.",
                        )
                        self.client.post(
                            capture_idea_url,
                            {"idea": "Probe: a bigger idea.\nIt needs a second line of detail."},
                        )
                        self.assertEqual(
                            (working_repo / "roadmap" / "ideas.md").read_text(),
                            "## Probe: an idea to pick up later, without a goal yet.\n"
                            "## Probe: a bigger idea.\n"
                            "It needs a second line of detail.\n",
                            "Each further capture appends one entry after the earlier ideas, the"
                            " multiline text stored verbatim.",
                        )
                        appended_idea_view = _DashboardIdeas()
                        appended_idea_view.feed(self.client.get(dashboard_url).content.decode())
                        self.assertEqual(
                            appended_idea_view.ideas,
                            [
                                {
                                    "title": "Probe: an idea to pick up later, without a goal yet.",
                                    "body": None,
                                },
                                {
                                    "title": "Probe: a bigger idea.",
                                    "body": "It needs a second line of detail.\n",
                                },
                            ],
                            "The captured-ideas list shows every stored entry, newest last.",
                        )
                        self.assertEqual(
                            self.client.post(capture_idea_url, {"idea": "   "}).status_code,
                            400,
                            "An idea of nothing but whitespace is not captured.",
                        )
                        self.assertEqual(
                            (working_repo / "roadmap" / "ideas.md").read_text(),
                            "## Probe: an idea to pick up later, without a goal yet.\n"
                            "## Probe: a bigger idea.\n"
                            "It needs a second line of detail.\n",
                            "A rejected capture writes nothing.",
                        )
                        ideas_file = working_repo / "roadmap" / "ideas.md"
                        ideas_file.write_text(
                            ideas_file.read_text()
                            + "Parked question: which probe idea should the parked queue pick"
                            " up first?\n"
                        )
                        parked_ideas_view = _DashboardParkedQuestions()
                        parked_ideas_view.feed(self.client.get(dashboard_url).content.decode())
                        self.assertIsNone(parked_ideas_view.note)
                        self.assertEqual(
                            parked_ideas_view.rows[0],
                            {
                                "goal": None,
                                "goalPath": None,
                                "path": "roadmap/ideas.md",
                                "text": "Parked question: which probe idea should the parked queue"
                                " pick up first?",
                                "replyHref": None,
                                "replyLabel": None,
                            },
                            "A question parked in the roadmap's own ideas.md — where a prompt"
                            " that names no goal context lands — joins the queue at its top, the"
                            " most recently written file first, and links no goal because it"
                            " has none.",
                        )

                        mindmap_page = self.client.get(dashboard_url).content.decode()
                        mindmap_view = _DashboardMindmap()
                        mindmap_view.feed(mindmap_page)
                        self.assertEqual(
                            mindmap_view.formAction,
                            goal_order_url,
                            "The mindmap's drag must post to the goal-order endpoint.",
                        )
                        self.assertEqual(
                            mindmap_view.deleteFormAction,
                            delete_goals_url,
                            "The mindmap's delete must post to the delete-goals endpoint.",
                        )
                        for roadmap_goal in (
                            "roadmap/dashboard-usability",
                            "roadmap/dashboard-usability/unified-project-tree",
                            "roadmap/dashboard-usability/unified-project-tree/description-paths",
                            "roadmap/dashboard-usability/roadmap-done-mindmap",
                            "roadmap/dashboard-usability/memory-and-candidate-priorities/candidate-evidence",
                            "roadmap/second-area",
                            "roadmap/second-area/second-leaf",
                            "roadmap/second-area/another-leaf",
                        ):
                            self.assertTrue(
                                mindmap_view.nodes[roadmap_goal]["selectable"],
                                "Every roadmap goal carries the selection control deletion needs.",
                            )
                        self.assertFalse(
                            mindmap_view.nodes["done/dashboard-usability/agent-session-history"][
                                "selectable"
                            ],
                            "A delivered subgoal is history the plan cannot delete.",
                        )
                        self.assertEqual(
                            set(mindmap_view.nodes),
                            {
                                "roadmap/dashboard-usability",
                                "roadmap/dashboard-usability/unified-project-tree",
                                "roadmap/dashboard-usability/unified-project-tree/description-paths",
                                "roadmap/dashboard-usability/roadmap-done-mindmap",
                                "roadmap/dashboard-usability/memory-and-candidate-priorities/candidate-evidence",
                                "done/dashboard-usability/agent-session-history",
                                "roadmap/second-area",
                                "roadmap/second-area/second-leaf",
                                "roadmap/second-area/another-leaf",
                            },
                            "The mindmap renders the roadmap's goals and the completed subgoals of"
                            " work-in-progress goals — never a roadmap/ or done/ root node, and never"
                            " a done goal of an area the roadmap no longer tracks.",
                        )
                        self.assertEqual(
                            mindmap_view.roots,
                            {"roadmap/dashboard-usability", "roadmap/second-area"},
                            "The roadmap areas are the map's top-level nodes.",
                        )
                        for node_path, node in mindmap_view.nodes.items():
                            self.assertEqual(
                                node["section"],
                                "mindmap",
                                "Every mindmap node renders in the mindmap section.",
                            )
                        for node_with_children in (
                            "roadmap/dashboard-usability",
                            "roadmap/dashboard-usability/unified-project-tree",
                            "roadmap/second-area",
                        ):
                            self.assertTrue(
                                mindmap_view.nodes[node_with_children]["deeper"],
                                "A node whose goal has subgoals carries the drill-down control.",
                            )
                        for leaf_node in (
                            "roadmap/dashboard-usability/unified-project-tree/description-paths",
                            "roadmap/dashboard-usability/roadmap-done-mindmap",
                            "roadmap/dashboard-usability/memory-and-candidate-priorities/candidate-evidence",
                            "done/dashboard-usability/agent-session-history",
                            "roadmap/second-area/second-leaf",
                            "roadmap/second-area/another-leaf",
                        ):
                            self.assertFalse(
                                mindmap_view.nodes[leaf_node]["deeper"],
                                "A node whose goal has no subgoals carries no drill-down control.",
                            )
                        self.assertEqual(
                            mindmap_view.nodes["roadmap/dashboard-usability/unified-project-tree/description-paths"]["parent"],
                            "roadmap/dashboard-usability/unified-project-tree",
                        )
                        self.assertEqual(
                            mindmap_view.nodes[
                                "roadmap/dashboard-usability/memory-and-candidate-priorities/candidate-evidence"
                            ]["parent"],
                            "roadmap/dashboard-usability",
                            "A goal beneath a container without its own description hangs beneath its nearest goal ancestor.",
                        )
                        self.assertEqual(
                            mindmap_view.nodes["done/dashboard-usability/agent-session-history"]["parent"],
                            "roadmap/dashboard-usability",
                            "A completed subgoal hangs beneath the work-in-progress goal it was delivered under.",
                        )
                        self.assertEqual(
                            mindmap_view.nodes["roadmap/dashboard-usability"]["state"],
                            "wip",
                            "A goal that also exists under done/ is work in progress.",
                        )
                        self.assertEqual(
                            mindmap_view.nodes["roadmap/dashboard-usability/unified-project-tree"]["state"],
                            "wip",
                        )
                        self.assertEqual(
                            mindmap_view.nodes["done/dashboard-usability/agent-session-history"]["state"],
                            "done",
                            "A goal delivered beneath a work-in-progress goal is completed.",
                        )
                        self.assertEqual(
                            mindmap_view.nodes["roadmap/dashboard-usability/roadmap-done-mindmap"]["state"],
                            "planned",
                        )
                        self.assertEqual(
                            mindmap_view.nodes["roadmap/second-area"]["state"],
                            "planned",
                        )
                        self.assertEqual(
                            mindmap_view.nodes["roadmap/dashboard-usability"]["size"],
                            "9",
                            "A valid standalone size annotation overrides the descendant count.",
                        )
                        self.assertEqual(
                            mindmap_view.nodes["roadmap/dashboard-usability"]["descendants"],
                            "5",
                        )
                        self.assertEqual(
                            mindmap_view.nodes["roadmap/dashboard-usability/unified-project-tree"]["size"],
                            "1",
                            "An invalid size annotation falls back to the descendant count.",
                        )
                        self.assertEqual(
                            mindmap_view.nodes["roadmap/dashboard-usability/roadmap-done-mindmap"]["size"],
                            "0",
                            "Duplicate size annotations fall back to the descendant count.",
                        )
                        self.assertEqual(
                            mindmap_view.nodes["roadmap/second-area"]["size"],
                            "2",
                            "A goal without an annotation sizes by its descendant count.",
                        )
                        self.assertGreater(
                            float(mindmap_view.nodes["roadmap/dashboard-usability"]["scale"]),
                            float(
                                mindmap_view.nodes["roadmap/dashboard-usability/unified-project-tree"]["scale"]
                            ),
                            "A bigger goal renders a proportionally bigger node.",
                        )
                        first_color = mindmap_view.nodes[
                            "roadmap/dashboard-usability/unified-project-tree"
                        ]["color"]
                        second_color = mindmap_view.nodes[
                            "roadmap/dashboard-usability/roadmap-done-mindmap"
                        ]["color"]
                        self.assertNotEqual(first_color, second_color)
                        for listed_goal in (
                            "roadmap/dashboard-usability/unified-project-tree",
                            "roadmap/dashboard-usability/roadmap-done-mindmap",
                        ):
                            self.assertTrue(
                                mindmap_view.nodes[listed_goal]["draggable"],
                                "A goal its area's level-1 description lists can be dragged into a new order.",
                            )
                            self.assertEqual(
                                mindmap_view.nodes[listed_goal]["orderPath"],
                                "roadmap/dashboard-usability/description.txt",
                            )
                        for listed_goal in (
                            "roadmap/second-area/second-leaf",
                            "roadmap/second-area/another-leaf",
                        ):
                            self.assertTrue(mindmap_view.nodes[listed_goal]["draggable"])
                            self.assertEqual(
                                mindmap_view.nodes[listed_goal]["orderPath"],
                                "roadmap/second-area/description.txt",
                            )
                            self.assertEqual(
                                mindmap_view.nodes[listed_goal]["color"],
                                first_color if listed_goal == "roadmap/second-area/second-leaf" else second_color,
                                "The first priority position paints the same color under every area.",
                            )
                        for unprioritized in (
                            "roadmap/dashboard-usability/unified-project-tree/description-paths",
                            "roadmap/dashboard-usability/memory-and-candidate-priorities/candidate-evidence",
                            "done/dashboard-usability/agent-session-history",
                        ):
                            self.assertIsNone(
                                mindmap_view.nodes[unprioritized]["color"],
                                "An unlisted goal and a completed subgoal carry no priority color.",
                            )
                            self.assertFalse(mindmap_view.nodes[unprioritized]["draggable"])
                        for listed_area in (
                            "roadmap/dashboard-usability",
                            "roadmap/second-area",
                        ):
                            self.assertTrue(
                                mindmap_view.nodes[listed_area]["draggable"],
                                "An area the roadmap's own listing names can be dragged into a new order.",
                            )
                            self.assertEqual(
                                mindmap_view.nodes[listed_area]["orderPath"],
                                "roadmap/description.txt",
                                "The root drag saves the roadmap's own area listing.",
                            )
                        self.assertEqual(
                            mindmap_view.nodes["roadmap/dashboard-usability"]["color"],
                            first_color,
                            "The first listed area paints the same color as the first listed subgoal.",
                        )
                        self.assertEqual(
                            mindmap_view.nodes["roadmap/second-area"]["color"],
                            second_color,
                            "The last listed area paints the last priority color.",
                        )
                        self.assertLess(
                            mindmap_view.nodes["roadmap/dashboard-usability/unified-project-tree"]["index"],
                            mindmap_view.nodes["roadmap/dashboard-usability/roadmap-done-mindmap"]["index"],
                            "The rendered child order is the subgoal-list order.",
                        )
                        self.assertLess(
                            mindmap_view.nodes["roadmap/dashboard-usability/roadmap-done-mindmap"]["index"],
                            mindmap_view.nodes[
                                "roadmap/dashboard-usability/memory-and-candidate-priorities/candidate-evidence"
                            ]["index"],
                            "An unlisted goal follows the listed ones.",
                        )
                        self.assertLess(
                            mindmap_view.nodes[
                                "roadmap/dashboard-usability/memory-and-candidate-priorities/candidate-evidence"
                            ]["index"],
                            mindmap_view.nodes["done/dashboard-usability/agent-session-history"]["index"],
                            "A completed subgoal follows the area's roadmap goals.",
                        )

                        reordered_goals = self.client.post(
                            goal_order_url,
                            {
                                "path": "roadmap/dashboard-usability/description.txt",
                                "order": "roadmap-done-mindmap,unified-project-tree",
                                "level": "2",
                                "focus": "roadmap/dashboard-usability",
                            },
                        )
                        self.assertEqual(reordered_goals.status_code, 302)
                        self.assertEqual(
                            reordered_goals["Location"],
                            dashboard_url + "?level=2&focus=roadmap/dashboard-usability#mindmap",
                            "The drag's save lands back on the mindmap, reopened at the level and"
                            " drill focus the drag happened in.",
                        )
                        self.assertEqual(
                            (
                                working_repo
                                / "roadmap"
                                / "dashboard-usability"
                                / "description.txt"
                            ).read_text(),
                            "Probe: freshly designed untracked roadmap area with drag-ordered subgoals.\n\n"
                            "Subgoals:\n"
                            "- [ ] roadmap-done-mindmap\n"
                            "- [ ] unified-project-tree\n"
                            "\n"
                            "size: 9\n",
                            "The drag rewrites only the subgoal-list lines, each moved whole with its own prose; every other line stays.",
                        )
                        self.assertEqual(
                            (working_repo / "STEERING.md").read_text(),
                            "Probe: steering note from before.",
                            "Goal priority never lands in STEERING.md.",
                        )
                        self.assertEqual(
                            (working_repo / "done" / "dashboard-usability" / "description.txt").read_text(),
                            "Probe: delivered dashboard usability groundwork.\n\n"
                            "Subgoals:\n"
                            "- [x] unified-project-tree\n"
                            "- [x] agent-session-history\n",
                            "One area's reorder rewrites only its own level-1 description file.",
                        )
                        reloaded_mindmap = _DashboardMindmap()
                        reloaded_mindmap.feed(self.client.get(dashboard_url).content.decode())
                        self.assertLess(
                            reloaded_mindmap.nodes["roadmap/dashboard-usability/roadmap-done-mindmap"]["index"],
                            reloaded_mindmap.nodes["roadmap/dashboard-usability/unified-project-tree"]["index"],
                            "The dragged order persists after reload.",
                        )
                        self.assertEqual(
                            reloaded_mindmap.nodes[
                                "roadmap/dashboard-usability/roadmap-done-mindmap"
                            ]["color"],
                            first_color,
                            "The first position's color follows the goal dragged into it.",
                        )
                        self.assertEqual(
                            reloaded_mindmap.nodes[
                                "roadmap/dashboard-usability/unified-project-tree"
                            ]["color"],
                            second_color,
                        )

                        for rejected_order in (
                            {"path": "STEERING.md", "order": "roadmap-done-mindmap,unified-project-tree"},
                            {
                                "path": "roadmap/dashboard-usability/unified-project-tree/description.txt",
                                "order": "description-paths",
                            },
                            {
                                "path": "roadmap/not-an-area/description.txt",
                                "order": "roadmap-done-mindmap,unified-project-tree",
                            },
                            {"path": "roadmap/dashboard-usability/description.txt", "order": "roadmap-done-mindmap"},
                            {
                                "path": "roadmap/dashboard-usability/description.txt",
                                "order": "roadmap-done-mindmap,unified-project-tree,unknown-goal",
                            },
                            {
                                "path": "roadmap/dashboard-usability/description.txt",
                                "order": "roadmap-done-mindmap,roadmap-done-mindmap",
                            },
                            {
                                "path": "../outside/description.txt",
                                "order": "roadmap-done-mindmap,unified-project-tree",
                            },
                            {
                                "path": "roadmap/description.txt",
                                "order": "dashboard-usability,unknown-area",
                            },
                        ):
                            self.assertEqual(
                                self.client.post(goal_order_url, rejected_order).status_code,
                                400,
                                f"A goal order outside the displayed level-1 descriptions and the"
                                f" roadmap's own listing is rejected: {rejected_order}",
                            )
                        self.assertEqual(
                            (
                                working_repo
                                / "roadmap"
                                / "dashboard-usability"
                                / "description.txt"
                            ).read_text(),
                            "Probe: freshly designed untracked roadmap area with drag-ordered subgoals.\n\n"
                            "Subgoals:\n"
                            "- [ ] roadmap-done-mindmap\n"
                            "- [ ] unified-project-tree\n"
                            "\n"
                            "size: 9\n",
                            "A rejected order writes nothing.",
                        )
                        self.assertFalse((Path(scratch) / "outside").exists())

                        reordered_roots = self.client.post(
                            goal_order_url,
                            {
                                "path": "roadmap/description.txt",
                                "order": "second-area,dashboard-usability",
                            },
                        )
                        self.assertEqual(reordered_roots.status_code, 302)
                        self.assertEqual(
                            reordered_roots["Location"],
                            dashboard_url + "?level=1&focus=#mindmap",
                            "The root drag's save lands back on the mindmap's top level.",
                        )
                        self.assertEqual(
                            (working_repo / "roadmap" / "description.txt").read_text(),
                            "Probe: the roadmap's own area listing, drag-ordered from the top level.\n\n"
                            "- [ ] second-area\n"
                            "- [ ] dashboard-usability\n",
                            "The root drag rewrites only the area-listing lines, each moved whole;"
                            " every other line and every area's own description stay.",
                        )
                        reloaded_roots = _DashboardMindmap()
                        reloaded_roots.feed(self.client.get(dashboard_url).content.decode())
                        self.assertLess(
                            reloaded_roots.nodes["roadmap/second-area"]["index"],
                            reloaded_roots.nodes["roadmap/dashboard-usability"]["index"],
                            "The dragged area renders first among the roots after the save.",
                        )
                        self.assertEqual(
                            reloaded_roots.nodes["roadmap/second-area"]["color"],
                            first_color,
                            "The dragged area takes the first priority color after the save.",
                        )
                        self.assertEqual(
                            reloaded_roots.nodes["roadmap/dashboard-usability"]["color"],
                            second_color,
                        )

                        saved_rule = self.client.post(
                            file_save_url,
                            {
                                "path": "rules/probe-rule.md",
                                "content": "Probe: rule edited from the dashboard.",
                            },
                        )
                        self.assertEqual(saved_rule.status_code, 302)
                        self.assertEqual(
                            saved_rule["Location"],
                            dashboard_url + "?saved=rules/probe-rule.md#rules",
                        )
                        self.assertEqual(
                            (working_repo / "rules" / "probe-rule.md").read_text(),
                            "Probe: rule edited from the dashboard.",
                        )
                        reloaded = self.client.get(saved_rule["Location"])
                        reloaded_page = reloaded.content.decode()
                        self.assertIn("Probe: rule edited from the dashboard.", reloaded_page)
                        self.assertIn("Saved rules/probe-rule.md", reloaded_page)

                        saved_context_file = self.client.post(
                            file_save_url,
                            {
                                "path": "AGENTS.md",
                                "content": "Probe: repository guidance, edited from the agents page.\n",
                            },
                        )
                        self.assertEqual(saved_context_file.status_code, 302)
                        self.assertEqual(
                            saved_context_file["Location"],
                            dashboard_url + "?saved=AGENTS.md#agents",
                            "A context file's save lands back on the agents page that shows it.",
                        )
                        self.assertEqual(
                            (working_repo / "AGENTS.md").read_text(),
                            "Probe: repository guidance, edited from the agents page.\n",
                        )
                        reloaded_agents_page = self.client.get(saved_context_file["Location"])
                        self.assertIn(
                            "Saved AGENTS.md",
                            reloaded_agents_page.content.decode(),
                        )

                        saved_description = self.client.post(
                            file_save_url,
                            {
                                "path": "roadmap/dashboard-usability/roadmap-done-mindmap/description.txt",
                                "content": "Probe: planned mindmap goal, edited from the sidebar.\n",
                            },
                        )
                        self.assertEqual(saved_description.status_code, 302)
                        self.assertEqual(
                            saved_description["Location"],
                            dashboard_url
                            + "?saved=roadmap/dashboard-usability/roadmap-done-mindmap/description.txt"
                            "#mindmap",
                            "A description saved from the mindmap's sidebar lands back on the mindmap.",
                        )
                        self.assertEqual(
                            (
                                working_repo
                                / "roadmap"
                                / "dashboard-usability"
                                / "roadmap-done-mindmap"
                                / "description.txt"
                            ).read_text(),
                            "Probe: planned mindmap goal, edited from the sidebar.\n",
                        )
                        reloaded_description = self.client.get(saved_description["Location"])
                        reloaded_description_page = reloaded_description.content.decode()
                        self.assertIn(
                            "Saved roadmap/dashboard-usability/roadmap-done-mindmap/description.txt",
                            reloaded_description_page,
                        )
                        reloaded_details = _DashboardMindmapDetails()
                        reloaded_details.feed(reloaded_description_page)
                        self.assertEqual(
                            reloaded_details.details["roadmap/dashboard-usability/roadmap-done-mindmap"][
                                "content"
                            ],
                            "Probe: planned mindmap goal, edited from the sidebar.\n",
                            "The saved description's updated content reaches the sidebar's"
                            " editable field.",
                        )
                        saved_completed_description = self.client.post(
                            file_save_url,
                            {
                                "path": "done/dashboard-usability/agent-session-history/description.txt",
                                "content": "Probe: delivered session history, edited from the sidebar.\n",
                            },
                        )
                        self.assertEqual(saved_completed_description.status_code, 302)
                        self.assertEqual(
                            saved_completed_description["Location"],
                            dashboard_url
                            + "?saved=done/dashboard-usability/agent-session-history/description.txt"
                            "#mindmap",
                            "A completed subgoal's description stays editable from the sidebar.",
                        )

                        for undisplayed_description in (
                            "done/unrelated-done-area/stray-delivered/description.txt",
                        ):
                            rejected_mindmap_file = self.client.post(
                                file_save_url,
                                {"path": undisplayed_description, "content": "Probe: tampered."},
                            )
                            self.assertEqual(
                                rejected_mindmap_file.status_code,
                                400,
                                "A description no dashboard section displays cannot be saved:"
                                + undisplayed_description,
                            )
                        self.assertEqual(
                            (
                                working_repo
                                / "done"
                                / "unrelated-done-area"
                                / "stray-delivered"
                                / "description.txt"
                            ).read_text(),
                            "Probe: delivered goal of an area the roadmap no longer tracks.",
                            "A delivered subgoal's description, displayed by no section, stays"
                            " unwritable.",
                        )

                        (working_repo / "undisplayed-notes.md").write_text("Probe: never displayed.")
                        rejected_undisplayed = self.client.post(
                            file_save_url,
                            {"path": "undisplayed-notes.md", "content": "Probe: tampered."},
                        )
                        self.assertEqual(rejected_undisplayed.status_code, 400)
                        self.assertEqual(
                            (working_repo / "undisplayed-notes.md").read_text(),
                            "Probe: never displayed.",
                        )
                        rejected_missing = self.client.post(
                            file_save_url,
                            {
                                "path": "roadmap/not-a-goal/description.txt",
                                "content": "Probe: never created.",
                            },
                        )
                        self.assertEqual(rejected_missing.status_code, 400)
                        self.assertFalse((working_repo / "roadmap" / "not-a-goal").exists())
                        rejected_outside = self.client.post(
                            file_save_url,
                            {"path": "../outside.md", "content": "Probe: stays outside."},
                        )
                        self.assertEqual(rejected_outside.status_code, 400)
                        self.assertFalse((Path(scratch) / "outside.md").exists())
                        self.assertNotIn(
                            "Saved undisplayed-notes.md",
                            self.client.get(
                                dashboard_url + "?saved=undisplayed-notes.md"
                            ).content.decode(),
                        )

                        saved = self.client.post(save_url, {"steering": "Ship the dashboard polish first."})
                        self.assertEqual(saved.status_code, 302)
                        self.assertEqual(
                            saved["Location"],
                            dashboard_url + "#sessions",
                            "The steering save lands back on the operational page that"
                            " carries the steering edit.",
                        )
                        self.assertEqual(
                            (working_repo / "STEERING.md").read_text(),
                            "Ship the dashboard polish first.",
                        )
                        self.assertIn(
                            "Ship the dashboard polish first.",
                            self.client.get(dashboard_url).content.decode(),
                        )

                        priorities_page = self.client.get(dashboard_url).content.decode()
                        priorities_view = _DashboardSections()
                        priorities_view.feed(priorities_page)
                        self.assertEqual(
                            priorities_view.sections["priorities"]["navTargets"],
                            ["mindmap"],
                            "The top priorities page links back to the planning page while"
                            " nothing is marked.",
                        )
                        priorities_overview = _DashboardOverviewModes()
                        priorities_overview.feed(priorities_page)
                        self.assertEqual(
                            priorities_overview.modes[1]["quote"],
                            "Ship the dashboard polish first.",
                            "A saved steering note reaches the operational summary's steering"
                            " line.",
                        )
                        unmarked_forms = _DashboardPriorityForms()
                        unmarked_forms.feed(priorities_page)
                        self.assertEqual(
                            [form["section"] for form in unmarked_forms.forms if form["action"] != toggle_priority_url],
                            [],
                            "Every marking checkbox posts to the planning-priority endpoint.",
                        )
                        self.assertEqual(
                            [(form["path"], form["candidate"]) for form in unmarked_forms.forms if form["section"] == "rules"],
                            [("rules/probe-rule.md", "")],
                            "Every rule file in rules/ carries a marking checkbox; the rules.md version log, a log and not a rule, carries none.",
                        )
                        self.assertEqual(
                            [
                                (form["path"], form["candidate"])
                                for form in unmarked_forms.forms
                                if form["section"] == "memory"
                            ],
                            [
                                (
                                    "roadmap/dashboard-usability/memory-and-candidate-priorities/candidates.md",
                                    "Probe second candidate",
                                ),
                                (
                                    "roadmap/dashboard-usability/memory-and-candidate-priorities/candidates.md",
                                    "Probe first candidate",
                                ),
                                ("done/dashboard-usability/candidates.md", "Delivered probe candidate"),
                            ],
                            "Every candidate row carries a marking checkbox in the memory view.",
                        )
                        self.assertFalse(
                            any(form["checked"] for form in unmarked_forms.forms),
                            "Nothing renders marked before anything is marked.",
                        )
                        self.assertEqual(
                            [form for form in unmarked_forms.forms if form["section"] == "priorities"],
                            [],
                            "The top-priorities section lists nothing while nothing is marked.",
                        )

                        marked_rule = self.client.post(
                            toggle_priority_url,
                            {"path": "rules/probe-rule.md", "candidate": "", "from": "rules", "mark": "true"},
                        )
                        self.assertEqual(marked_rule.status_code, 302)
                        self.assertEqual(marked_rule["Location"], dashboard_url + "#rules")
                        self.assertEqual(
                            (working_repo / "rules" / "probe-rule.md").read_text(),
                            "priority: current\nProbe: rule edited from the dashboard.",
                            "Marking writes the standalone marker line into the rule's file.",
                        )
                        marked_candidate = self.client.post(
                            toggle_priority_url,
                            {
                                "path": "roadmap/dashboard-usability/memory-and-candidate-priorities/candidates.md",
                                "candidate": "Probe first candidate",
                                "from": "memory",
                                "mark": "true",
                            },
                        )
                        self.assertEqual(marked_candidate.status_code, 302)
                        self.assertEqual(marked_candidate["Location"], dashboard_url + "#memory")
                        self.assertEqual(
                            (
                                working_repo
                                / "roadmap"
                                / "dashboard-usability"
                                / "memory-and-candidate-priorities"
                                / "candidates.md"
                            ).read_text(),
                            "# memory-and-candidate-priorities candidates\n\n"
                            "## Probe second candidate\n"
                            "- Pattern: probe pattern two.\n"
                            "- Evidence: PR 41.\n"
                            "## Probe first candidate\n"
                            "priority: current\n"
                            "- Pattern: probe pattern one.\n"
                            "- Evidence: PR 40.\n\n",
                            "Marking writes the standalone marker line beneath the candidate's own"
                            " heading, leaving the file's candidate order and every other byte alone.",
                        )

                        marked_page = self.client.get(dashboard_url).content.decode()
                        marked_sections = _DashboardSections()
                        marked_sections.feed(marked_page)
                        marked_forms = _DashboardPriorityForms()
                        marked_forms.feed(marked_page)
                        self.assertEqual(
                            [
                                (form["candidate"], form["path"])
                                for form in marked_forms.forms
                                if form["section"] == "priorities"
                            ],
                            [
                                ("", "rules/probe-rule.md"),
                                (
                                    "Probe first candidate",
                                    "roadmap/dashboard-usability/memory-and-candidate-priorities/candidates.md",
                                ),
                            ],
                            "The top-priorities section lists exactly the marked rule and candidate.",
                        )
                        self.assertTrue(
                            all(
                                form["checked"] and form["from"] == "priorities"
                                for form in marked_forms.forms
                                if form["section"] == "priorities"
                            ),
                            "A marked row's checkbox renders checked in the section it was marked from.",
                        )
                        self.assertIn(
                            "rules/probe-rule.md",
                            "".join(marked_sections.sections["priorities"]["text"]),
                        )
                        self.assertIn(
                            "Probe first candidate",
                            "".join(marked_sections.sections["priorities"]["text"]),
                        )
                        self.assertIn(
                            "probe pattern one",
                            "".join(marked_sections.sections["priorities"]["text"]),
                            "The priorities view shows the marked candidate's own substance.",
                        )
                        rules_forms = [form for form in marked_forms.forms if form["section"] == "rules"]
                        self.assertEqual(
                            [form["path"] for form in rules_forms],
                            ["rules/probe-rule.md"],
                            "The rules view keeps every rule's checkbox.",
                        )
                        self.assertTrue(rules_forms[0]["checked"])
                        candidates_forms = [form for form in marked_forms.forms if form["section"] == "memory"]
                        self.assertEqual(
                            [(form["candidate"], form["checked"]) for form in candidates_forms],
                            [
                                ("Probe second candidate", False),
                                ("Probe first candidate", True),
                                ("Delivered probe candidate", False),
                            ],
                            "The memory view keeps every candidate row's checkbox, only the marked one checked.",
                        )
                        self.assertIn(
                            "Probe: version log of the rules.",
                            "".join(marked_sections.sections["rules"]["text"]),
                            "The rules view still shows the unmarkable version log beside the marked rule.",
                        )

                        unmarked_rule = self.client.post(
                            toggle_priority_url,
                            {"path": "rules/probe-rule.md", "candidate": "", "from": "priorities", "mark": "false"},
                        )
                        self.assertEqual(unmarked_rule.status_code, 302)
                        self.assertEqual(unmarked_rule["Location"], dashboard_url + "#priorities")
                        self.assertEqual(
                            (working_repo / "rules" / "probe-rule.md").read_text(),
                            "Probe: rule edited from the dashboard.",
                            "Unmarking removes the marker line and restores the rule's text exactly.",
                        )
                        unmarked_rule_forms = _DashboardPriorityForms()
                        unmarked_rule_forms.feed(self.client.get(dashboard_url).content.decode())
                        self.assertEqual(
                            [
                                (form["candidate"], form["path"])
                                for form in unmarked_rule_forms.forms
                                if form["section"] == "priorities"
                            ],
                            [
                                (
                                    "Probe first candidate",
                                    "roadmap/dashboard-usability/memory-and-candidate-priorities/candidates.md",
                                )
                            ],
                            "Unmarking from the top-priorities section removes the item from it.",
                        )

                        reordered_marked = self.client.post(
                            candidate_order_url,
                            {
                                "path": "roadmap/dashboard-usability/memory-and-candidate-priorities/candidates.md",
                                "order": "1,0",
                            },
                        )
                        self.assertEqual(reordered_marked.status_code, 302)
                        self.assertEqual(
                            (
                                working_repo
                                / "roadmap"
                                / "dashboard-usability"
                                / "memory-and-candidate-priorities"
                                / "candidates.md"
                            ).read_text(),
                            "# memory-and-candidate-priorities candidates\n\n"
                            "## Probe first candidate\n"
                            "priority: current\n"
                            "- Pattern: probe pattern one.\n"
                            "- Evidence: PR 40.\n\n"
                            "## Probe second candidate\n"
                            "- Pattern: probe pattern two.\n"
                            "- Evidence: PR 41.\n",
                            "A reorder moves the marked candidate section whole, its marker line with it.",
                        )
                        reordered_marked_forms = _DashboardPriorityForms()
                        reordered_marked_forms.feed(self.client.get(dashboard_url).content.decode())
                        self.assertEqual(
                            [
                                (form["candidate"], form["checked"])
                                for form in reordered_marked_forms.forms
                                if form["section"] == "memory"
                            ],
                            [
                                ("Probe first candidate", True),
                                ("Probe second candidate", False),
                                ("Delivered probe candidate", False),
                            ],
                            "The memory view keeps showing every candidate, the marked one still checked.",
                        )

                        unmarked_candidate = self.client.post(
                            toggle_priority_url,
                            {
                                "path": "roadmap/dashboard-usability/memory-and-candidate-priorities/candidates.md",
                                "candidate": "Probe first candidate",
                                "from": "priorities",
                                "mark": "false",
                            },
                        )
                        self.assertEqual(unmarked_candidate.status_code, 302)
                        self.assertEqual(unmarked_candidate["Location"], dashboard_url + "#priorities")
                        self.assertEqual(
                            (
                                working_repo
                                / "roadmap"
                                / "dashboard-usability"
                                / "memory-and-candidate-priorities"
                                / "candidates.md"
                            ).read_text(),
                            "# memory-and-candidate-priorities candidates\n\n"
                            "## Probe first candidate\n"
                            "- Pattern: probe pattern one.\n"
                            "- Evidence: PR 40.\n\n"
                            "## Probe second candidate\n"
                            "- Pattern: probe pattern two.\n"
                            "- Evidence: PR 41.\n",
                            "Unmarking removes the marker line from the candidate's section alone.",
                        )
                        unmarked_candidate_forms = _DashboardPriorityForms()
                        unmarked_candidate_forms.feed(self.client.get(dashboard_url).content.decode())
                        self.assertEqual(
                            [form for form in unmarked_candidate_forms.forms if form["section"] == "priorities"],
                            [],
                            "With everything unmarked the top-priorities page lists nothing.",
                        )

                        for rejected_mark in (
                            {"path": "rules.md", "candidate": ""},
                            {"path": "STEERING.md", "candidate": ""},
                            {"path": "rules/no-such-rule.md", "candidate": ""},
                            {"path": "../outside.md", "candidate": ""},
                            {"path": "rules/probe-rule.md", "candidate": "Probe first candidate"},
                            {
                                "path": "roadmap/dashboard-usability/memory-and-candidate-priorities/candidates.md",
                                "candidate": "No such candidate",
                            },
                            {
                                "path": "done/dashboard-usability/candidates.md",
                                "candidate": "",
                            },
                        ):
                            self.assertEqual(
                                self.client.post(
                                    toggle_priority_url, {**rejected_mark, "from": "rules", "mark": "true"}
                                ).status_code,
                                400,
                                "A mark outside the markable rules and candidates is rejected:"
                                f" {rejected_mark}",
                            )
                        self.assertEqual(
                            (working_repo / "rules.md").read_text(),
                            "Probe: version log of the rules.",
                        )
                        self.assertEqual(
                            (working_repo / "STEERING.md").read_text(),
                            "Ship the dashboard polish first.",
                        )
                        self.assertFalse((working_repo / "rules" / "no-such-rule.md").exists())
                        self.assertFalse((Path(scratch) / "outside.md").exists())

                        for rejected_deletion in (
                            "",
                            "done/dashboard-usability/agent-session-history",
                            "roadmap/dashboard-usability/description.txt",
                            "roadmap/not-a-goal",
                            "../outside",
                        ):
                            self.assertEqual(
                                self.client.post(
                                    delete_goals_url, {"paths": rejected_deletion}
                                ).status_code,
                                400,
                                "A selection outside the roadmap's goal directories is rejected:"
                                f" {rejected_deletion!r}",
                            )
                        self.assertTrue(
                            (working_repo / "roadmap" / "dashboard-usability" / "unified-project-tree").is_dir(),
                            "A rejected deletion writes nothing.",
                        )
                        self.assertFalse((Path(scratch) / "outside").exists())

                        deleted = self.client.post(
                            delete_goals_url,
                            {
                                "paths": (
                                    "roadmap/dashboard-usability/unified-project-tree,"
                                    "roadmap/second-area,"
                                    "roadmap/second-area/second-leaf"
                                )
                            },
                        )
                        self.assertEqual(deleted.status_code, 302)
                        self.assertEqual(
                            deleted["Location"],
                            dashboard_url + "?level=1&focus=#mindmap",
                            "The deletion lands back on the mindmap's top level when no view state"
                            " was posted.",
                        )
                        self.assertFalse(
                            (working_repo / "roadmap" / "dashboard-usability" / "unified-project-tree").exists()
                        )
                        self.assertFalse((working_repo / "roadmap" / "second-area").exists())
                        self.assertEqual(
                            (
                                working_repo
                                / "done"
                                / "dashboard-usability"
                                / "unified-project-tree"
                                / "description.txt"
                            ).read_text(),
                            "Probe: delivered unified tree.",
                            "A deleted roadmap goal keeps its delivered record under done/.",
                        )
                        self.assertEqual(
                            (
                                working_repo / "roadmap" / "dashboard-usability" / "description.txt"
                            ).read_text(),
                            "Probe: freshly designed untracked roadmap area with drag-ordered subgoals.\n\n"
                            "Subgoals:\n"
                            "- [ ] roadmap-done-mindmap\n"
                            "\n"
                            "size: 9\n",
                            "The deleted goals leave the area's plan text; every other line stays.",
                        )
                        self.assertEqual(
                            (working_repo / "roadmap" / "description.txt").read_text(),
                            "Probe: the roadmap's own area listing, drag-ordered from the top level.\n\n"
                            "- [ ] dashboard-usability\n",
                            "A deleted area leaves the roadmap's own listing; every other line stays.",
                        )
                        self.assertEqual(
                            (working_repo / "STEERING.md").read_text(),
                            "Ship the dashboard polish first.",
                        )
                        deleted_view = _DashboardMindmap()
                        deleted_view.feed(self.client.get(dashboard_url).content.decode())
                        self.assertEqual(
                            set(deleted_view.nodes),
                            {
                                "roadmap/dashboard-usability",
                                "roadmap/dashboard-usability/roadmap-done-mindmap",
                                "roadmap/dashboard-usability/memory-and-candidate-priorities/candidate-evidence",
                                "done/dashboard-usability/agent-session-history",
                                "done/dashboard-usability/unified-project-tree",
                            },
                            "The deleted goals leave the plan; a deleted work-in-progress goal's"
                            " delivered record surfaces as a completed subgoal of its area.",
                        )
                        self.assertEqual(
                            deleted_view.nodes["done/dashboard-usability/unified-project-tree"][
                                "state"
                            ],
                            "done",
                            "The surfaced record renders completed, not planned.",
                        )
                        self.assertNotIn(
                            "roadmap/dashboard-usability/unified-project-tree/description-paths",
                            deleted_view.nodes,
                            "A deleted goal's roadmap subgoals go with it.",
                        )

                        created_goal = self.client.post(
                            create_goal_url,
                            {
                                "parent": "roadmap/dashboard-usability",
                                "name": "probe-created-goal",
                            },
                        )
                        self.assertEqual(created_goal.status_code, 302)
                        self.assertEqual(
                            created_goal["Location"],
                            dashboard_url
                            + "?saved=roadmap/dashboard-usability/probe-created-goal/description.txt"
                            "#mindmap",
                            "A created goal's save lands back on the mindmap with the new goal's"
                            " description as the saved one, so the sidebar opens it.",
                        )
                        self.assertEqual(
                            (
                                working_repo
                                / "roadmap"
                                / "dashboard-usability"
                                / "probe-created-goal"
                                / "description.txt"
                            ).read_text(),
                            "",
                            "The created goal carries its own empty description, ready for the"
                            " sidebar's edit form.",
                        )
                        self.assertEqual(
                            (
                                working_repo
                                / "roadmap"
                                / "dashboard-usability"
                                / "description.txt"
                            ).read_text(),
                            "Probe: freshly designed untracked roadmap area with drag-ordered subgoals.\n\n"
                            "Subgoals:\n"
                            "- [ ] roadmap-done-mindmap\n"
                            "\n"
                            "size: 9\n"
                            "- [ ] probe-created-goal\n",
                            "The created goal is listed by a subgoal line appended to its parent's"
                            " own description, so it joins the drag-ordered plan line.",
                        )
                        created_page = self.client.get(created_goal["Location"]).content.decode()
                        self.assertIn(
                            "Saved roadmap/dashboard-usability/probe-created-goal/description.txt",
                            created_page,
                        )
                        created_view = _DashboardMindmap()
                        created_view.feed(created_page)
                        self.assertEqual(
                            created_view.nodes["roadmap/dashboard-usability/probe-created-goal"]["parent"],
                            "roadmap/dashboard-usability",
                            "The created goal renders beneath the goal it was created for.",
                        )

                        created_area = self.client.post(
                            create_goal_url,
                            {"parent": "roadmap", "name": "probe-new-area"},
                        )
                        self.assertEqual(created_area.status_code, 302)
                        self.assertEqual(
                            (working_repo / "roadmap" / "probe-new-area" / "description.txt").read_text(),
                            "",
                            "A goal created at the top level is a new area carrying its own description.",
                        )
                        self.assertEqual(
                            (working_repo / "roadmap" / "description.txt").read_text(),
                            "Probe: the roadmap's own area listing, drag-ordered from the top level.\n\n"
                            "- [ ] dashboard-usability\n"
                            "- [ ] probe-new-area\n",
                            "A goal created at the top level is listed by the roadmap's own listing.",
                        )
                        created_area_view = _DashboardMindmap()
                        created_area_view.feed(self.client.get(dashboard_url).content.decode())
                        self.assertIn(
                            "roadmap/probe-new-area",
                            created_area_view.roots,
                            "The created area renders as the map's top-level node.",
                        )

                        for rejected_creation in (
                            {"parent": "done/dashboard-usability", "name": "probe-rejected"},
                            {"parent": "STEERING.md", "name": "probe-rejected"},
                            {"parent": "roadmap/not-a-goal", "name": "probe-rejected"},
                            {"parent": "../outside", "name": "probe-rejected"},
                            {"parent": "roadmap/dashboard-usability", "name": "roadmap-done-mindmap"},
                            {"parent": "roadmap/dashboard-usability", "name": "bad,name"},
                            {"parent": "roadmap/dashboard-usability", "name": ".hidden-goal"},
                            {"parent": "roadmap/dashboard-usability", "name": "a/b"},
                            {"parent": "roadmap/dashboard-usability", "name": ""},
                        ):
                            self.assertEqual(
                                self.client.post(create_goal_url, rejected_creation).status_code,
                                400,
                                "A goal creation outside the roadmap's goals, or a name that is not"
                                f" one safe unused directory segment, is rejected: {rejected_creation}",
                            )
                        self.assertFalse(
                            (working_repo / "done" / "dashboard-usability" / "probe-rejected").exists()
                        )
                        self.assertFalse(
                            (working_repo / "roadmap" / "dashboard-usability" / "probe-rejected").exists()
                        )
                        self.assertFalse((Path(scratch) / "outside").exists())

                        shutil.rmtree(working_repo / "done")
                        one_source = self.client.get(dashboard_url)
                        self.assertEqual(one_source.status_code, 200)
                        one_source_page = one_source.content.decode()
                        self.assertIn(
                            "Probe: freshly designed untracked roadmap area with drag-ordered subgoals.",
                            one_source_page,
                        )
                        one_source_mindmap = _DashboardMindmap()
                        one_source_mindmap.feed(one_source_page)
                        self.assertIn("roadmap/dashboard-usability", one_source_mindmap.nodes)
                        self.assertNotIn(
                            "done/dashboard-usability/agent-session-history",
                            one_source_mindmap.nodes,
                            "A goal loses its completed subgoals when their done counterpart disappears.",
                        )
                        self.assertNotIn(
                            "roadmap/dashboard-usability/unified-project-tree",
                            one_source_mindmap.nodes,
                            "A goal deleted from the roadmap never renders again.",
                        )
                        self.assertEqual(
                            one_source_mindmap.nodes["roadmap/dashboard-usability"]["state"],
                            "planned",
                            "A goal that lost its done counterpart is planned again.",
                        )
                        self.assertEqual(
                            one_source_mindmap.nodes["roadmap/dashboard-usability"]["state"],
                            "planned",
                        )

                        (working_repo / "roadmap" / "dashboard-usability" / "memory-and-candidate-priorities" / "candidates.md").unlink()
                        no_candidates = self.client.get(dashboard_url)
                        self.assertEqual(no_candidates.status_code, 200)
                        no_candidates_page = no_candidates.content.decode()
                        no_candidates_lists = _DashboardCandidateLists()
                        no_candidates_lists.feed(no_candidates_page)
                        self.assertEqual(
                            no_candidates_lists.blocks,
                            {},
                            "A repository whose only remaining candidates.md holds no"
                            " candidates renders no candidate lists.",
                        )
                        no_candidates_overview = _DashboardOverviewModes()
                        no_candidates_overview.feed(no_candidates_page)
                        self.assertEqual(
                            no_candidates_overview.modes[2]["candidates"],
                            [],
                            "No rule candidates exist, so the improving summary shows nothing"
                            " for them — no placeholder text.",
                        )

                        with mock.patch.object(
                            dashboard_data,
                            "opencode_db_path",
                            return_value=Path(scratch) / "absent-opencode.db",
                        ):
                            no_database = self.client.get(dashboard_url)
                            self.assertEqual(no_database.status_code, 200)
                            no_database_page = no_database.content.decode()
                            no_database_view = _DashboardSessions()
                            no_database_view.feed(no_database_page)
                            self.assertEqual(
                                no_database_view.rows,
                                [],
                                "A machine with no OpenCode database lists no sessions.",
                            )
                            self.assertFalse(
                                any(
                                    "older than 24 hours" in label or "last 24 hours" in label
                                    for _, label in no_database_view.links
                                ),
                                "With no session storage there is no control to older sessions.",
                            )
                            no_database_overview = _DashboardOverviewModes()
                            no_database_overview.feed(no_database_page)
                            self.assertEqual(
                                no_database_overview.modes[1]["sessions"],
                                [],
                                "An operational summary without sessions renders nothing,"
                                " no placeholder text.",
                            )
                            self.assertEqual(
                                self.client.get(session_history_url).status_code, 404
                            )

                        with tempfile.TemporaryDirectory() as done_only_scratch:
                            done_only_repo = Path(done_only_scratch) / "done-only-repo"
                            (done_only_repo / "done" / "delivered-goal").mkdir(parents=True)
                            (
                                done_only_repo / "done" / "delivered-goal" / "description.txt"
                            ).write_text("Probe: delivered goal.")
                            with override_settings(WORKING_REPO=done_only_repo):
                                done_only = self.client.get(dashboard_url)
                                self.assertEqual(done_only.status_code, 200)
                                done_only_page = done_only.content.decode()
                                done_only_mindmap = _DashboardMindmap()
                                done_only_mindmap.feed(done_only_page)
                                self.assertEqual(
                                    done_only_mindmap.nodes,
                                    {},
                                    "A repository with no roadmap goals renders none of its delivered work.",
                                )
                                done_only_overview = _DashboardOverviewModes()
                                done_only_overview.feed(done_only_page)
                                self.assertEqual(
                                    [
                                        (mode["title"], mode["opens"])
                                        for mode in done_only_overview.modes
                                    ],
                                    [
                                        ("Planning", "mindmap"),
                                        ("Operational", "sessions"),
                                        ("Improving", "memory"),
                                    ],
                                    "The three mode summaries render even for a repository"
                                    " with no roadmap at all.",
                                )
                                self.assertEqual(
                                    done_only_overview.modes[0]["goals"],
                                    [],
                                    "A planning summary with no goals in progress renders"
                                    " nothing.",
                                )
                                self.assertEqual(
                                    done_only_overview.modes[1]["sessions"],
                                    [],
                                    "An operational summary without sessions renders nothing.",
                                )
                                self.assertEqual(
                                    done_only_overview.modes[1]["quote"],
                                    "",
                                    "No STEERING.md exists, so the operational summary"
                                    " renders no steering line at all.",
                                )
                                self.assertEqual(
                                    done_only_overview.modes[2]["candidates"],
                                    [],
                                    "An improving summary without rule candidates renders"
                                    " nothing for them.",
                                )
                                self.assertEqual(
                                    done_only_overview.modes[2]["memoryEntries"],
                                    [],
                                    "An improving summary with no memory ladder files"
                                    " renders nothing.",
                                )
                                done_only_parked = _DashboardParkedQuestions()
                                done_only_parked.feed(done_only_page)
                                self.assertEqual(
                                    done_only_parked.rows,
                                    [],
                                    "A repository with no roadmap scratchpads parks no question.",
                                )
                                self.assertEqual(
                                    done_only_parked.note,
                                    "No questions are parked right now.",
                                    "The parked-questions queue says it holds nothing while no"
                                    " scratchpad parks a question.",
                                )
                                done_only_items = _DashboardDoneItems()
                                done_only_items.feed(done_only_page)
                                self.assertEqual(
                                    [
                                        (item["summary"], item["sessions"], item["hasForm"])
                                        for item in done_only_items.items
                                    ],
                                    [("delivered-goal", [], True)],
                                    "A done root goal renders in the memory view even when no"
                                    " recorded session of its repository exists, its description"
                                    " editable and no session linked.",
                                )

                        shutil.rmtree(working_repo / "roadmap")
                        empty_sources = self.client.get(dashboard_url)
                        self.assertEqual(empty_sources.status_code, 200)
                        empty_sources_page = empty_sources.content.decode()
                        empty_sources_mindmap = _DashboardMindmap()
                        empty_sources_mindmap.feed(empty_sources_page)
                        self.assertEqual(
                            empty_sources_mindmap.nodes,
                            {},
                            "A repository with no goal descriptions renders an empty mindmap, not an error.",
                        )
                        empty_sources_overview = _DashboardOverviewModes()
                        empty_sources_overview.feed(empty_sources_page)
                        self.assertEqual(
                            empty_sources_overview.modes[0]["goals"],
                            [],
                            "A planning summary with no goals in progress renders nothing,"
                            " no placeholder text.",
                        )
                        self.assertEqual(
                            empty_sources_overview.modes[2]["memoryEntries"],
                            [],
                            "An improving summary with no memory ladder files renders"
                            " nothing, no placeholder text.",
                        )
                        self.assertNotIn(
                            "Done work",
                            empty_sources_page,
                            "A repository without done root goals renders the memory view's"
                            " done work nowhere, no placeholder text.",
                        )

                server.close()

    def test_the_mindmap_slices_levels_drills_and_saves_through_a_browser_dom(self):
        """The dashboard's mindmap works in a real browser's document, not
        only in Python's lenient parser: the served markup builds one
        labeled, correctly nested node per goal — an attribute value that
        never closes would swallow the labels and splice the browser's
        tree, so the browser-built tree is compared with the tree the
        server intends. The map opens on one level at a time, so it fits
        the screen: a page loaded from a description save — the redirect
        every save lands on — opens the saved goal in the sidebar and
        shows only the sibling goals of the level it lives in, each
        without its children, the traversed path leading back as a
        breadcrumb; the deeper button beside a node shows only that
        node's subgoals, a node without subgoals carries none, and the
        breadcrumb's segments and leading level control lead back up the
        traversed path; the depth-level selector shows every goal of one
        depth across the areas. Selecting the completed subgoal of a
        work-in-progress goal shows its delivered description marked
        completed, its breadcrumbs naming its repository-relative path,
        and exactly the open node is marked. The sidebar's breadcrumbs
        navigate the map's traversal, the selected goal staying open in
        the sidebar throughout: the root-level goal segment filters the
        view to that goal's children, an earlier segment navigates back
        to the view where that goal was the current node with its
        children shown, the selected goal's own segment drills the map
        into that goal as well, and a goal without subgoals is visibly
        blocked with its reason and navigates nowhere — while the map's
        own breadcrumb jumps keep reopening the traversed ancestors'
        children. The root areas themselves drag
        into a new saved order — posting the roadmap's own area listing
        — and a listed goal at a deeper level posts its area's own
        description; each save carries the level it happened at, and the
        posted orders round-trip: each file keeps every line but names
        its goals in the dragged order, STEERING.md stays untouched, and
        the reloaded mindmap paints the dragged goal or area with the
        first priority color. Touch input orders the same goals: a drag
        lifts once the finger moves past a small slop — blocking the
        page's scrolling from then on — and posts the order where the
        finger releases; a tap without movement keeps the native click
        path that selects the goal; a cancelled or scroll-losing gesture
        posts nothing and the page's scrolling returns, and the
        improving page's candidate list shares the same touch
        reordering, its save posting the finger's order. While the
        planning view is the shown mode its body carries the
        touch-scroll lock: the page itself cannot scroll under a
        finger — the board area and the description sidebar scroll
        inside the pinned page — and every other mode frees the
        page's scrolling again. The new-goal
        form posts the drilled goal as its parent at one click, blocked
        with an explanation on a level deeper than the top one. Marking
        a roadmap goal's checkbox visibly selects it, unmarking clears
        the mark, the delete control stays blocked with an explanation
        until a goal is marked — a delivered subgoal carries no
        checkbox at all — and the delete control posts the marked
        selection at one click: the marked goals' directories and
        their subgoals vanish from the roadmap, the area's plan text
        loses their entries, and the reloaded mindmap renders the
        plan without them while a deleted work-in-progress goal's
        delivered record surfaces as a
        completed subgoal. The overview's mode summaries work in the
        same document: a click on a summary opens its mode, a goal in
        progress opens the mindmap with its own description in the
        sidebar and shows the level it lives in, and the pages' links
        open the overview, the sub pages, and back — the planning page
        linking the top priorities, the improving page the rules, each
        page's back link returning to the page that leads it."""
        dashboard_url = reverse("MMM:dashboard")
        goal_order_url = reverse("MMM:saveGoalOrder")
        delete_goals_url = reverse("MMM:deleteGoals")
        create_goal_url = reverse("MMM:createGoal")
        session_history_url = reverse("MMM:sessionHistory", args=["ses_goalprobe"])
        saved_description_path = (
            "roadmap/dashboard-usability/roadmap-done-mindmap/description.txt"
        )
        admin = _verified_account("paintedpillars", ADMIN_ACCOUNT_EMAIL)
        self.client.force_login(admin)
        with tempfile.TemporaryDirectory() as scratch:
            working_repo = self._scratch_working_repo(Path(scratch) / "working-repo")
            db_path = Path(scratch) / "opencode.db"
            self._fake_opencode_db(db_path, working_repo)
            with override_settings(DASHBOARD_ENABLED=True, WORKING_REPO=working_repo):
                with mock.patch.object(
                    dashboard_data,
                    "opencode_db_path",
                    return_value=db_path,
                ), mock.patch.object(
                    opencode_server,
                    "opencode_service_path",
                    return_value=Path(scratch) / "no-such-service.json",
                ):
                    page = self.client.get(dashboard_url).content.decode()

                    browser = _BrowserDom(page).parse()
                    container = browser.element_by_id("dashboardMindmap")
                    self.assertIsNotNone(container)
                    dom_nodes = browser.mindmap_nodes(container)
                    intended = _DashboardMindmap()
                    intended.feed(page)
                    self.assertEqual(
                        set(dom_nodes),
                        set(intended.nodes),
                        "The browser builds a node for every goal the server intends, and only those.",
                    )
                    for node_path, node in dom_nodes.items():
                        self.assertEqual(
                            node["label"],
                            node_path.split("/")[-1],
                            f"Every node shows its goal's name in the browser: {node_path}",
                        )
                        self.assertEqual(
                            node["parent"],
                            intended.nodes[node_path]["parent"],
                            f"Every node nests beneath the goal the server intends: {node_path}",
                        )
                        self.assertEqual(node["draggable"], intended.nodes[node_path]["draggable"])
                        self.assertEqual(node["orderPath"], intended.nodes[node_path]["orderPath"])
                        intended_children = sorted(
                            (
                                path
                                for path, other in intended.nodes.items()
                                if other["parent"] == node_path
                            ),
                            key=lambda path: intended.nodes[path]["index"],
                        )
                        self.assertEqual(
                            node["children"],
                            intended_children,
                            f"A node's browser children render in the priority order: {node_path}",
                        )
                    self.assertEqual(
                        browser.first_element("dashboardMindmapForm")["attributes"].get("action"),
                        goal_order_url,
                    )
                    self.assertIsNotNone(
                        browser.element_by_id("dashboardGoalDetail"),
                        "The mindmap section ships the goal detail sidebar.",
                    )
                    self.assertIsNotNone(
                        browser.element_by_id("dashboardMindmapDetails"),
                        "The mindmap section ships the goal details the sidebar fills from.",
                    )

                    harness = (
                        _MINDMAP_DOM_STUB_JS
                        .replace("__GOAL_ORDER_URL__", goal_order_url)
                        .replace("__DELETE_GOALS_URL__", delete_goals_url)
                        .replace("__CREATE_GOAL_URL__", create_goal_url)
                        .replace("__SESSION_HISTORY_URL__", session_history_url)
                        .replace("__SAVED_DESCRIPTION_PATH__", saved_description_path)
                        .replace("__DOM_JSON__", json.dumps(browser.as_json()))
                        + "\n"
                        + _read_static_asset("dashboard.js")
                        + "\n"
                        + _MINDMAP_DOM_DRIVER_JS
                    )
                    output = _run_node_harness(
                        harness, "dashboard mindmap level slice drill sidebar and drag DOM test"
                    )
                    captured = json.loads(output.strip().splitlines()[-1])

                    area_file = working_repo.joinpath(*captured["childPath"].split("/"))
                    original_lines = area_file.read_text().splitlines()
                    self.client.post(
                        goal_order_url, {"path": captured["childPath"], "order": captured["childOrder"]}
                    )
                    self.assertEqual(
                        sorted(area_file.read_text().splitlines()),
                        sorted(original_lines),
                        "The drag's save keeps every line of the area description, only reordered.",
                    )
                    saved_line_names = []
                    for line in area_file.read_text().splitlines():
                        entry_match = re.match(r"^- \[([ xX~])\]\s*(.+)$", line.strip())
                        if entry_match is not None:
                            saved_line_names.append(entry_match.group(2).split(" —", 1)[0].strip())
                    self.assertEqual(
                        saved_line_names,
                        captured["childOrder"].split(","),
                        "The area description names its subgoals in the dragged order.",
                    )
                    reloaded = _DashboardMindmap()
                    reloaded.feed(self.client.get(dashboard_url).content.decode())
                    area_children = sorted(
                        (
                            path
                            for path in reloaded.nodes
                            if reloaded.nodes[path]["parent"] == "roadmap/dashboard-usability"
                        ),
                        key=lambda path: reloaded.nodes[path]["index"],
                    )
                    self.assertEqual(
                        area_children[0],
                        "roadmap/dashboard-usability/roadmap-done-mindmap",
                        "The dragged goal renders first among its siblings after the save.",
                    )
                    self.assertEqual(
                        reloaded.nodes["roadmap/dashboard-usability/roadmap-done-mindmap"]["color"],
                        intended.nodes["roadmap/dashboard-usability/unified-project-tree"]["color"],
                        "The dragged goal takes the first priority color after the save.",
                    )
                    self.assertEqual(
                        reloaded.nodes["roadmap/dashboard-usability/unified-project-tree"]["color"],
                        intended.nodes["roadmap/dashboard-usability/roadmap-done-mindmap"]["color"],
                        "The goal the drag passed takes the next priority color after the save.",
                    )

                    self.client.post(
                        goal_order_url,
                        {"path": captured["rootPath"], "order": captured["rootOrder"]},
                    )
                    self.assertEqual(
                        (working_repo / "roadmap" / "description.txt").read_text(),
                        "Probe: the roadmap's own area listing, drag-ordered from the top level.\n\n"
                        "- [ ] second-area\n"
                        "- [ ] dashboard-usability\n",
                        "The root drag's save rewrites only the area-listing lines of the"
                        " roadmap's own description, each moved whole.",
                    )
                    self.assertEqual(
                        (working_repo / "STEERING.md").read_text(),
                        "Probe: steering note from before.",
                        "A mindmap drag never writes shared STEERING guidance.",
                    )
                    reloaded_roots = _DashboardMindmap()
                    reloaded_roots.feed(self.client.get(dashboard_url).content.decode())
                    self.assertLess(
                        reloaded_roots.nodes["roadmap/second-area"]["index"],
                        reloaded_roots.nodes["roadmap/dashboard-usability"]["index"],
                        "The dragged area renders first among the roots after the save.",
                    )
                    self.assertEqual(
                        reloaded_roots.nodes["roadmap/second-area"]["color"],
                        intended.nodes["roadmap/dashboard-usability"]["color"],
                        "The dragged area takes the first priority color after the save.",
                    )
                    self.assertEqual(
                        reloaded_roots.nodes["roadmap/dashboard-usability"]["color"],
                        intended.nodes["roadmap/second-area"]["color"],
                        "The area the drag passed takes the next priority color after the save.",
                    )

                    self.client.post(
                        goal_order_url,
                        {"path": captured["touchPath"], "order": captured["touchOrder"]},
                    )
                    self.assertEqual(
                        (working_repo / "roadmap" / "second-area" / "description.txt").read_text(),
                        "Probe: second roadmap area.\n\nSubgoals:\n- [ ] another-leaf\n- [ ] second-leaf\n",
                        "The touch drag's save reorders the second area's plan lines into"
                        " the order the finger left, every other line kept.",
                    )

                    created = self.client.post(
                        create_goal_url,
                        {"parent": captured["createParent"], "name": captured["createName"]},
                    )
                    self.assertEqual(created.status_code, 302)
                    self.assertEqual(
                        created["Location"],
                        dashboard_url
                        + "?saved=roadmap/second-area/driver-created-goal/description.txt#mindmap",
                        "A created goal's save lands back on the mindmap with the new goal's"
                        " description as the saved one.",
                    )
                    self.assertEqual(
                        (
                            working_repo
                            / "roadmap"
                            / "second-area"
                            / "driver-created-goal"
                            / "description.txt"
                        ).read_text(),
                        "",
                        "The created goal carries its own empty description.",
                    )
                    self.assertEqual(
                        (working_repo / "roadmap" / "second-area" / "description.txt").read_text(),
                        "Probe: second roadmap area.\n\nSubgoals:\n- [ ] another-leaf\n- [ ] second-leaf\n"
                        "- [ ] driver-created-goal\n",
                        "The created goal joins the plan listing after the touch-dragged order.",
                    )

                    self.client.post(delete_goals_url, {"paths": captured["deletePaths"]})
                    for deleted_goal in captured["deletePaths"].split(","):
                        self.assertFalse(
                            working_repo.joinpath(*deleted_goal.split("/")).exists(),
                            "The one-click deletion removes each selected goal's directory.",
                        )
                    self.assertFalse(
                        (
                            working_repo
                            / "roadmap"
                            / "dashboard-usability"
                            / "unified-project-tree"
                            / "description-paths"
                        ).exists(),
                        "A deleted goal's subgoals go with it.",
                    )
                    self.assertEqual(
                        (
                            working_repo
                            / "done"
                            / "dashboard-usability"
                            / "unified-project-tree"
                            / "description.txt"
                        ).read_text(),
                        "Probe: delivered unified tree.",
                        "The roadmap copy's deletion keeps the goal's delivered record.",
                    )
                    self.assertEqual(
                        (
                            working_repo / "roadmap" / "dashboard-usability" / "description.txt"
                        ).read_text(),
                        "Probe: freshly designed untracked roadmap area with drag-ordered subgoals.\n\n"
                        "Subgoals:\n"
                        "\n"
                        "size: 9\n",
                        "The deleted goals leave the area's plan text; every other line stays.",
                    )
                    deleted_view = _DashboardMindmap()
                    deleted_view.feed(self.client.get(dashboard_url).content.decode())
                    self.assertEqual(
                        set(deleted_view.nodes),
                        {
                            "roadmap/dashboard-usability",
                            "roadmap/dashboard-usability/memory-and-candidate-priorities/candidate-evidence",
                            "done/dashboard-usability/agent-session-history",
                            "done/dashboard-usability/unified-project-tree",
                            "roadmap/second-area",
                            "roadmap/second-area/second-leaf",
                            "roadmap/second-area/another-leaf",
                            "roadmap/second-area/driver-created-goal",
                        },
                        "The one-click deletion leaves the plan without the marked goals and"
                        " their subgoals, the delivered record of a deleted work-in-progress"
                        " goal surfacing as a completed subgoal of its area, and the created"
                        " goal staying where it was created.",
                    )
                    self.assertEqual(
                        deleted_view.nodes["done/dashboard-usability/unified-project-tree"][
                            "state"
                        ],
                        "done",
                        "The surfaced record renders completed, not planned.",
                    )
