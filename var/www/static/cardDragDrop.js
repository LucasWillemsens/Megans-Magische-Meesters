const DRAW_FOCUS_RETURN_KEY = 'mmmDrawFocusReturn';

const TOUCH_DRAG_SLOP_PX = 8;

const REGION_ARROW_KEYS = new Set(['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight']);

const LANE_STEP_BY_KEY = {
    ArrowLeft: -1,
    ArrowUp: -1,
    ArrowRight: 1,
    ArrowDown: 1,
};

const DIGIT_KEY_PATTERN = /^[1-9]$/;

const touchWithIdentifier = (touchList, identifier) =>
    Array.from(touchList ?? []).find(touch => touch.identifier === identifier) ?? null;

class CardDragDropSystem {
    constructor() {
        this.draggedCard = null;
        this.dropZones = new Map();
        this.handZone = null;
        this.playerBoard = null;
        this.createdDropZones = [];
        this.turnCarrier = null;
        this.turnLimits = { drawsLeft: 1, playsLeft: 2, flipsLeft: 1, drawHeadroom: 1, flipHeadroom: 1, drawn: 0, played: 0, flipped: 0 };
        this.staged = { plays: 0, flips: 0 };
        this.tooltips = { draw: "", play: "", flip: "" };
        this.keyboardListenersBound = false;
        this.keyboardObserver = null;
        this.lastDragEndedAt = 0;
        this.touchDrag = null;
        const shortcutHoldMs = this._shortcutHoldDuration();
        this.endTurnHold = new window.ShortcutHoldAction({duration: shortcutHoldMs});
        this.drawHold = new window.ShortcutHoldAction({duration: shortcutHoldMs});
        this.init();
    }

    init() {
        const playerBoard = document.querySelector('.playerBoard');
        if (!playerBoard) {
            this.playerBoard = null;
            return;
        }
        this.playerBoard = playerBoard;

        const carrierEl = document.getElementById('turnLimits');
        if (carrierEl) {
            const d = carrierEl.dataset;
            this.turnCarrier = carrierEl;
            this.turnLimits = {
                drawsLeft: this._parseAllowance(d.drawsLeft),
                playsLeft: this._parseAllowance(d.playsLeft),
                flipsLeft: this._parseAllowance(d.flipsLeft),
                drawHeadroom: this._parseAllowance(d.drawHeadroom),
                flipHeadroom: this._parseAllowance(d.flipHeadroom),
                drawn: this._parseAllowance(d.drawn),
                played: this._parseAllowance(d.played),
                flipped: this._parseAllowance(d.flipped),
            };
            this.tooltips = {
                draw: d.drawBlockedTitle,
                play: d.playBlockedTitle,
                flip: d.flipBlockedTitle,
            };
        }
        this.setupEndTurnFocusSubmit();
        this.createDropZones();
        this.setupCardDragListeners();
        this.setupDropZoneListeners();
        this.setupFaceDownCardClickListeners();
        this.setupKeyboardSelection();

        this._keyboardSelectionControl = new window.KeyboardSelectionControl(this);
        this.keyRoutes = this._buildKeyRoutes();
        this.applyTurnAffordances();
    }

    _parseAllowance(value) {
        const parsed = Number.parseInt(value, 10);
        return Number.isFinite(parsed) ? parsed : 0;
    }

    _shortcutHoldDuration() {
        const rawMs = document.querySelector('.playerScreen')?.dataset?.shortcutHoldMs;
        const parsedMs = Number.parseInt(rawMs, 10);
        return Number.isFinite(parsedMs) && parsedMs >= 0
            ? parsedMs
            : window.ShortcutHoldAction.DEFAULT_DURATION_MS;
    }

    setupEndTurnFocusSubmit() {
        const input = this.playerBoard?.closest?.('.playerScreen')
            ?.querySelector('form.cardActionForm input[name="focused_hand_card"]');
        const form = input?.closest?.('form');
        if (!input || !form || typeof form.addEventListener !== 'function') return;
        form.addEventListener('submit', () => {
            input.value = this.turnCarrier?.dataset?.focusedHandCard ?? '';
        });
    }

    _persistHandSlot(digitBuffer) {
        const parsed = Number.parseInt(digitBuffer, 10);
        if (!Number.isInteger(parsed) || parsed < 1) return;
        this._keyboardSelectionControl.persistedHandSlot = parsed;
        if (this.turnCarrier) this.turnCarrier.dataset.focusedHandCard = digitBuffer;
    }

    _recordStagedTurnAction(counter) {
        this.staged[counter]++;
        this.updateTurnCounters();
        this.applyTurnAffordances();
    }

    updateTurnCounters() {
        const counterSpan = document.getElementById('turnCounters');
        if (!counterSpan) return;
        const { drawn, played, flipped } = this.turnLimits;
        const { plays: stagedPlays, flips: stagedFlips } = this.staged;
        counterSpan.textContent = `( ${drawn}d ${played + stagedPlays}p ${flipped + stagedFlips}f this turn )`;
    }

    remainingAllowances() {
        const { drawsLeft, playsLeft, flipsLeft, drawHeadroom, flipHeadroom } = this.turnLimits;
        const { plays: stagedPlays, flips: stagedFlips } = this.staged;
        return {
            draws: Math.max(0, drawsLeft - Math.max(0, stagedPlays + stagedFlips - drawHeadroom)),
            flips: Math.max(0, flipsLeft - stagedFlips - Math.max(0, stagedPlays - flipHeadroom)),
            plays: Math.max(0, playsLeft - stagedPlays - stagedFlips),
        };
    }

    get keyboardSelection() {
        return this._keyboardSelectionControl?.state ?? null;
    }

    get control() {
        return this._keyboardSelectionControl;
    }

    playerHandCards() {
        const fanCards = Array.from(document.querySelectorAll(
            '.playerScreen .deckHand .hand-scroll ul.hand li.cardContainer'
        )).filter(card => card.closest('.enemyBoard, .enemyDeckHand, .enemyHand') == null);
        if (fanCards.length > 0) return fanCards;

        return Array.from(document.querySelectorAll(
            '.playerScreen .deckHand ul.hand li.cardContainer'
        )).filter(card => card.closest('.enemyBoard, .enemyDeckHand, .enemyHand') == null);
    }

    applyTurnAffordances() {
        const remaining = this.remainingAllowances();

        if (remaining.plays <= 0) {
            this.clearKeyboardSelection();
            this.playerHandCards().filter(card =>
                !card.classList.contains('blocked') && !card.classList.contains('ghost')
            ).forEach(card => {
                card.classList.add('blocked');
                card.setAttribute('aria-disabled', 'true');
                card.setAttribute('draggable', 'false');
                card.title = this.tooltips.play;
                card.removeAttribute('tabindex');
            });
        } else {
            this.playerHandCards().forEach(card => {
                if (!card.hasAttribute('tabindex') && this.control.isOrderableKeyboardCard(card)) {
                    card.setAttribute('tabindex', '0');
                }
            });
        }

        if (remaining.flips <= 0) {
            document.querySelectorAll(
                '.playerBoard .cardContainer.faceDown:not(.blocked), ' +
                '.hologram .cardContainer.faceDown:not(.blocked)'
            ).forEach(card => {
                card.classList.add('blocked');
                card.title = this.tooltips.flip;
            });
        }

        if (remaining.draws <= 0) {
            const deck = document.querySelector('.playerBoard .deck-stack .active-deck');
            if (deck) {
                deck.classList.add('blocked');
            }
            const drawBtn = deck?.querySelector('button.draw');
            if (drawBtn) {
                drawBtn.disabled = true;
                drawBtn.title = this.tooltips.draw;
                drawBtn.setAttribute('tabindex', '-1');
            }
        }
    }

