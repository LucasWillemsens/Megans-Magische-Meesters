class KeyboardSelectionControl {
    constructor(parent) {
        this.parent = parent;
        this.navigator = new window.RegionNavigator({ system: parent, control: this });
        this.state = this._emptyKeyboardSelection();
        this._focusArrow = null;
        const raw = Number.parseInt(
            document.getElementById('turnLimits')?.dataset.focusedHandCard ?? '',
            10,
        );
        this.persistedHandSlot = Number.isInteger(raw) && raw >= 1 ? raw : 1;
    }

    _emptyKeyboardSelection() {
        return {
            selectedCard: null,
            cardId: null,
            sourceLane: null,
            sourceOrdinal: null,
            laneValue: null,
            currentLane: null,
            hologram: null,
            rotation: null,
            digitBuffer: "",
            ghostFlip: false,
            lanePreviewActive: false,
            mouseSelecting: false,
            hoveredLaneValue: null,
        };
    }

    isPlayableKeyboardCard(card) {
        if (!card || !card.matches('li.cardContainer')) return false;
        if (!this.parent.playerHandCards().includes(card)) return false;
        if (card.closest('.enemyBoard, .enemyDeckHand, .enemyHand')) return false;
        if (card.classList.contains('blocked') || card.closest('.blocked')) return false;
        if (card.classList.contains('ghost') || card.closest('.ghost')) return false;
        if (card.classList.contains('staged') || card.dataset.staged === 'true') return false;
        if (card.classList.contains('loading') || card.closest('.loading')) return false;
        if (card.getAttribute('draggable') !== 'true') return false;
        if (card.matches('[aria-disabled="true"], :disabled') || card.querySelector(':disabled')) return false;
        const cardIdInput = this.parent._cardIdInput(card);
        return Boolean(cardIdInput?.value);
    }

    isStagedGhost(card) {
        if (!card || !card.matches('li.cardContainer')) return false;
        if (!this.parent.playerHandCards().includes(card)) return false;
        if (card.closest('.enemyBoard, .enemyDeckHand, .enemyHand')) return false;
        if (card.classList.contains('blocked') || card.closest('.blocked')) return false;
        if (!card.classList.contains('ghost')) return false;
        if (card.classList.contains('loading') || card.closest('.loading')) return false;
        const cardIdInput = this.parent._cardIdInput(card);
        return Boolean(cardIdInput?.value);
    }

    isOrderableKeyboardCard(card) {
        if (!card || !card.matches('li.cardContainer')) return false;
        if (this.isPlayableKeyboardCard(card)) return true;
        return this.isStagedGhost(card);
    }

    isGhostFlipCandidate(card) {
        if (!card || !card.matches('li.cardContainer')) return false;
        if (!this.parent.playerHandCards().includes(card)) return false;
        if (card.closest('.enemyBoard, .enemyDeckHand, .enemyHand')) return false;
        if (card.classList.contains('blocked') || card.closest('.blocked')) return false;
        if (!card.classList.contains('ghost')) return false;
        if (card.dataset.stagedFlipped === 'true') return false;
        if (card.classList.contains('loading') || card.closest('.loading')) return false;
        if (this.parent.remainingAllowances().flips <= 0) return false;
        if (!this.stagedLaneForGhost(card)) return false;
        const cardIdInput = this.parent._cardIdInput(card);
        return Boolean(cardIdInput?.value);
    }

    stagedLaneForGhost(card) {
        const stored = Number.parseInt(card.dataset.stagedLane, 10);
        if (stored >= 1 && stored <= 4) return stored;
        return null;
    }

    handCardForId(cardId) {
        return this.parent.playerHandCards().find(card => {
            const input = this.parent._cardIdInput(card);
            return input && String(input.value) === String(cardId);
        }) || null;
    }

    noZeroOrdinal(buffer) {
        if (!/^[1-9]+$/.test(buffer)) return null;
        let ordinal = 0;
        for (const character of buffer) {
            ordinal = ordinal * 9 + Number.parseInt(character, 10);
            if (!Number.isSafeInteger(ordinal)) return Number.POSITIVE_INFINITY;
        }
        return ordinal;
    }

    playableKeyboardCards() {
        if (
            !this.parent._hasPlayerBoard() ||
            this.parent._keyboardTransitionActive() ||
            this.parent.remainingAllowances().plays <= 0
        ) return [];
        return this.parent.playerHandCards().filter(card => this.isPlayableKeyboardCard(card));
    }

    orderableKeyboardCards() {
        if (!this.parent._hasPlayerBoard() || this.parent._keyboardTransitionActive()) return [];
        return this.parent.playerHandCards().filter(card => this.isOrderableKeyboardCard(card));
    }

    flipKeyboardFocusedCard(event) {
        if (this.parent._keyboardTransitionActive()) return;
        const card = this._keyboardFlipTarget(event);
        if (!card || event.repeat) return;
        const laneValue = this.parent._laneValueForCard(card);
        if (
            laneValue == null ||
            this.parent.remainingAllowances().flips <= 0 ||
            card.classList.contains('blocked') ||
            card.closest('.blocked') ||
            card.classList.contains('ghost')
        ) return;
        event.preventDefault();
        this.parent.onFaceDownCardClick(event, laneValue);
    }

    _keyboardFlipTarget(event) {
        for (const candidate of [event.target, document.activeElement]) {
            if (!candidate || typeof candidate.closest !== 'function') continue;
            const card = candidate.closest(
                '.playerBoard ul.cardRow li.cardContainer.faceDown, ' +
                '.hologram.keyboard-staged .cardContainer.faceDown'
            );
            if (card) return card;
        }
        return null;
    }

    _keyboardHologramRow(laneValue) {
        const zone = this.parent.dropZones.get(laneValue)?.element;
        return zone?.closest('li.lane')?.querySelector('.hologramRow') || null;
    }

    _selectGhostFlipCard(card, digitBuffer) {
        const laneValue = this.stagedLaneForGhost(card);
        const cardIdInput = this.parent._cardIdInput(card);
        if (!laneValue || !cardIdInput?.value) return false;

        this.clearKeyboardSelection();
        this.parent._persistHandSlot(digitBuffer);
        card.classList.add('keyboard-selected');
        card.dataset.keyboardSelected = 'true';
        card.setAttribute('aria-selected', 'true');
        if (typeof card.focus === 'function') card.focus({ preventScroll: true });
        this.state = {
            selectedCard: card,
            cardId: cardIdInput.value,
            sourceLane: card.dataset.sourceLane || '0',
            sourceOrdinal: card.dataset.sourceOrdinal || '0',
            laneValue,
            currentLane: laneValue,
            hologram: null,
            rotation: null,
            digitBuffer,
            ghostFlip: true,
            lanePreviewActive: false,
        };
        return true;
    }

    confirmGhostFlipSelection(event = null) {
        const selection = this.state;
        const card = selection.selectedCard;
        if (!selection.ghostFlip || !this.isGhostFlipCandidate(card)) {
            this.clearKeyboardSelection();
            return false;
        }
        if (!this.parent._ghostFlipInteractionAllowed(event)) return false;

        const cardId = selection.cardId;
        const laneValue = selection.laneValue;
        this.parent.createupdateCookie(cardId, laneValue, true, selection.sourceLane, selection.sourceOrdinal);

        const stagedCard = document.querySelector(
            `.hologram[data-staged-for-card-id="${CSS.escape(cardId)}"] .cardContainer`
        );
        if (stagedCard) {
            stagedCard.classList.remove('faceDown');
            const cardFace = stagedCard.querySelector(':scope > .card');
            if (cardFace) cardFace.classList.remove('back');
            stagedCard.removeAttribute('tabindex');
            stagedCard.dataset.stagedFlipped = 'true';
        }
        card.dataset.stagedFlipped = 'true';
        card.classList.add('ghost-flipped');
        this.parent._recordStagedTurnAction('flips');
        this.clearKeyboardSelection();
        return true;
    }

    selectKeyboardCard(card, digitBuffer = this.state.digitBuffer) {
        if (!this.parent._hasPlayerBoard()) return false;
        if (this.parent._keyboardTransitionActive()) {
            this.clearKeyboardSelection();
            return false;
        }
        if (this.isGhostFlipCandidate(card)) {
            return this._selectGhostFlipCard(card, digitBuffer);
        }
        if (this.parent.remainingAllowances().plays <= 0) {
            this.clearKeyboardSelection();
            return false;
        }
        if (!this.isPlayableKeyboardCard(card)) return false;
        const laneValue = this.parent._cardLaneValue(card);
        const holoRow = laneValue ? this._keyboardHologramRow(laneValue) : null;
        if (!laneValue || !holoRow) return false;

        const hologram = this.parent._buildPlayHologram(card, laneValue, true);
        if (!hologram) return false;

        this.clearKeyboardSelection();
        this.parent._persistHandSlot(digitBuffer);
        holoRow.appendChild(hologram);
        card.classList.add('keyboard-selected');
        card.dataset.keyboardSelected = 'true';
        card.setAttribute('aria-selected', 'true');
        if (typeof card.focus === 'function') card.focus({ preventScroll: true });
        if (document.activeElement === card) this.onFocusIn(card);
        const cardIdInput = this.parent._cardIdInput(card);
        this.state = {
            selectedCard: card,
            cardId: cardIdInput.value,
            sourceLane: card.dataset.sourceLane || '0',
            sourceOrdinal: card.dataset.sourceOrdinal || '0',
            laneValue,
            currentLane: laneValue,
            hologram,
            rotation: hologram.style.getPropertyValue('--card-rotation'),
            digitBuffer,
            lanePreviewActive: true,
        };
        return true;
    }

    moveKeyboardSelection(laneValue) {
        const selection = this.state;
        const parsedLane = Number.parseInt(laneValue, 10);
        if (
            !selection.selectedCard ||
            !Number.isInteger(parsedLane) ||
            parsedLane < 1 ||
            parsedLane > 4 ||
            !this.parent.dropZones.has(parsedLane)
        ) return false;
        if (
            this.parent._keyboardTransitionActive() ||
            this.parent.remainingAllowances().plays <= 0 ||
            !this.isPlayableKeyboardCard(selection.selectedCard)
        ) {
            this.clearKeyboardSelection();
            return false;
        }

        const holoRow = this._keyboardHologramRow(parsedLane);
        const hologram = this.parent._buildPlayHologram(
            selection.selectedCard,
            parsedLane,
            true,
            selection.rotation,
        );
        if (!holoRow || !hologram) return false;

        if (selection.hologram?.parentNode) selection.hologram.remove();
        holoRow.appendChild(hologram);
        selection.hologram = hologram;
        selection.laneValue = parsedLane;
        selection.currentLane = parsedLane;
        this._refreshFocusArrowAfterLaneMove(selection.selectedCard);
        return true;
    }

    _refreshFocusArrowAfterLaneMove(card) {
        if (!this._focusArrow || this._focusArrow.source !== card) return;
        this.onFocusOut(card);
        this.onFocusIn(card);
    }

    confirmKeyboardSelection(laneValue = null) {
        if (!this.state.selectedCard) return false;
        if (
            this.parent._keyboardTransitionActive() ||
            this.parent.remainingAllowances().plays <= 0 ||
            !this.isPlayableKeyboardCard(this.state.selectedCard)
        ) {
            this.clearKeyboardSelection();
            return false;
        }

        const requestedLane = laneValue == null
            ? this.state.currentLane
            : Number.parseInt(laneValue, 10);
        if (!Number.isInteger(requestedLane) || requestedLane < 1 || requestedLane > 4) {
            return false;
        }
        if (requestedLane !== this.state.currentLane && !this.moveKeyboardSelection(requestedLane)) {
            return false;
        }

        const selection = this.state;
        const card = selection.selectedCard;
        if (
            !card ||
            !selection.hologram ||
            !selection.hologram.parentNode ||
            !this.isPlayableKeyboardCard(card) ||
            this.parent._keyboardTransitionActive() ||
            this.parent.remainingAllowances().plays <= 0
        ) {
            this.clearKeyboardSelection();
            return false;
        }

        selection.hologram.remove();
        const hologram = this.parent._buildPlayHologram(card, requestedLane, false, selection.rotation);
        this._keyboardHologramRow(requestedLane).appendChild(hologram);
        hologram.classList.add('keyboard-staged');
        hologram.dataset.keyboardStaged = 'true';

        const staged = this.parent._stagePlay(card, requestedLane, hologram, true, selection);
        hologram.dataset.stagedForCardId = selection.cardId;
        if (staged) this._mirrorStagedFocus(card, hologram);
        return staged;
    }

    clearKeyboardSelection({removePreview = true} = {}) {
        const selection = this.state;
        const card = selection.selectedCard;
        if (this._focusArrow) {
            this._focusArrow.arrow.remove();
            this._focusArrow = null;
        }
        this.state = this._emptyKeyboardSelection();
        if (card) {
            this._clearSelectionStyling(card);
            const activeElement = document.activeElement;
            if (activeElement && (activeElement === card || card.contains(activeElement))) {
                activeElement.blur();
            }
        }
        if (removePreview && selection.hologram?.parentNode) selection.hologram.remove();
    }

    _clearSelectionStyling(card) {
        card.classList.remove('keyboard-selected');
        delete card.dataset.keyboardSelected;
        if (card.getAttribute('aria-selected') === 'true') {
            card.removeAttribute('aria-selected');
        }
    }

    navigate(direction, fromElement) {
        const region = this.navigator.regionFor(fromElement);
        if (region === null) return false;

        let target = null;
        let isHandCard = false;
        if (region === 'hand' && direction === 'ArrowUp') {
            target = this.navigator.firstFieldCard();
        } else if (region === 'hand' && direction === 'ArrowDown') {
            target = this.navigator.endTurnButton();
        } else if (region === 'hand' && (direction === 'ArrowLeft' || direction === 'ArrowRight')) {
            const handStep = direction === 'ArrowRight' ? 1 : -1;
            if (this.navigator.handArrowAtBoundary(fromElement, handStep)) {
                target = this.navigator.handArrowExitButton(handStep);
            } else {
                target = this.navigator.nextHandCard(fromElement, handStep);
                isHandCard = true;
            }
        } else if (region === 'field' && direction === 'ArrowUp') {
            target = this.navigator.endTurnButton();
        } else if (region === 'field' && (direction === 'ArrowLeft' || direction === 'ArrowRight')) {
            target = this.navigator.nextFieldCard(fromElement, direction === 'ArrowRight' ? 1 : -1);
        } else if (region === 'field' && direction === 'ArrowDown') {
            target = this.navigator.handCardAt(this.persistedHandSlot);
            isHandCard = true;
        } else if (region === 'end-turn' && direction === 'ArrowUp') {
            target = this.navigator.handCardAt(this.persistedHandSlot);
            isHandCard = true;
        } else if (region === 'end-turn' && direction === 'ArrowDown') {
            target = this.navigator.drawButton();
        } else if (region === 'end-turn' && direction === 'ArrowRight') {
            target = this.navigator.lastFocusableOrderableHandCard();
        } else if (region === 'draw' && direction === 'ArrowUp') {
            target = this.navigator.endTurnButton();
        } else if (region === 'draw' && direction === 'ArrowDown') {
            target = this.navigator.handCardAt(this.persistedHandSlot);
            isHandCard = true;
        } else if (region === 'draw' && direction === 'ArrowLeft') {
            target = this.navigator.firstFocusableOrderableHandCard();
        }
        if (!target) return false;

        if (isHandCard) {
            let ordinal = this.persistedHandSlot;
            if (region === 'hand' && (direction === 'ArrowLeft' || direction === 'ArrowRight')) {
                const targetIndex = this.playableKeyboardCards().indexOf(target);
                if (targetIndex >= 0) ordinal = targetIndex + 1;
            }
            if (this.selectKeyboardCard(target, String(ordinal))) return true;
            if (typeof target.focus !== 'function') return false;
            target.focus({ preventScroll: true });
            return true;
        }
        if (typeof target.focus !== 'function') return false;
        target.focus({ preventScroll: true });
        return true;
    }

    _mirrorStagedFocus(card, hologram) {
        const ghostCard = hologram.querySelector('.cardContainer');
        if (!ghostCard) return;
        card.addEventListener('focusin', () => ghostCard.classList.add('keyboard-selected'));
        card.addEventListener('focusout', () => ghostCard.classList.remove('keyboard-selected'));
    }

    onFocusIn(card) {
        if (!card) return;
        this._restoreSelectionStylingOnFocus(card);
        const flight = this._focusArrowFlight(card);
        if (!flight) return;
        const target = flight.origin === card ? flight.target : flight.origin;
        if (
            this._focusArrow &&
            this._focusArrow.source === card &&
            this._focusArrow.target === target
        ) return;
        if (this._focusArrow) {
            this._focusArrow.arrow.remove();
            this._focusArrow = null;
        }
        this._focusArrow = {
            source: card,
            target,
            arrow: window.HologramArrows.createFocusArrow(flight.origin, flight.target),
        };
    }

    onFocusOut(card, relatedTarget) {
        this._clearFocusArrow(card);
        if (relatedTarget === undefined) return;
        this._clearSelectionStylingAfterFocusLoss(card, relatedTarget);
    }

    _clearFocusArrow(card) {
        if (!this._focusArrow) return;
        if (this._focusArrow.source !== card) return;
        this._focusArrow.arrow.remove();
        this._focusArrow = null;
    }

    _restoreSelectionStylingOnFocus(card) {
        if (this.state.selectedCard !== card || card.classList.contains('keyboard-selected')) return;
        card.classList.add('keyboard-selected');
        card.dataset.keyboardSelected = 'true';
        card.setAttribute('aria-selected', 'true');
    }

    _clearSelectionStylingAfterFocusLoss(card, relatedTarget) {
        const selectedCard = this.state.selectedCard;
        if (!selectedCard) return;
        if (!this._isWithinSelectionFocusRegion(selectedCard, card)) return;
        if (this._isWithinSelectionFocusRegion(selectedCard, relatedTarget)) return;
        if (this._isPlayedToLane(selectedCard)) return;
        this._clearSelectionStyling(selectedCard);
    }

    _isWithinSelectionFocusRegion(selectedCard, element) {
        if (!element) return false;
        if (element === selectedCard) return true;
        if (typeof selectedCard.contains === 'function' && selectedCard.contains(element)) return true;
        const clone = this._focusArrowTarget(selectedCard);
        if (!clone) return false;
        return clone === element ||
            (typeof clone.contains === 'function' && clone.contains(element));
    }

    _isPlayedToLane(card) {
        if (this.stagedLaneForGhost(card)) return true;
        const cardId = this.parent._cardIdInput(card)?.value;
        if (!cardId) return false;
        return Boolean(document.querySelector(
            `.hologram[data-staged-for-card-id="${CSS.escape(cardId)}"]`
        ));
    }

    _focusArrowTarget(card) {
        if (!card || typeof card.closest !== 'function') return null;
        if (card.closest('.playerScreen .deckHand')) {
            const cardId = this.parent._cardIdInput(card)?.value;
            if (!cardId) return null;
            const stagedHologram = document.querySelector(
                `.hologram[data-staged-for-card-id="${CSS.escape(cardId)}"]`
            );
            if (stagedHologram) return stagedHologram.querySelector('.cardContainer') || null;
            const previewHologram = document.querySelector(
                `.hologram.keyboard-preview[data-keyboard-preview="true"][data-source-card-id="${CSS.escape(cardId)}"]`
            );
            return previewHologram?.querySelector('.cardContainer') || null;
        }
        if (
            card.closest('.playerScreen .playerBoard ul.cardRow') &&
            card.dataset.stagedFlipped === 'true'
        ) {
            const lane = card.closest('li.lane');
            const cardId = this.parent._cardIdInput(card)?.value;
            if (!cardId) return null;
            const flipHologram = lane?.querySelector(
                `:scope > .hologramRow > .hologram[data-flip-for-card-id="${CSS.escape(cardId)}"]`
            );
            return flipHologram?.querySelector('.cardContainer') || null;
        }
        return null;
    }

    _focusArrowFlight(card) {
        if (!card || typeof card.closest !== 'function') return null;
        const stagedHologram = card.closest('.playerScreen .hologram[data-staged-for-card-id]');
        if (stagedHologram) {
            if (!card.classList.contains('faceDown')) return null;
            const handCard = this.handCardForId(stagedHologram.dataset.stagedForCardId);
            if (!handCard) return null;
            return { origin: handCard, target: card };
        }
        const target = this._focusArrowTarget(card);
        if (!target) return null;
        return { origin: card, target };
    }
}

window.KeyboardSelectionControl = KeyboardSelectionControl;