    createDropZones() {
        const handZone = document.querySelector('.basic-mat.table > .deckHand.handContainer .hand-scroll');
        this.createdDropZones.push(handZone);
        this.handZone = handZone;

        const allLanes = this.playerBoard?.querySelectorAll(':scope > ul.lanes > li.lane') || [];
        allLanes.forEach((lane, index) => {
            const dropZone = document.createElement('div');
            dropZone.className = 'drop-zone';
            dropZone.id = `drop-zone-${index+1}`;
            lane.appendChild(dropZone);
            this.createdDropZones.push(dropZone);
            this.dropZones.set(index+1, {
                element: dropZone
            });
        });
    }

    setupCardDragListeners() {
        const draggableCards = this.playerHandCards().filter(
            (card) => card.getAttribute('draggable') === 'true'
        );
        draggableCards.forEach((card, index) => {
            card.addEventListener('dragstart', this.onCardDragStart.bind(this));
            card.addEventListener('dragend', this.onCardDragEnd.bind(this));
            card.addEventListener('touchstart', this.onCardTouchStart.bind(this), { passive: true });
        });
    }

    setupFaceDownCardClickListeners() {
        if (!this.playerBoard) return;
        const faceDownCards = Array.from(
            this.playerBoard
            .querySelectorAll(':not(.hologram) .cardContainer.faceDown:not(.blocked)')
        ).filter((card) => card.closest('.enemyDeckHand') == null);

        faceDownCards.forEach((card) => {
            const laneValue = this._laneValueForCard(card);
            card.addEventListener('click', (e) => this.onFaceDownCardClick(e, laneValue), {once : true});
        });
    }

    _laneValueForCard(card) {
        const laneElementClass = card.closest('li.lane').classList[1];
        if (laneElementClass === 'Intelligence') return 1;
        if (laneElementClass === 'Speed') return 2;
        if (laneElementClass === 'Visciousness') return 3;
        if (laneElementClass === 'Resolve') return 4;
        console.warn('Unknown lane type for face-down card:', laneElementClass);
        return null;
    }

    setupDropZoneListeners() {
        this.handZone.addEventListener('dragover', this.onDropZoneDragOver.bind(this));
        this.handZone.addEventListener('dragleave', this.onDropZoneDragLeave.bind(this));
        this.handZone.addEventListener('drop', this.onHandZoneDrop.bind(this));
        this.dropZones.forEach((zoneData, index) => {
            const zone = zoneData.element;
            zone.addEventListener('dragover', this.onDropZoneDragOver.bind(this));
            zone.addEventListener('dragleave', this.onDropZoneDragLeave.bind(this));
            zone.addEventListener('drop', this.onDropZoneDrop.bind(this));
            zone.addEventListener('click', this.onDropZoneClick.bind(this));
            zone.addEventListener('mouseenter', (event) => this.onDropZoneMouseEnter(event, index + 1));
            zone.addEventListener('mouseleave', (event) => this.onDropZoneMouseLeave(event, index + 1));
        });
    }

    onDropZoneMouseEnter(event, laneValue) {
        const state = this.control?.state;
        if (!state?.mouseSelecting) return;
        if (!this.control.isPlayableKeyboardCard(state.selectedCard)) return;
        if (this.remainingAllowances().plays <= 0) return;
        state.hoveredLaneValue = laneValue;
        if (state.hologram?.parentNode) state.hologram.remove();
        const dropZone = this.dropZones.get(laneValue-1)?.element;
        const holoRow = dropZone?.closest('li.lane')?.querySelector('.hologramRow');
        if (!holoRow) return;
        const hologram = this._buildPlayHologram(state.selectedCard, laneValue, true, state.rotation);
        if (!hologram) return;
        holoRow.appendChild(hologram);
        state.hologram = hologram;
        state.laneValue = laneValue;
        state.currentLane = laneValue;
        state.lanePreviewActive = true;
        this._refreshFocusArrowFromMouse();
    }

    onDropZoneMouseLeave(event, laneValue) {
        const state = this.control?.state;
        if (!state?.mouseSelecting) return;
        if (state.hoveredLaneValue !== laneValue) return;
        state.hoveredLaneValue = null;
        if (state.hologram?.parentNode) state.hologram.remove();
        state.hologram = null;
        state.laneValue = null;
        state.currentLane = null;
        state.lanePreviewActive = false;
        this._refreshFocusArrowFromMouse();
    }

    setupKeyboardSelection() {
        if (this.keyboardListenersBound || !this._hasPlayerBoard()) return;

        this.keyboardKeydownHandler = (event) => this.onKeyboardKeyDown(event);
        this.keyboardKeyupHandler = (event) => this.onKeyboardKeyUp(event);
        this.keyboardClickHandler = (event) => this.onHandCardClick(event);
        this.keyboardVisibilityHandler = () => {
            if (document.hidden || document.visibilityState === 'hidden') {
                this.clearKeyboardSelection();
                this.cancelCardTouchDrag();
                this.cancelShortcutHolds();
            }
        };
        this.keyboardBlurHandler = () => this.cancelShortcutHolds();
        this.keyboardPageHideHandler = () => {
            this.clearKeyboardSelection();
            this.cancelCardTouchDrag();
            this.cancelShortcutHolds();
        };
        this.keyboardMutationHandler = () => {
            if (!this._hasPlayerBoard()) {
                this.destroy();
                return;
            }
            if (this.endTurnHold.isActive() && !this._endTurnActionAllowed()) {
                this.endTurnHold.cancel();
            }
            if (this.drawHold.isActive() && !this._drawActionAllowed()) {
                this.drawHold.cancel();
            }
            if (this.touchDrag?.lifted && this._keyboardTransitionActive()) {
                this.cancelCardTouchDrag();
            }
            const selection = this.keyboardSelection;
            if (
                (selection.selectedCard || selection.digitBuffer) &&
                (
                    this._keyboardTransitionActive() ||
                    (
                        selection.selectedCard &&
                        !this.control.isPlayableKeyboardCard(selection.selectedCard) &&
                        !this.control.isGhostFlipCandidate(selection.selectedCard)
                    )
                )
            ) {
                this.clearKeyboardSelection();
            }
        };

        document.addEventListener('keydown', this.keyboardKeydownHandler, true);
        document.addEventListener('keyup', this.keyboardKeyupHandler, true);
        document.addEventListener('click', this.keyboardClickHandler);
        document.addEventListener('visibilitychange', this.keyboardVisibilityHandler);
        window.addEventListener('blur', this.keyboardBlurHandler);
        window.addEventListener('pagehide', this.keyboardPageHideHandler);
        if (typeof MutationObserver !== 'undefined' && document.body) {
            this.keyboardObserver = new MutationObserver(this.keyboardMutationHandler);
            this.keyboardObserver.observe(document.body, {
                attributes: true,
                attributeFilter: [
                    'class',
                    'data-phase',
                    'data-loading',
                    'data-timeline-active',
                    'disabled',
                    'aria-disabled',
                ],
                childList: true,
                subtree: true,
            });
        }
        const playerScreen = document.querySelector('.playerScreen');
        if (playerScreen) {
            this.focusDelegateHandler = (event) => {
                const card = event.target.closest('.cardContainer');
                if (!card || !playerScreen.contains(card)) return;
                if (card.closest('.playerScreen ul.cardRow[title="trustedCards"]')) return;
                if (event.type === 'focusin') {
                    this.control.onFocusIn(card);
                } else {
                    this.control.onFocusOut(card, event.relatedTarget);
                }
            };
            playerScreen.addEventListener('focusin', this.focusDelegateHandler, true);
            playerScreen.addEventListener('focusout', this.focusDelegateHandler, true);
        }
        this.keyboardListenersBound = true;
    }

    _hasPlayerBoard() {
        return Boolean(
            this.playerBoard &&
            document.documentElement &&
            document.documentElement.contains(this.playerBoard)
        );
    }

    cancelShortcutHolds() {
        this.endTurnHold.cancel();
        this.drawHold.cancel();
    }

    _isTextControlTarget(target) {
        if (!target || typeof target.closest !== 'function') return false;
        const control = target.closest('input, textarea, select, [contenteditable]');
        if (!control) return false;
        if (control.matches('input, textarea, select')) return true;
        return control.getAttribute('contenteditable') !== 'false';
    }

    _keyboardTransitionActive() {
        const phase = document.getElementById('turnPhase')?.dataset.phase || '';
        if (document.querySelector('#turnPhase[data-phase="enemy"]')) return true;
        if (phase === 'enemy' || phase === 'playerMoves' || phase === 'loading' || phase === 'timeline') {
            return true;
        }
        if (document.getElementById('timelineSteps')) return true;
        if (document.querySelector('.loading, [data-loading="true"]')) {
            return true;
        }
        if (document.querySelector('.timeline-banner, .enemyTurnMarker, .timeline-active, [data-timeline-active="true"]')) {
            return true;
        }
        return false;
    }

    _keyboardInteractionAllowed(event = null) {
        if (!this._hasPlayerBoard()) return false;
        const activeElement = document.activeElement;
        if (
            this._isTextControlTarget(event?.target) ||
            this._isTextControlTarget(activeElement)
        ) return false;
        if (
            this._isDisabledControlTarget(event?.target) ||
            this._isDisabledControlTarget(activeElement)
        ) return false;
        if (event && (event.ctrlKey || event.altKey || event.metaKey || event.shiftKey)) return false;
        if (this._keyboardTransitionActive()) {
            this.clearKeyboardSelection();
            return false;
        }
        return true;
    }

    _keyboardActionAllowed(event) {
        if (!this._keyboardInteractionAllowed(event)) return false;
        if (this.remainingAllowances().plays <= 0) {
            this.clearKeyboardSelection();
            return false;
        }
        return true;
    }

    _ghostFlipInteractionAllowed(event = null) {
        if (!this._keyboardInteractionAllowed(event)) return false;
        if (this.remainingAllowances().flips <= 0) {
            this.clearKeyboardSelection();
            return false;
        }
        return true;
    }

    _ghostFlipSelectionActive() {
        return Boolean(
            this.keyboardSelection.selectedCard && this.keyboardSelection.ghostFlip
        );
    }

    _keyboardCancellationAllowed(event) {
        if (!this._keyboardInteractionAllowed(event)) return false;
        if (this.remainingAllowances().plays <= 0 && !this._ghostFlipSelectionActive()) {
            this.clearKeyboardSelection();
            return false;
        }
        return true;
    }

    _cancelKeyboardSelectionFromEvent(event) {
        if (!this._keyboardCancellationAllowed(event)) return false;
        event.preventDefault();
        this.cancelKeyboardSelection();
        return true;
    }

    _keyboardSelectableHandCard(event) {
        const orderableCards = this.control.orderableKeyboardCards();
        if (orderableCards.length === 0) return null;
        for (const candidate of [event.target, document.activeElement]) {
            if (!candidate || typeof candidate.closest !== 'function') continue;
            const card = this.playerHandCards().find(
                (item) => item === candidate || item.contains(candidate)
            );
            if (card && orderableCards.includes(card)) return card;
        }
        return null;
    }

    _isDisabledControlTarget(target) {
        if (!target || typeof target.closest !== 'function') return false;
        const control = target.closest(
            'button, input, textarea, select, [aria-disabled="true"], .blocked'
        );
        if (!control) return false;
        return Boolean(
            control.disabled ||
            control.matches(':disabled, [aria-disabled="true"], .blocked')
        );
    }

    _cardIdInput(card) {
        return Array.from(card.querySelectorAll('input[name="card_id"]'))
            .find(input => input.type === 'hidden' || input.hidden) || null;
    }

    _cardLaneValue(card) {
        const laneInput = card.querySelector('input[name="lane"]');
        const hiddenLane = Number.parseInt(laneInput?.value, 10);
        if (hiddenLane >= 1 && hiddenLane <= 4) return hiddenLane;

        const dataLane = Number.parseInt(card.dataset.cardLane || card.dataset.lane, 10);
        if (dataLane >= 1 && dataLane <= 4) return dataLane;

        const cardType = card.querySelector('.cardType')?.textContent.trim().toLowerCase();
        const numericType = Number.parseInt(cardType, 10);
        if (numericType >= 0 && numericType <= 3) return numericType + 1;
        const laneNames = {
            intelligence: 1,
            speed: 2,
            viciousness: 3,
            visciousness: 3,
            resolve: 4,
        };
        return laneNames[cardType] || null;
    }

    _isEndTurnKey(event) {
        return typeof event.key === 'string' && event.key.toLowerCase() === 'e';
    }

    _isDrawKey(event) {
        return typeof event.key === 'string' && event.key.toLowerCase() === 'd';
    }

    _findEndTurnControl() {
        const markedControl = document.querySelector('.playerScreen .end-turn');
        if (!markedControl) return null;

        const button = markedControl.matches('button')
            ? markedControl
            : markedControl.querySelector('button[type="submit"], button');
        const form = markedControl.matches('form')
            ? markedControl
            : button?.form || markedControl.closest('form');
        if (!form || (!button && typeof form.requestSubmit !== 'function')) return null;

        return {
            target: markedControl,
            button,
            form,
        };
    }

    _isKeyboardEndTurnTarget(event) {
        const navigator = this.control?.navigator;
        if (!navigator) return false;
        return [event.target, document.activeElement].some(
            (candidate) => navigator.regionFor(candidate) === 'end-turn'
        );
    }

    _isEndTurnActivationKey(event) {
        return (
            event.key === 'Enter' ||
            event.key === ' ' ||
            event.key === 'Space' ||
            event.key === 'Spacebar'
        );
    }

    _isEndTurnReleaseKey(event) {
        return this._isEndTurnKey(event) || this._isEndTurnActivationKey(event);
    }

    _isKeyboardDrawTarget(event) {
        const navigator = this.control?.navigator;
        if (!navigator) return false;
        return [event.target, document.activeElement].some(
            (candidate) => navigator.regionFor(candidate) === 'draw'
        );
    }

    _isPlayerActionPhase() {
        const phase = document.getElementById('turnPhase')?.dataset.phase || '';
        return phase === '' || phase === 'player';
    }

    _isBlockedOrDisabled(control) {
        if (!control) return false;
        return Boolean(
            control.disabled ||
            control.matches?.(':disabled, [aria-disabled="true"], .blocked') ||
            control.closest?.('.blocked')
        );
    }

    _shortcutActionAllowed(event = null) {
        if (!this._hasPlayerBoard()) return false;
        if (document.hidden || document.visibilityState === 'hidden') return false;
        if (!this._isPlayerActionPhase() || this._keyboardTransitionActive()) return false;

        const activeElement = document.activeElement;
        if (
            this._isTextControlTarget(event?.target) ||
            this._isTextControlTarget(activeElement) ||
            this._isDisabledControlTarget(event?.target) ||
            this._isDisabledControlTarget(activeElement)
        ) return false;
        if (event && (event.ctrlKey || event.altKey || event.metaKey || event.shiftKey)) {
            return false;
        }

        return true;
    }

    _endTurnActionAllowed(event = null, control = this._findEndTurnControl()) {
        if (!control || !this._shortcutActionAllowed(event)) return false;

        return ![control.target, control.button, control.form].some((element) => {
            return this._isBlockedOrDisabled(element);
        });
    }

    _findDrawControl() {
        const deck = document.querySelector('.playerBoard .deck-stack .active-deck');
        if (!deck || deck.querySelector('.emptyDeck')) return null;

        const button = deck.querySelector('button.draw');
        const form = button?.form || button?.closest('form');
        if (!button || !form) return null;

        return {
            deck,
            button,
            form,
        };
    }

    _drawActionAllowed(event = null, control = this._findDrawControl()) {
        if (!control || !this._shortcutActionAllowed(event)) return false;
        if (this.remainingAllowances().draws <= 0) return false;

        return ![control.deck, control.button, control.form].some((element) => {
            return this._isBlockedOrDisabled(element);
        });
    }

    onEndTurnKeyDown(event) {
        const activationEvent = event.key === 'Enter' || event.key === ' ';
        if (
            event.repeat ||
            this.endTurnHold.isActive() ||
            this.endTurnHold.isProtected() ||
            this.drawHold.isActive() ||
            this.drawHold.isProtected()
        ) {
            if (activationEvent) {
                event.preventDefault();
            }
            return;
        }

        const control = this._findEndTurnControl();
        if (!this._endTurnActionAllowed(event, control)) return;
        if (this.endTurnHold.start(control.target, () => this._submitHeldEndTurn())) {
            event.preventDefault();
        }
    }

    onKeyboardKeyUp(event) {
        if (this._isEndTurnReleaseKey(event)) {
            if (this.endTurnHold.release()) event.preventDefault();
            return;
        }
        if (this._isDrawKey(event) && this.drawHold.release()) event.preventDefault();
    }

    _submitHeldEndTurn() {
        const control = this._findEndTurnControl();
        if (!this._endTurnActionAllowed(null, control)) return;
        if (control.button && typeof control.button.click === 'function') {
            control.button.click();
            return;
        }
        if (typeof control.form.requestSubmit === 'function') {
            control.form.requestSubmit();
        }
    }

    onDrawKeyDown(event) {
        if (
            event.repeat ||
            this.drawHold.isActive() ||
            this.drawHold.isProtected() ||
            this.endTurnHold.isActive() ||
            this.endTurnHold.isProtected()
        ) return;

        let control = this._findDrawControl();
        if (!this._drawActionAllowed(event, control)) return;
        if (this.drawHold.start([control.deck, control.button], () => this._submitHeldDraw())) {
            event.preventDefault();
        }
    }

    _submitHeldDraw() {
        const control = this._findDrawControl();
        if (!this._drawActionAllowed(null, control)) return;
        if (control.button && typeof control.button.click === 'function') {
            control.button.click();
            return;
        }
        if (typeof control.form.requestSubmit === 'function') {
            control.form.requestSubmit(control.button);
        }
    }

    rememberDrawFocusReturn(event) {
        if (!this._drawActionAllowed(event)) return;
        try {
            sessionStorage.setItem(DRAW_FOCUS_RETURN_KEY, window.location.pathname);
        } catch { }
    }

    _laneStepFor(event) {
        return LANE_STEP_BY_KEY[event.key] ?? 0;
    }

    _fanStepDirection(event) {
        if (event.key === '+' || event.key === '=' || event.code === 'NumpadAdd') return 1;
        if (event.key === '-' || event.key === '_' || event.code === 'NumpadSubtract') return -1;
        return 0;
    }

    onKeyboardKeyDown(event) {
        if (event.defaultPrevented) return;
        for (const route of this.keyRoutes) {
            if (!route.guard(event)) continue;
            route.run(event);
            if (!route.fallThrough) return;
        }
    }

    _buildKeyRoutes() {
        return [
            {
                name: 'overlay-toggle',
                guard: (event) =>
                    event.key === '`' || (event.code === 'Backquote' && event.key !== '~'),
                run: (event) => {
                    const target = event.target || document.activeElement;
                    if (
                        this._isTextControlTarget(target) ||
                        this._isTextControlTarget(document.activeElement)
                    ) {
                        event.preventDefault();
                        return;
                    }
                    event.preventDefault();
                    this.toggleDebugParagraphOverlay();
                },
            },
            {
                name: 'end-turn-letter',
                guard: (event) => this._isEndTurnKey(event),
                run: (event) => this.onEndTurnKeyDown(event),
            },
            {
                name: 'draw-letter',
                guard: (event) => this._isDrawKey(event),
                run: (event) => this.onDrawKeyDown(event),
            },
            {
                name: 'invalid-selection-cleanup',
                fallThrough: true,
                guard: () => {
                    const selectedCard = this.keyboardSelection.selectedCard;
                    return Boolean(selectedCard) &&
                        !this.control.isPlayableKeyboardCard(selectedCard) &&
                        !this.control.isGhostFlipCandidate(selectedCard);
                },
                run: () => this.clearKeyboardSelection(),
            },
            {
                name: 'cancel',
                guard: (event) =>
                    event.key === '0' || event.key === 'Backspace' || event.key === 'Escape',
                run: (event) => {
                    if (!this.keyboardSelection.selectedCard && !this.keyboardSelection.digitBuffer) {
                        return;
                    }
                    this._cancelKeyboardSelectionFromEvent(event);
                },
            },
            {
                name: 'confirm-activate',
                guard: (event) =>
                    (event.key === 'Enter' || event.key === ' ') &&
                    !this.keyboardSelection.selectedCard &&
                    !this.keyboardSelection.digitBuffer,
                run: (event) => {
                    if (this._isKeyboardDrawTarget(event)) {
                        this.rememberDrawFocusReturn(event);
                        return;
                    }
                    if (this._isKeyboardEndTurnTarget(event)) {
                        this.onEndTurnKeyDown(event);
                        return;
                    }
                    const selectableHandCard = this._keyboardSelectableHandCard(event);
                    if (!selectableHandCard) {
                        this.control.flipKeyboardFocusedCard(event);
                        return;
                    }
                    if (event.repeat) return;
                    event.preventDefault();
                    const ordinal = String(
                        this.control.orderableKeyboardCards().indexOf(selectableHandCard) + 1
                    );
                    this.selectOrderedCard(selectableHandCard, ordinal, event);
                },
            },
            {
                name: 'confirm',
                guard: (event) =>
                    Boolean(this.keyboardSelection.selectedCard) &&
                    (event.key === 'Enter' || event.key === ' ' ||
                        event.key === 'Space' || event.key === 'Spacebar'),
                run: (event) => {
                    if (event.repeat) return;
                    if (this.keyboardSelection.ghostFlip) {
                        if (this.control.confirmGhostFlipSelection(event)) event.preventDefault();
                        return;
                    }
                    const selectedCard = this.keyboardSelection.selectedCard;
                    if (selectedCard && selectedCard.dataset.stagedFlipped === 'true') {
                        this.clearKeyboardSelection();
                        return;
                    }
                    if (!this._keyboardActionAllowed(event)) return;
                    if (this.control.confirmKeyboardSelection()) event.preventDefault();
                },
            },
            {
                name: 'region-arrows',
                guard: (event) =>
                    REGION_ARROW_KEYS.has(event.key) &&
                    !this.keyboardSelection.selectedCard &&
                    !this.keyboardSelection.ghostFlip,
                run: (event) => {
                    if (!this._keyboardInteractionAllowed(event)) return;
                    if (this.control.navigate(event.key, document.activeElement)) {
                        event.preventDefault();
                    }
                },
            },
            {
                name: 'lane-cycle',
                guard: (event) => {
                    const selection = this.keyboardSelection;
                    return Boolean(selection.selectedCard) &&
                        !selection.ghostFlip &&
                        selection.lanePreviewActive &&
                        this._laneStepFor(event) !== 0;
                },
                run: (event) => {
                    if (!this._keyboardActionAllowed(event)) return;
                    const currentLane = this.keyboardSelection.currentLane;
                    const nextLane = ((currentLane - 1 + this._laneStepFor(event) + 4) % 4) + 1;
                    if (this.control.moveKeyboardSelection(nextLane)) event.preventDefault();
                },
            },
            {
                name: 'hand-cycle',
                guard: (event) => {
                    const selection = this.keyboardSelection;
                    return Boolean(selection.selectedCard) &&
                        !selection.ghostFlip &&
                        !selection.lanePreviewActive &&
                        (event.key === 'ArrowLeft' || event.key === 'ArrowRight');
                },
                run: (event) => {
                    if (!this._keyboardActionAllowed(event)) return;
                    const eligibleCards = this.control.playableKeyboardCards();
                    if (eligibleCards.length === 0) return;
                    const currentIndex = eligibleCards.indexOf(this.keyboardSelection.selectedCard);
                    const direction = event.key === 'ArrowRight' ? 1 : -1;
                    const fallbackIndex = direction > 0 ? 0 : eligibleCards.length - 1;
                    const nextIndex = currentIndex === -1
                        ? fallbackIndex
                        : (((currentIndex + direction) % eligibleCards.length) + eligibleCards.length) % eligibleCards.length;
                    const nextCard = eligibleCards[nextIndex];
                    this.control.clearKeyboardSelection({ removePreview: false });
                    this.control.selectKeyboardCard(nextCard, String(nextIndex + 1));
                    event.preventDefault();
                },
            },
            {
                name: 'fan-stepping',
                guard: (event) => this._fanStepDirection(event) !== 0,
                run: (event) => {
                    if (this.keyboardSelection.ghostFlip) return;
                    if (!this._keyboardActionAllowed(event)) return;
                    const stepDirection = this._fanStepDirection(event);
                    const eligibleCards = this.control.playableKeyboardCards();
                    const activeSelection =
                        this.keyboardSelection.selectedCard || this.keyboardSelection.digitBuffer;
                    let stepped = false;
                    if (!activeSelection) {
                        if (stepDirection > 0 && eligibleCards.length > 0) {
                            stepped = this.control.selectKeyboardCard(eligibleCards[0], '1');
                        }
                    } else if (eligibleCards.length >= 2) {
                        const currentIndex = eligibleCards.indexOf(this.keyboardSelection.selectedCard);
                        const nextIndex =
                            (((currentIndex + stepDirection) % eligibleCards.length) +
                                eligibleCards.length) % eligibleCards.length;
                        stepped = this.control.selectKeyboardCard(
                            eligibleCards[nextIndex],
                            String(nextIndex + 1),
                        );
                    }
                    if (stepped) event.preventDefault();
                },
            },
            {
                name: 'digit-selection',
                guard: (event) => !event.repeat && DIGIT_KEY_PATTERN.test(event.key),
                run: (event) => {
                    const orderableCards = this.control.orderableKeyboardCards();
                    if (orderableCards.length === 0) return;

                    event.preventDefault();
                    const digitBuffer = `${this.keyboardSelection.digitBuffer}${event.key}`;
                    this.keyboardSelection.digitBuffer = digitBuffer;
                    const ordinal = this.control.noZeroOrdinal(digitBuffer);
                    if (ordinal) {
                        if (ordinal <= orderableCards.length) {
                            this.selectOrderedCard(orderableCards[ordinal - 1], digitBuffer, event);
                            return;
                        }
                    }
                    const lastDigitBuffer = digitBuffer.slice(-1);
                    const lastDigitOrdinal = this.control.noZeroOrdinal(lastDigitBuffer);
                    if (lastDigitOrdinal && lastDigitOrdinal <= orderableCards.length) {
                        this.selectOrderedCard(
                            orderableCards[lastDigitOrdinal - 1],
                            lastDigitBuffer,
                            event,
                        );
                        return;
                    }
                    this.clearKeyboardSelection();
                },
            },
        ];
    }

    toggleDebugParagraphOverlay() {
        document.querySelectorAll(
            '.playerScreen .deckHand > p, .playerScreen .enemyDeckHand > p, .playerScreen .lanes .lane > p'
        ).forEach(element => {
            element.classList.toggle('debug-overlay-visible');
        });
    }

    selectOrderedCard(card, digitBuffer, event) {
        if (this.control.isPlayableKeyboardCard(card)) {
            if (!this._keyboardActionAllowed(event)) return;
            this.control.selectKeyboardCard(card, digitBuffer);
            return;
        }
        if (this.control.isGhostFlipCandidate(card)) {
            if (!this._ghostFlipInteractionAllowed(event)) return;
            this.control.selectKeyboardCard(card, digitBuffer);
            return;
        }
        if (card.dataset.stagedFlipped === 'true' && card.classList.contains('ghost')) {
            if (typeof card.focus === 'function') card.focus({ preventScroll: true });
            this.clearKeyboardSelection();
        }
    }

    clearKeyboardSelection(opts) {
        this._teardownMouseSelectionListeners();
        const marker = document.getElementById('mousePreviewCursor');
        if (marker) marker.remove();
        return this._keyboardSelectionControl.clearKeyboardSelection(opts);
    }

    cancelKeyboardSelection() {
        const card = this.keyboardSelection?.selectedCard ?? null;
        this.clearKeyboardSelection();
        if (card && this.control.orderableKeyboardCards().includes(card)) {
            card.focus({ preventScroll: true });
        }
    }

    onHandCardClick(event) {
        const target = event.target;
        const card = typeof target.closest === 'function'
            ? target.closest('.playerScreen .deckHand .hand-scroll ul.hand li.cardContainer')
            : null;
        const invalid = !card || (event.button !== 0) || this._isTextControlTarget(target) || this._keyboardTransitionActive() || Date.now() - this.lastDragEndedAt < 100;
        if (invalid){
            this.cancelKeyboardSelection();
            return;
        }
        const orderable = this.control.orderableKeyboardCards();
        const index = orderable.indexOf(card);
        if (index === -1) return;
        if (this.control.playableKeyboardCards().includes(card)) {
            if (!this._keyboardActionAllowed(event)) return;
            this.selectHandCardByMouse(card, String(index + 1), event);
            return;
        }
        if (!card.classList.contains('ghost')) {
            if (!this._ghostFlipInteractionAllowed(event)) return;
            this.control.selectKeyboardCard(card, String(index + 1));
            return;
        }
        if (card.dataset.stagedFlipped === 'true') {
            if (typeof card.focus === 'function') card.focus({ preventScroll: true });
            this.clearKeyboardSelection();
            return;
        }
        if (!this._ghostFlipInteractionAllowed(event)) return;
        this.control.selectKeyboardCard(card, String(index + 1));
    }

    selectHandCardByMouse(card, digitBuffer = this.keyboardSelection?.digitBuffer ?? '', event = null) {
        if (!this._hasPlayerBoard() || this._keyboardTransitionActive()) {
            this.clearKeyboardSelection();
            return false;
        }
        if (this.remainingAllowances().plays <= 0) {
            this.clearKeyboardSelection();
            return false;
        }
        if (!this.control.isPlayableKeyboardCard(card)) return false;
        const laneValue = this._cardLaneValue(card);
        if (!laneValue) return false;
        const cardIdInput = this._cardIdInput(card);
        if (!cardIdInput?.value) return false;

        this.control.clearKeyboardSelection();
        this._persistHandSlot(digitBuffer);
        card.classList.add('keyboard-selected');
        card.dataset.keyboardSelected = 'true';
        card.setAttribute('aria-selected', 'true');
        if (typeof card.focus === 'function') card.focus({ preventScroll: true });
        this.control.state = {
            selectedCard: card,
            cardId: cardIdInput.value,
            sourceLane: card.dataset.sourceLane || '0',
            sourceOrdinal: String(this.playerHandCards().indexOf(card)),
            laneValue,
            currentLane: laneValue,
            hologram: null,
            rotation: null,
            digitBuffer,
            ghostFlip: false,
            lanePreviewActive: false,
            mouseSelecting: true,
            hoveredLaneValue: null,
        };
        this._updateMousePreviewCursor(event);
        this._refreshFocusArrowFromMouse();
        this._installMouseSelectionListeners();
        return true;
    }

    _updateMousePreviewCursor(event = null) {
        const state = this.control?.state;
        if (!state?.mouseSelecting) return;
        let x = state.mouseCursorX;
        let y = state.mouseCursorY;
        if (event) {
            x = event.clientX;
            y = event.clientY;
            state.mouseCursorX = x;
            state.mouseCursorY = y;
        }
        if (x == null || y == null) {
            if (!event) return;
        }
        let marker = document.getElementById('mousePreviewCursor');
        if (!marker) {
            marker = document.createElement('div');
            marker.id = 'mousePreviewCursor';
            marker.className = 'mouse-preview-cursor';
            document.body.appendChild(marker);
        }
        if (x != null && y != null) {
            marker.style.left = `${x}px`;
            marker.style.top = `${y}px`;
        }
    }

    _refreshFocusArrowFromMouse() {
        const state = this.control?.state;
        if (!state?.mouseSelecting || !state.selectedCard) return;
        const card = state.selectedCard;
        const target = this._mouseFocusTarget(card);
        this.control.onFocusOut(card);
        if (!target) return;
        this.control._focusArrow = {
            source: card,
            target,
            arrow: window.HologramArrows.createFocusArrow(card, target),
        };
    }

    _mouseFocusTarget(card) {
        if (!card) return null;
        const state = this.control?.state;
        if (!state?.mouseSelecting) return null;
        if (state.hoveredLaneValue && state.hologram) {
            return state.hologram.querySelector('.cardContainer') || state.hologram;
        }
        return document.getElementById('mousePreviewCursor');
    }

    _installMouseSelectionListeners() {
        if (this._mouseSelectionListenersInstalled) return;
        this._mouseMoveHandler = (event) => {
            const state = this.control?.state;
            if (!state?.mouseSelecting) return;
            this._updateMousePreviewCursor(event);
            this._refreshFocusArrowFromMouse();
        };
        document.addEventListener('mousemove', this._mouseMoveHandler);
        this._mouseSelectionListenersInstalled = true;
    }

    _teardownMouseSelectionListeners() {
        if (!this._mouseSelectionListenersInstalled) return;
        document.removeEventListener('mousemove', this._mouseMoveHandler);
        this._mouseSelectionListenersInstalled = false;
        this._mouseMoveHandler = null;
        const marker = document.getElementById('mousePreviewCursor');
        if (marker) marker.remove();
    }

    onCardDragStart(e) {
        this.clearKeyboardSelection();
        if (this.remainingAllowances().plays <= 0) {
            e.preventDefault();
            return;
        }
        this.draggedCard = e.currentTarget;
        this.draggedCard.classList.add('dragging');
        e.dataTransfer.effectAllowed = 'move';
        e.dataTransfer.setDragImage(this.draggedCard,180, 150);
        this.highlightAllDropZones(true);
    }

    onCardDragEnd(e) {
        this.draggedCard.classList.remove('dragging');
        this.highlightAllDropZones(false);
        this.lastDragEndedAt = Date.now();
    }

    onDropZoneDragOver(e) {
        e.preventDefault();
        e.dataTransfer.dropEffect = 'move';
        const zone = e.currentTarget;
        zone.classList.add('drop-zone-active');
        return false;
    }

    onDropZoneDragLeave(e) {
        const zone = e.currentTarget;
        zone.classList.remove('drop-zone-active');
        return false;
    }

    onDropZoneClick(e) {
        if (!this.keyboardSelection.selectedCard) return;
        if (!this._keyboardActionAllowed(e)) return;

        const zone = e.currentTarget;
        const laneValue = Array.from(this.dropZones.entries()).find(
            ([, zoneData]) => zoneData.element === zone
        )?.[0];
        if (!laneValue) return;
        const state = this.control?.state;
        if (state?.mouseSelecting && state.laneValue !== laneValue) {
            this.onDropZoneMouseEnter(e, laneValue);
        }
        if (!this.control.confirmKeyboardSelection(laneValue)) return;

        e.preventDefault();
        e.stopPropagation();
    }

    onDropZoneDrop(e) {
        e.preventDefault();
        e.stopPropagation();
        const zone = e.currentTarget;
        zone.classList.remove('drop-zone-active');

        if (this.draggedCard) {
            const laneElement = zone.closest('li.lane');
            const holoRow = laneElement.querySelector('.hologramRow');
            const laneValue = parseInt(zone.id.split('-')[2]);

            const hologram = this._buildPlayHologram(this.draggedCard, laneValue);
            if (!hologram) return false;
            holoRow.appendChild(hologram);

            if (!this._stagePlay(this.draggedCard, laneValue, hologram)) {
                hologram.remove();
            } else {
                window.gameSounds?.play('card-drop');
            }
        }
        return false;
    }

    onHandZoneDrop(e) {
        e.preventDefault();
        e.stopPropagation();        
        if (this.draggedCard) {
            this.onHandCardClick(e);
        }
        return false;
    }

    onCardTouchStart(event) {
        if (this.touchDrag || !this._hasPlayerBoard()) return;
        const card = event.currentTarget;
        const touch = event.changedTouches?.[0];
        if (!card || !touch) return;
        if (this.remainingAllowances().plays <= 0) return;
        if (this._keyboardTransitionActive()) return;
        if (!this.control.isPlayableKeyboardCard(card)) return;

        this.touchDrag = {
            card,
            identifier: touch.identifier,
            startClientX: touch.clientX,
            startClientY: touch.clientY,
            currentClientX: touch.clientX,
            currentClientY: touch.clientY,
            lifted: false,
            hoveredLaneValue: null,
            clone: null,
            cloneOffsetX: 0,
            cloneOffsetY: 0,
        };
        this._touchMoveHandler = (moveEvent) => this.onCardTouchMove(moveEvent);
        this._touchEndHandler = (endEvent) => this.onCardTouchEnd(endEvent);
        this._touchCancelHandler = (cancelEvent) => this.onCardTouchCancel(cancelEvent);
        this._touchContextMenuHandler = (menuEvent) => {
            if (this.touchDrag) menuEvent.preventDefault();
        };
        document.addEventListener('touchmove', this._touchMoveHandler, { passive: false });
        document.addEventListener('touchend', this._touchEndHandler);
        document.addEventListener('touchcancel', this._touchCancelHandler);
        document.addEventListener('contextmenu', this._touchContextMenuHandler);
    }

    onCardTouchMove(event) {
        const drag = this.touchDrag;
        if (!drag) return;
        const touch = touchWithIdentifier(event.touches, drag.identifier);
        if (!touch) return;
        if (!drag.lifted) {
            const dx = touch.clientX - drag.startClientX;
            const dy = touch.clientY - drag.startClientY;
            if (Math.max(Math.abs(dx), Math.abs(dy)) < TOUCH_DRAG_SLOP_PX) return;
            if (Math.abs(dx) > Math.abs(dy)) {
                this.cancelCardTouchDrag();
                return;
            }
            this.liftTouchDragCard(drag);
        }
        event.preventDefault();
        drag.currentClientX = touch.clientX;
        drag.currentClientY = touch.clientY;
        this.moveTouchDragClone(drag);
        this.updateTouchDropHighlight(
            this.laneValueForTouchElement(this.elementForTouchPoint(drag))
        );
    }

    onCardTouchEnd(event) {
        const drag = this.touchDrag;
        if (!drag) return;
        const touch = touchWithIdentifier(event.changedTouches, drag.identifier);
        if (!drag.lifted) {
            this.cancelCardTouchDrag();
            return;
        }
        event.preventDefault();
        if (touch) {
            drag.currentClientX = touch.clientX;
            drag.currentClientY = touch.clientY;
        }
        const element = this.elementForTouchPoint(drag);
        const laneValue = this.laneValueForTouchElement(element);
        if (laneValue && !this._keyboardTransitionActive() && this.remainingAllowances().plays > 0) {
            this.onDropZoneDrop({
                currentTarget: this.dropZones.get(laneValue).element,
                preventDefault() {},
                stopPropagation() {},
            });
        } else if (this.handZone?.contains(element)) {
            this.onHandZoneDrop({
                target: element,
                button: 0,
                clientX: drag.currentClientX,
                clientY: drag.currentClientY,
                preventDefault() {},
                stopPropagation() {},
            });
        }
        this.cancelCardTouchDrag();
    }

    onCardTouchCancel() {
        if (!this.touchDrag) return;
        this.cancelCardTouchDrag();
    }

    liftTouchDragCard(drag) {
        this.clearKeyboardSelection();
        drag.lifted = true;
        this.draggedCard = drag.card;
        drag.card.classList.add('dragging');
        this.highlightAllDropZones(true);
        const rect = drag.card.getBoundingClientRect();
        drag.cloneOffsetX = drag.startClientX - rect.left;
        drag.cloneOffsetY = drag.startClientY - rect.top;
        const cardClone = drag.card.cloneNode(true);
        cardClone.classList.remove('dragging');
        const wrap = document.createElement('div');
        wrap.classList.add('playingCards', 'touch-drag-clone');
        wrap.style.setProperty('--board-scale', getComputedStyle(drag.card).getPropertyValue('--board-scale') || '1');
        wrap.appendChild(cardClone);
        document.body.appendChild(wrap);
        drag.clone = wrap;
        this.moveTouchDragClone(drag);
    }

    moveTouchDragClone(drag) {
        if (!drag.clone) return;
        drag.clone.style.left = `${drag.currentClientX - drag.cloneOffsetX}px`;
        drag.clone.style.top = `${drag.currentClientY - drag.cloneOffsetY}px`;
    }

    elementForTouchPoint(drag) {
        return document.elementFromPoint(drag.currentClientX, drag.currentClientY);
    }

    laneValueForTouchElement(element) {
        if (!element || typeof element.closest !== 'function') return null;
        const lane = element.closest('li.lane');
        if (!lane || !this.playerBoard?.contains(lane)) return null;
        const laneValue = this._laneValueForCard(lane);
        return this.dropZones.has(laneValue) ? laneValue : null;
    }

    updateTouchDropHighlight(laneValue) {
        const drag = this.touchDrag;
        if (!drag || drag.hoveredLaneValue === laneValue) return;
        if (drag.hoveredLaneValue) {
            this.dropZones.get(drag.hoveredLaneValue)?.element.classList.remove('drop-zone-active');
        }
        if (laneValue) {
            this.dropZones.get(laneValue)?.element.classList.add('drop-zone-active');
        }
        drag.hoveredLaneValue = laneValue;
    }

    cancelCardTouchDrag() {
        const drag = this.touchDrag;
        if (!drag) return;
        drag.card.classList.remove('dragging');
        if (drag.clone?.parentNode) drag.clone.remove();
        this.highlightAllDropZones(false);
        document.removeEventListener('touchmove', this._touchMoveHandler);
        document.removeEventListener('touchend', this._touchEndHandler);
        document.removeEventListener('touchcancel', this._touchCancelHandler);
        document.removeEventListener('contextmenu', this._touchContextMenuHandler);
        this._touchMoveHandler = null;
        this._touchEndHandler = null;
        this._touchCancelHandler = null;
        this._touchContextMenuHandler = null;
        if (this.draggedCard === drag.card) this.draggedCard = null;
        this.touchDrag = null;
        if (drag.lifted) this.lastDragEndedAt = Date.now();
    }

    _stagePlay(card, laneValue, hologram, preserveKeyboardPreview = false, sourceState = null) {
        const cardIdInput = this._cardIdInput(card);
        if (!cardIdInput?.value || !hologram) return false;

        const cardId = sourceState?.cardId ?? cardIdInput.value;
        const sourceLane = sourceState?.sourceLane ?? card.dataset.sourceLane ?? '0';
        const sourceOrdinal = sourceState?.sourceOrdinal ?? card.dataset.sourceOrdinal ?? '0';
        if (preserveKeyboardPreview) this.clearKeyboardSelection({removePreview: false});
        this.createupdateCookie(cardId, laneValue, false, sourceLane, sourceOrdinal);

        card.classList.add('ghost');
        card.setAttribute('draggable', 'false');
        card.setAttribute('tabindex', '0');
        card.dataset.stagedLane = String(laneValue);
        hologram.dataset.stagedForCardId = String(cardId);
        window.HologramArrows.addHoverArrow(card, hologram);
        this._recordStagedTurnAction('plays');
        return true;
    }

    _buildPlayHologram(sourceCard, laneValue, keyboardPreview = false, rotation = null) {
        if (!sourceCard) return null;

        const hologram = document.createElement('div');
        const copycard = sourceCard.cloneNode(true);
        copycard.classList.remove('dragging');
        copycard.removeAttribute('draggable');

        if (keyboardPreview) {
            copycard.classList.remove('faceDown', 'ghost', 'loading', 'keyboard-selected');
            copycard.removeAttribute('aria-selected');
            delete copycard.dataset.keyboardSelected;
            copycard.classList.add('faceUp');
            copycard.removeAttribute('tabindex');
            copycard.querySelectorAll('.back').forEach(cardFace => cardFace.classList.remove('back'));
            this._removePreviewControls(copycard);
        } else {
            copycard.classList.add('faceDown');
            copycard.classList.remove('keyboard-selected');
            copycard.removeAttribute('aria-selected');
            delete copycard.dataset.keyboardSelected;
            copycard.setAttribute('tabindex', '0');
            const cardFace = copycard.querySelector(':scope > .card');
            if (cardFace) cardFace.classList.add('back');
            const button = copycard.querySelector('button');
            if (button) button.setAttribute('inert', 'true');
        }

        hologram.appendChild(copycard);
        hologram.classList.add('hologram');
        if (keyboardPreview) {
            hologram.classList.add('keyboard-preview');
            hologram.dataset.keyboardPreview = 'true';
            const sourceCardId = this._cardIdInput(sourceCard)?.value;
            if (sourceCardId) hologram.dataset.sourceCardId = sourceCardId;
        } else {
            const faceDownCard = hologram.querySelector('.cardContainer.faceDown');
            if (faceDownCard) {
                faceDownCard.addEventListener(
                    'click',
                    (event) => this.onFaceDownCardClick(event, laneValue),
                    { once: true },
                );
            }
        }
        hologram.style.setProperty(
            '--card-rotation',
            rotation ?? `${(Math.random() * 8 - 4).toFixed(1)}deg`,
        );
        return hologram;
    }

    _removePreviewControls(card) {
        card.querySelectorAll('button').forEach(button => {
            const parent = button.parentNode;
            while (button.firstChild) parent.insertBefore(button.firstChild, button);
            button.remove();
        });
        card.querySelectorAll('form').forEach(form => {
            const parent = form.parentNode;
            while (form.firstChild) parent.insertBefore(form.firstChild, form);
            form.remove();
        });
        card.querySelectorAll('input, select, textarea').forEach(control => control.remove());
    }

    onFaceDownCardClick(e, laneValue) {
        if (this.remainingAllowances().flips <= 0) return;
        const card = (e.currentTarget instanceof Element ? e.currentTarget : null)
            ?? e.target.closest('.cardContainer');
        if (!card || card.closest('.keyboard-preview')) return;
        if (card.dataset.stagedFlipped === 'true') return;
        const cardId = card.querySelectorAll('input[name="card_id"]')[0].value;
        const sourceLane = card.dataset.sourceLane ?? '0';
        const sourceOrdinal = card.dataset.sourceOrdinal ?? '0';
        this.createupdateCookie(`${cardId}`, `${laneValue}`, true, sourceLane, sourceOrdinal);

        if (!card.closest('.hologram')) {
            const laneElement = card.closest('li.lane');
            const holoRow = laneElement.querySelector('.hologramRow');

            card.classList.add('ghost');
            card.dataset.stagedFlipped = 'true';

            const flipHologram = document.createElement('div');
            const holoClone = card.cloneNode(true);
            holoClone.classList.remove('ghost');
            holoClone.classList.add('faceUp');
            const form = holoClone.querySelector('form');
            if (form) form.remove();
            const buttons = holoClone.querySelectorAll('button');
            buttons.forEach(btn => btn.remove());

            const cloneCardDiv = holoClone.querySelector(':scope > .card');
            if (cloneCardDiv) cloneCardDiv.classList.remove('back');
            holoClone.classList.remove('faceDown');
            holoClone.removeAttribute('tabindex');

            flipHologram.classList.add('hologram');
            flipHologram.dataset.flipForCardId = String(cardId);
            flipHologram.appendChild(holoClone);
            flipHologram.style.setProperty('--card-rotation', `${(Math.random() * 8 - 4).toFixed(1)}deg`);
            holoRow.appendChild(flipHologram);

            const holoCard = flipHologram.querySelector('.cardContainer');
            if (holoCard) {
                holoCard.addEventListener('click', (ev) => {
                    if (card.dataset.stagedFlipped === 'true') return;
                    this.onFaceDownCardClick(ev, laneValue);
                }, { once: true });
            }

            window.HologramArrows.addHoverArrow(card, flipHologram);
        } else {
            card.classList.remove('faceDown');
            const cardDiv = card.querySelector(':scope > .card');
            if (cardDiv) cardDiv.classList.remove('back');
            card.removeAttribute('tabindex');
            card.dataset.stagedFlipped = 'true';
            const handGhost = this.control.handCardForId(cardId);
            if (handGhost) handGhost.dataset.stagedFlipped = 'true';
        }

        this._recordStagedTurnAction('flips');
    }

    createupdateCookie(cardId, laneValue, flipFaceUp=false, sourceLane=null, sourceOrdinal=null) {
        const path = window.location.pathname;
        let shortPath = path.substring(0, path.lastIndexOf('action'));
        if (!shortPath ) {
            shortPath = path;
        }
        const payload = {
            laneValue: `${laneValue}`,
            sourceLane: sourceLane ?? 0,
            sourceOrdinal: sourceOrdinal ?? 0,
            flipFaceUp,
        };
        document.cookie=`${cardId}=${encodeURIComponent(JSON.stringify(payload))};path=${shortPath}`;
    }

    highlightAllDropZones(highlight) {
        this.dropZones.forEach((zoneData) => {
            const zone = zoneData.element;
            if (highlight) {
                zone.classList.add('drop-zone-highlight');
            } else {
                zone.classList.remove('drop-zone-highlight');
                zone.classList.remove('drop-zone-active');
            }
        });
    }

    destroy() {
        this.clearKeyboardSelection();
        this.cancelCardTouchDrag();
        this.cancelShortcutHolds();
        if (this.keyboardListenersBound) {
            document.removeEventListener('keydown', this.keyboardKeydownHandler, true);
            document.removeEventListener('keyup', this.keyboardKeyupHandler, true);
            document.removeEventListener('click', this.keyboardClickHandler);
            document.removeEventListener('visibilitychange', this.keyboardVisibilityHandler);
            window.removeEventListener('blur', this.keyboardBlurHandler);
            window.removeEventListener('pagehide', this.keyboardPageHideHandler);
        }
        if (this.keyboardObserver) {
            this.keyboardObserver.disconnect();
            this.keyboardObserver = null;
        }
        this.createdDropZones.forEach(dropZone => dropZone.remove());
        this.createdDropZones = [];
        this.dropZones.clear();
        this.handZone = null;
        this.draggedCard = null;
        if (this.focusDelegateHandler) {
            const playerScreen = document.querySelector('.playerScreen');
            if (playerScreen) {
                playerScreen.removeEventListener('focusin', this.focusDelegateHandler, true);
                playerScreen.removeEventListener('focusout', this.focusDelegateHandler, true);
            }
            this.focusDelegateHandler = null;
        }
        this.keyboardListenersBound = false;
        this.playerBoard = null;
        this._keyboardSelectionControl = null;
    }
}

document.addEventListener('DOMContentLoaded', () => {
    window.cardDragDrop = new CardDragDropSystem();
});
