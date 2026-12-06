const DRAW_FOCUS_RETURN_KEY = 'mmmDrawFocusReturn';

class PausableTimeout {
    constructor(now = () => performance.now()) {
        this.now = now;
        this.tasks = [];
        this.paused = false;
        this.pausedAt = 0;
    }

    schedule(callback, delayMs) {
        const task = {
            callback,
            remaining: Math.max(0, delayMs),
            armed: false,
            startedAt: 0,
            timer: null,
            cancelled: false,
        };
        this.tasks.push(task);
        if (!this.paused) {
            this._arm(task);
        }
        return task;
    }

    _arm(task) {
        if (task.cancelled || task.armed) return;
        task.armed = true;
        task.startedAt = this.now();
        task.timer = window.setTimeout(() => this._run(task), task.remaining);
    }

    _run(task) {
        this._remove(task);
        if (task.cancelled) return;
        task.callback();
    }

    _remove(task) {
        const index = this.tasks.indexOf(task);
        if (index !== -1) this.tasks.splice(index, 1);
    }

    cancelAll() {
        for (const task of [...this.tasks]) {
            task.cancelled = true;
            if (task.timer !== null) {
                window.clearTimeout(task.timer);
                task.timer = null;
            }
        }
        this.tasks = [];
    }

    pause() {
        if (this.paused) return;
        this.paused = true;
        this.pausedAt = this.now();
        for (const task of this.tasks) {
            if (task.armed && task.timer !== null) {
                window.clearTimeout(task.timer);
                task.timer = null;
                task.armed = false;
                task.remaining = Math.max(
                    0,
                    task.remaining - (this.pausedAt - task.startedAt),
                );
            }
        }
    }

    resume() {
        if (!this.paused) return;
        this.paused = false;
        for (const task of this.tasks) {
            this._arm(task);
        }
    }

    isPaused() {
        return this.paused;
    }
}

/**
 * Keyboard controls for enemy-turn / special-timeline animations.
 * E / Enter / Escape skips the sequence, W / Space pauses and resumes.
 */
class AnimationControls {
    constructor(system) {
        this.system = system;
        this.active = false;
        this.handler = (event) => this._onKeyDown(event);
    }

    activate() {
        if (this.active) return;
        this.active = true;
        document.addEventListener('keydown', this.handler, true);
    }

    deactivate() {
        if (!this.active) return;
        this.active = false;
        document.removeEventListener('keydown', this.handler, true);
    }

    _onKeyDown(event) {
        if (!this.active) return;
        if (event.repeat) return;
        if (this._isTextControl(event.target)) return;
        const key = event.key;
        if (key === 'e' || key === 'E' || key === 'Enter' || key === 'Escape') {
            event.preventDefault();
            this.system.skipAnimations();
            return;
        }
        if (key === 'w' || key === 'W' || key === ' ' || key === 'Space' || key === 'Spacebar') {
            event.preventDefault();
            this.system.togglePause();
        }
    }

    _isTextControl(target) {
        return Boolean(
            target &&
            typeof target.closest === 'function' &&
            target.closest('input, textarea, select, [contenteditable]')
        );
    }
}

class LoadingEndTurnGuard {
    constructor() {
        this.active = false;
        this.keydownHandler = (event) => this._onKeyDown(event);
        this.keyupHandler = (event) => this._onKeyUp(event);
    }

    activate() {
        if (this.active) return;
        this.active = true;
        document.addEventListener('keydown', this.keydownHandler, true);
        document.addEventListener('keyup', this.keyupHandler, true);
    }

    deactivate() {
        if (!this.active) return;
        this.active = false;
        document.removeEventListener('keydown', this.keydownHandler, true);
        document.removeEventListener('keyup', this.keyupHandler, true);
    }

    _isActivationKey(event) {
        return (
            event.key === 'Enter' ||
            event.key === ' ' ||
            event.key === 'Space' ||
            event.key === 'Spacebar'
        );
    }

    _onKeyDown(event) {
        if (!this.active) return;
        if (event.repeat) return;
        if (!this._isActivationKey(event)) return;
        if (!this._isEndTurnEvent(event)) return;
        event.preventDefault();
    }

    _onKeyUp(event) {
        if (!this.active) return;
        if (!this._isActivationKey(event)) return;
        if (!this._isEndTurnEvent(event)) return;
        event.preventDefault();
    }

    _isEndTurnEvent(event) {
        return [event.target, document.activeElement].some((candidate) =>
            Boolean(
                candidate &&
                typeof candidate.closest === 'function' &&
                candidate.closest('.playerScreen .end-turn')
            )
        );
    }
}

class loadingAnimationsSystem {
    constructor() {
        this._scheduler = new PausableTimeout();
        this._controls = new AnimationControls(this);
        this._endTurnGuard = new LoadingEndTurnGuard();
        this._reloadStarted = false;
        this._skipped = false;
        this._nextUrl = null;
        this._boardPath = null;
        this.init();
    }

    init() {
        this.Animate();
    }

    /**
     * Skip the whole enemy-turn/timeline sequence and reload immediately.
     */
    skipAnimations() {
        if (this._skipped) return;
        this._skipped = true;
        this._scheduler.cancelAll();
        this._controls.deactivate();
        this._hidePauseIndicator();
        document
            .querySelectorAll('.timeline-banner, .enemyTurnMarker')
            .forEach((element) => element.remove());
        this._reloadToBoard();
    }

    /**
     * Pause/resume the animation sequence. W / Space toggles.
     */
    togglePause() {
        if (this._scheduler.isPaused()) {
            this._scheduler.resume();
            this._hidePauseIndicator();
        } else {
            this._scheduler.pause();
            this._showPauseIndicator();
        }
    }

    _showPauseIndicator() {
        let indicator = document.getElementById('animationPauseIndicator');
        if (!indicator) {
            indicator = document.createElement('div');
            indicator.id = 'animationPauseIndicator';
            indicator.className = 'pauseIndicator';
            indicator.textContent = 'Paused — W / Space: continue · E / Enter / Escape: skip';
            document.body.appendChild(indicator);
        }
        indicator.classList.add('visible');
    }

    _hidePauseIndicator() {
        document
            .querySelectorAll('.pauseIndicator')
            .forEach((element) => element.remove());
    }

    _reloadToBoard() {
        if (this._reloadStarted) return;
        this._reloadStarted = true;
        const fallbackPath = this._boardPath
            ? this._boardPath()
            : window.location.pathname;
        window.location.href = this._nextUrl || fallbackPath;
    }

    Animate(classSelector = 'loading', delay = 500) {
        const animationsElements = Array.from(document.getElementsByClassName(classSelector));
        const phase = document.getElementById('turnPhase')?.dataset.phase ?? '';
        const nextUrl = document.getElementById('boardNext')?.dataset.nextUrl ?? '';
        const moveDuration = Math.max(0.2, Math.min(1.2, delay / 1000));
        const perElementWindow = delay / 2;
        const markerWindow = delay / 3;
        const maxWindow = delay * 5;

        // Check for timeline steps (special draw sequence)
        const timelineElement = document.getElementById('timelineSteps');
        const timeline = timelineElement ? JSON.parse(timelineElement.textContent) : null;

        const schedule = (callback, waitMs) => this._scheduler.schedule(callback, waitMs);

        /**
         * Deck->hand and other player-side flights must be measured and
         * started AFTER the page's scroll position has settled. Browsers
         * restore the previous page's scroll offset shortly after
         * DOMContentLoaded (around the load event) — measuring the flight
         * before that would leave it playing out of view. `run` executes
         * once, at whichever comes first: the load event or a short
         * fallback timer (so a hanging subresource can't stall the
         * sequence indefinitely). The deck/hand area is scrolled into view
         * right before the flights are measured.
         */
        const startFlights = (run) => {
            let started = false;
            const begin = () => {
                if (started) return;
                started = true;
                const deckHand = document.querySelector('.playerScreen .deckHand');
                if (deckHand) {
                    deckHand.scrollIntoView({ block: 'end' });
                }
                run();
            };
            if (document.readyState === 'complete') {
                begin();
            } else {
                window.addEventListener('load', begin, { once: true });
                schedule(begin, 150);
            }
        };

        const animateElement = (element) => {
            element.classList.add('animating');
            const lane  = element.getAttribute('data-source-lane');
            const ordinal = element.getAttribute('data-source-ordinal');
            if (!element.closest('.enemyBoard')) {
                if (parseInt(lane, 10) < 0) window.gameSounds?.play('draw');
                else if (lane === '0') window.gameSounds?.play('play');
            }
            if (lane != null && ordinal != null && lane != "" && ordinal != ""){
                const duplicate = duplicateCard(element, parseInt(lane), parseInt(ordinal));
                if (duplicate) {
                    duplicate.style.setProperty('--move-duration', `${moveDuration}s`);
                    let revealed = false;
                    const revealElement = () => {
                        if (revealed) {
                            return;
                        }
                        revealed = true;
                        duplicate.remove();
                        element.classList.remove('loading');
                    };
                    duplicate.addEventListener('transitionend', revealElement, { once: true });
                    schedule(revealElement, moveDuration * 1000 + 100);
                    requestAnimationFrame(() => {
                        duplicate.classList.add('to-original');
                    });
                    return;
                }
            }
            element.classList.remove('loading');
        };

        const playerElements = animationsElements.filter((element) => element.closest('.enemyBoard') == null);
        const enemyElements = animationsElements.filter((element) => element.closest('.enemyBoard') != null);

        const boardPath = () => {
            const path = window.location.pathname;
            let shortPath = path.substring(0, path.lastIndexOf('action'));
            if (!shortPath ) {
                shortPath = path;
            }
            return shortPath;
        };
        this._boardPath = boardPath;
        this._nextUrl = nextUrl;
        if (!phase && animationsElements.length === 0) {
            this.restoreDrawFocus(boardPath());
        }

        const reloadToBoard = () => this._reloadToBoard();

        // Skip/pause controls only make sense while enemy-turn or special
        // timeline animations are playing.
        if (phase === 'enemy' || (timeline && timeline.length > 0)) {
            this._controls.activate();
        }

        if (phase === 'playerMoves' || phase === 'enemy' || (timeline && timeline.length > 0)) {
            this._endTurnGuard.activate();
        } else {
            this._endTurnGuard.deactivate();
        }

        if (phase === 'player') {
            turnMarker(delay, 'Your turn', this._scheduler);
            animationsElements.forEach((element) => element.classList.remove('loading'));
            if (animationsElements.length > 0) {
                const deckHand = document.querySelector('.playerScreen .deckHand');
                if (deckHand) {
                    deckHand.scrollIntoView({ block: 'end' });
                }
                const endTurnBtn = document.querySelector(
                    '.playerScreen .deckHand .end-turn'
                );
                if (endTurnBtn && typeof endTurnBtn.focus === 'function') {
                    requestAnimationFrame(() => {
                        endTurnBtn.focus({ preventScroll: true });
                    });
                }
            }
            return;
        }

        if (phase === 'playerMoves') {
            const playerWindow = playerElements.length * perElementWindow;
            // Let every flight finish (plus a reveal margin) before moving on.
            const playerFinished = playerElements.length > 0 ? moveDuration * 1000 + 150 : 0;
            const runPlayerMoves = () => {
                playerElements.forEach(animateElement);
                if (timeline && timeline.length > 0) {
                    // Play timeline after draw animations finish
                    schedule(() => {
                        this.playTimeline(timeline, delay, nextUrl, boardPath);
                    }, Math.max(playerWindow, playerFinished) + 200);
                } else {
                    const reloadWindow = Math.max(
                        Math.min(Math.max(playerWindow, delay / 2), maxWindow),
                        playerFinished,
                    );
                    schedule(reloadToBoard, reloadWindow);
                }
            };
            if (playerElements.length > 0) {
                startFlights(runPlayerMoves);
            } else if (timeline && timeline.length > 0) {
                schedule(() => {
                    this.playTimeline(timeline, delay, nextUrl, boardPath);
                }, 200);
            } else {
                schedule(reloadToBoard, delay / 2);
            }
            return;
        }

        if (phase === 'enemy') {
            window.gameSounds?.play('end-turn');
            document
                .querySelector('.playerScreen .deckHand .end-turn')
                ?.addEventListener('click', (event) => {
                    event.preventDefault();
                    this.skipAnimations();
                });
            focusEnemySide();
            playerElements.forEach(animateElement);
            let cursor = playerElements.length * perElementWindow;
            let lastFinish = cursor;
            const enemyBoards = Array.from(document.querySelectorAll('.enemyBoard'));
            if (enemyBoards.length > 0) {
                cursor += 300;
            }
            enemyBoards.forEach((board) => {
                const boardElements = enemyElements.filter((element) => element.closest('.enemyBoard') === board);
                const name = (board.querySelector('h2')?.textContent || 'Enemy').trim();
                const movesWindow = boardElements.length > 0
                    ? Math.max(boardElements.length * perElementWindow, moveDuration * 1000)
                    : 0;
                const boardWindow = markerWindow + Math.max(movesWindow, delay / 2);
                schedule(() => {
                    turnMarker(boardWindow - 300, `${possessive(name)} turn`, this._scheduler);
                }, cursor);
                if (boardElements.length > 0) {
                    schedule(() => {
                        boardElements.forEach(animateElement);
                    }, cursor + markerWindow);
                    lastFinish = Math.max(lastFinish, cursor + markerWindow + moveDuration * 1000 + 150);
                }
                cursor += boardWindow;
            });
            const reloadWindow = Math.max(Math.min(cursor, maxWindow), lastFinish);
            if (timeline && timeline.length > 0) {
                // Play timeline after enemy animations finish
                schedule(() => {
                    this.playTimeline(timeline, delay, nextUrl, boardPath);
                }, reloadWindow + 200);
            } else {
                schedule(reloadToBoard, reloadWindow);
            }
            return;
        }

        if (animationsElements.length > 0) {
            const playerWindow = playerElements.length * perElementWindow;
            // The deck->hand / hand->lane flights run concurrently and each
            // takes moveDuration; the reload must wait for them to finish or
            // the animation is cut off mid-flight.
            const playerFinished = playerElements.length > 0 ? moveDuration * 1000 + 150 : 0;
            const enemyWindow = enemyElements.length * perElementWindow;
            const enemyMarkerWindow = enemyElements.length > 0 ? markerWindow : 0;
            const enemyStart = playerWindow + enemyMarkerWindow;
            const enemyFinished = enemyElements.length > 0 ? enemyStart + moveDuration * 1000 : 0;
            const reloadWindow = Math.max(
                Math.min(enemyStart + enemyWindow, maxWindow),
                enemyFinished,
                playerFinished,
            );

            const runFlights = () => {
                playerElements.forEach(animateElement);
                if (enemyElements.length > 0) {
                    schedule(() => {
                        turnMarker(reloadWindow - playerWindow - 300, 'Enemy turn', this._scheduler);
                    }, playerWindow);
                    schedule(() => {
                        enemyElements.forEach(animateElement);
                    }, enemyStart);
                }
                schedule(reloadToBoard, reloadWindow);
            };
            if (playerElements.length > 0) {
                startFlights(runFlights);
            } else {
                runFlights();
            }
        } else if (nextUrl && nextUrl !== boardPath()) {
            schedule(() => {
                window.location.href = nextUrl;
            }, delay / 2);
        } else {
            console.log(`No elements found with '${classSelector}' class.`);
        }
    }

    restoreDrawFocus(currentBoardPath) {
        if (!this._consumeDrawFocusReturn(currentBoardPath)) return;
        const drawButton = this._drawButtonForPlayer();
        if (!drawButton) return;
        requestAnimationFrame(() => {
            drawButton.focus({ preventScroll: true });
        });
    }

    _consumeDrawFocusReturn(currentBoardPath) {
        let rememberedPath = null;
        try {
            rememberedPath = sessionStorage.getItem(DRAW_FOCUS_RETURN_KEY);
            sessionStorage.removeItem(DRAW_FOCUS_RETURN_KEY);
        } catch {
            return false;
        }
        return rememberedPath === currentBoardPath;
    }

    _drawButtonForPlayer() {
        const deck = document.querySelector('.playerBoard .deck-stack .active-deck');
        const drawButton = deck ? deck.querySelector('button.draw') : null;
        if (!drawButton || drawButton.disabled || drawButton.closest('.blocked')) return null;
        return drawButton;
    }

    /**
     * Play a timeline of steps sequentially.
     * Each step waits for the previous step's animations to finish.
     */
    playTimeline(timeline, delay, nextUrl, boardPath) {
        if (!timeline || timeline.length === 0) {
            window.location.href = nextUrl || (boardPath ? boardPath() : '/');
            return;
        }

        // Fixed total budget for the whole sequence
        const totalBudget = delay * 5; // ~6 seconds
        const stepBudget = totalBudget / Math.max(timeline.length, 1);
        let cursor = 0;

        timeline.forEach((step, index) => {
            const stepDuration = this._computeStepDuration(step, stepBudget);
            this._scheduler.schedule(() => {
                this._playStep(step, stepDuration, delay);
            }, cursor);
            cursor += stepDuration;
        });

        // After all steps complete, reload to nextUrl
        this._scheduler.schedule(() => {
            this._reloadToBoard();
        }, cursor + 500);
    }

    _computeStepDuration(step, budget) {
        switch (step.kind) {
            case 'special-trigger':
                return Math.max(2000, budget * 1.5); // Banner needs time to read
            case 'card-effect':
                return Math.max(800, budget);
            case 'participant-effect':
                return Math.max(1500, budget * 1.2);
            case 'shuffle-back': {
                const cardCount = (step.affectedCards || []).length;
                if (cardCount === 0) return 200;
                if (cardCount <= 3) return 1500;
                if (cardCount <= 8) return 2000;
                return 2500; // Compress per-card stagger for large counts
            }
            default:
                return budget;
        }
    }

    _playStep(step, duration, delay) {
        switch (step.kind) {
            case 'special-trigger':
                this._playTriggerStep(step, duration);
                break;
            case 'card-effect':
                this._playCardEffectStep(step, duration, delay);
                break;
            case 'participant-effect':
                this._playParticipantEffectStep(step, duration);
                break;
            case 'shuffle-back':
                this._playShuffleBack(step, duration);
                break;
        }
    }

    _playTriggerStep(step, duration) {
        // Show banner
        if (step.banner) {
            showBanner(step.banner, duration, 'special', this._scheduler);
        }
        // Highlight the lane of the winning stat
        if (step.lane != null) {
            this._highlightLane(step.participantId, step.lane, duration, true);
        }
    }

    _playCardEffectStep(step, duration, delay) {
        const cards = step.affectedCards || [];
        if (cards.length === 0) return;

        const staggerTotal = Math.min(duration * 0.8, duration - 200);
        const perCardStagger = Math.max(50, staggerTotal / Math.max(cards.length, 1));
        const cardDuration = Math.min(600, Math.max(200, staggerTotal / 2));

        // Highlight destination lane
        if (step.lane != null) {
            this._highlightLane(step.participantId, step.lane, duration, false);
        }

        cards.forEach((card, index) => {
            this._scheduler.schedule(() => {
                this._animateCardEffect(card, cardDuration, delay);
            }, index * perCardStagger);
        });
    }

    _animateCardEffect(cardInfo, cardDuration, delay) {
        // Find the card element by data-card-id
        const selector = `[data-card-id="${cardInfo.cardId}"]`;
        const element = document.querySelector(selector);
        if (!element) return;

        // Determine if this is a trust-only effect (no lane change, just the
        // flight into the lane's trusted row)
        if (cardInfo.trust && cardInfo.sourceLane === cardInfo.destinationLane) {
            this._flyTrustedCard(element, cardInfo, cardDuration);
            return;
        }

        // Use duplicateCard for flight animations
        const sourceLane = cardInfo.sourceLane;
        const sourceOrdinal = cardInfo.sourceOrdinal;
        // A play that moves the card onto a lane puts the real element at its
        // destination slot first, hidden, so the flight lands on the card in
        // the lane where it stays until the shuffle-back wave takes it.
        this._placeCardAtDestinationLane(element, cardInfo);
        // Create duplicate flying from source to the element's current position
        const duplicate = duplicateCard(element, sourceLane, sourceOrdinal);
        if (duplicate) {
            const moveDuration = Math.min(1.0, cardDuration / 1000);
            duplicate.style.setProperty('--move-duration', `${moveDuration}s`);
            if (cardInfo.flipFaceUp) {
                duplicate.classList.add('flipFaceUp');
            }
            let revealed = false;
            const onReveal = () => {
                if (revealed) return;
                revealed = true;
                duplicate.remove();
                element.classList.remove('loading');
                if (cardInfo.trust) {
                    element.classList.add('trust-glow');
                    this._scheduler.schedule(() => element.classList.remove('trust-glow'), 1500);
                }
            };
            duplicate.addEventListener('transitionend', onReveal, { once: true });
            this._scheduler.schedule(onReveal, moveDuration * 1000 + 100);
            requestAnimationFrame(() => {
                duplicate.classList.add('to-original');
            });
        }
    }

    _placeCardAtDestinationLane(element, cardInfo) {
        const laneNames = {1: 'Intelligence', 2: 'Speed', 3: 'Visciousness', 4: 'Resolve'};
        const destinationLane = Number.parseInt(cardInfo.destinationLane, 10);
        if (!laneNames[destinationLane] || destinationLane === Number.parseInt(cardInfo.sourceLane, 10)) {
            return;
        }
        const enemyBoard = element.closest('.enemyBoard');
        const laneElement = enemyBoard
            ? enemyBoard.querySelector(`.lane.${laneNames[destinationLane]}`)
            : document.querySelector(`.playerScreen .playerBoard .lane.${laneNames[destinationLane]}`);
        const laneRow = laneElement ? findCardRowForOrdinal(laneElement, cardInfo.destinationOrdinal, 5) : null;
        if (!laneRow) return;
        element.classList.add('loading');
        const insertIndex = Math.min(
            Math.max(0, Number.parseInt(cardInfo.destinationOrdinal, 10) - 1),
            laneRow.children.length,
        );
        laneRow.insertBefore(element, laneRow.children[insertIndex] ?? null);
    }

    _flyTrustedCard(element, cardInfo, cardDuration) {
        // The board renders the newly trusted card on its untrusted lane
        // slot; move the real card, hidden, into its lane's trusted row
        // and fly an upright clone from the old slot onto it, so the card
        // visibly travels into the trusted row and lands rotated into the
        // sideways trusted presentation.
        this._placeCardAtTrustedRow(element, cardInfo);
        const duplicate = duplicateCard(element, cardInfo.sourceLane, cardInfo.sourceOrdinal, true);
        if (!duplicate) {
            element.classList.remove('loading');
            element.classList.add('trust-glow');
            this._scheduler.schedule(() => element.classList.remove('trust-glow'), 1500);
            return;
        }
        const moveDuration = Math.min(1.0, cardDuration / 1000);
        const targetRect = element.getBoundingClientRect();
        const sourceRect = duplicate.getBoundingClientRect();
        duplicate.style.setProperty('--move-duration', `${moveDuration}s`);
        duplicate.style.setProperty('--move-x', `${targetRect.left + targetRect.width / 2 - sourceRect.left - sourceRect.width / 2}px`);
        duplicate.style.setProperty('--move-y', `${targetRect.top + targetRect.height / 2 - sourceRect.top - sourceRect.height / 2}px`);
        duplicate.classList.add('trust-flight');
        let revealed = false;
        const onReveal = () => {
            if (revealed) return;
            revealed = true;
            duplicate.remove();
            element.classList.remove('loading');
            element.classList.add('trust-glow');
            this._scheduler.schedule(() => element.classList.remove('trust-glow'), 1500);
        };
        duplicate.addEventListener('transitionend', onReveal, { once: true });
        this._scheduler.schedule(onReveal, moveDuration * 1000 + 100);
        requestAnimationFrame(() => {
            duplicate.classList.add('to-original');
        });
    }

    _placeCardAtTrustedRow(element, cardInfo) {
        const laneNames = {1: 'Intelligence', 2: 'Speed', 3: 'Visciousness', 4: 'Resolve'};
        const laneNumber = Number.parseInt(cardInfo.destinationLane, 10);
        const laneName = laneNames[laneNumber];
        if (!laneName) return;
        const enemyBoard = element.closest('.enemyBoard');
        const laneElement = enemyBoard
            ? enemyBoard.querySelector(`.lane.${laneName}`)
            : document.querySelector(`.playerScreen .playerBoard .lane.${laneName}`);
        const trustedRow = laneElement
            ? laneElement.querySelector(':scope > ul.cardRow[title="trustedCards"]')
            : null;
        if (!trustedRow) return;
        element.classList.add('loading', 'trustedCard');
        const insertIndex = Math.min(
            Math.max(0, Number.parseInt(cardInfo.destinationOrdinal, 10) - 1),
            trustedRow.children.length,
        );
        trustedRow.insertBefore(element, trustedRow.children[insertIndex] ?? null);
    }

    _playParticipantEffectStep(step, duration) {
        // Show outcome banner
        if (step.banner) {
            const variant = step.defeatedParticipantId ? 'defeat' : 'flee';
            showBanner(step.banner, duration, variant, this._scheduler);
        }
        // Dim the affected board
        if (step.defeatedParticipantId) {
            this._dimBoard(step.defeatedParticipantId);
        }
        if (step.fledParticipantId) {
            this._dimBoard(step.fledParticipantId);
        }
    }

    _playShuffleBack(step, duration) {
        window.gameSounds?.play('shuffle');
        const cards = step.affectedCards || [];
        if (cards.length === 0) {
            // No cards to shuffle — just a brief deck wiggle
            this._wiggleDeck(step.participantId);
            return;
        }

        const staggerTotal = Math.min(duration * 0.8, duration - 500); // leave 500ms for wiggle
        const perCardStagger = Math.max(50, staggerTotal / Math.max(cards.length, 1));
        const cardDuration = Math.min(800, Math.max(200, staggerTotal / 2));
        let completedCount = 0;

        cards.forEach((card, index) => {
            this._scheduler.schedule(() => {
                this._flyCardToDeck(card, step.participantId, cardDuration, () => {
                    completedCount++;
                    // Wiggle the deck after all cards arrive
                    if (completedCount >= cards.length) {
                        this._wiggleDeck(step.participantId);
                    }
                });
            }, index * perCardStagger);
        });
    }

    _makeCardClone() {
        const li = document.createElement('li');
        li.className = 'cardContainer faceDown duplicate-deck-flight';
        const div = document.createElement('div');
        div.className = 'card back smallCard';
        li.appendChild(div);
        return li;
    }

    _positionCloneAtSource(cardInfo, participantId) {
        const board = this._boardForParticipant(participantId);
        if (!board) return null;

        const lane = Number.parseInt(cardInfo.sourceLane, 10);
        const ordinal = Number.parseInt(cardInfo.sourceOrdinal, 10) || 0;

        // Find the source container (hand or lane cardRow)
        let sourceContainer = null;
        let handSource = null;
        const laneNames = {1: 'Intelligence', 2: 'Speed', 3: 'Visciousness', 4: 'Resolve'};

        if (lane === 0) {
            handSource = handSourceForOrdinal(board, ordinal);
            sourceContainer = handSource?.container ?? null;
        } else if (lane > 0 && lane <= 4) {
            // A lane — find the correct cardRow by ordinal
            const laneEl = board.querySelector(`.lane.${laneNames[lane]}`);
            if (laneEl) {
                sourceContainer = findCardRowForOrdinal(laneEl, ordinal, 5);
            }
        }

        if (!sourceContainer) return null;

        // Create a card clone and add it at the ordinal position in the container
        const clone = this._makeCardClone();
        clone.classList.add('duplicate', 'shuffle-flying');
        if (lane === 0) {
            insertHandClone(handSource, clone);
        } else {
            const insertIndex = Math.min(Math.max(0, ordinal - 1), sourceContainer.children.length);
            const beforeEl = sourceContainer.children[insertIndex] ?? null;
            if (beforeEl) {
                sourceContainer.insertBefore(clone, beforeEl);
            } else {
                sourceContainer.appendChild(clone);
            }
        }

        const sourceRect = clone.getBoundingClientRect();
        return {element: clone, sourceRect};
    }

    _flyCardToDeck(cardInfo, participantId, duration, onComplete) {
        const board = this._boardForParticipant(participantId);
        if (!board) {
            if (onComplete) onComplete();
            return;
        }

        const deck = activeDeckForBoard(board);
        if (!deck) {
            if (onComplete) onComplete();
            return;
        }

        // Position a clone at the SOURCE location (lane or hand before shuffleBoard)
        const placed = this._positionCloneAtSource(cardInfo, participantId);
        if (!placed) {
            if (onComplete) onComplete();
            return;
        }

        const duplicate = placed.element;
        const elRect = placed.sourceRect;
        const deckRect = deck.getBoundingClientRect();

        // Immediately re-position as fixed so it doesn't affect layout during flight
        duplicate.style.position = 'fixed';
        duplicate.style.left = `${elRect.left}px`;
        duplicate.style.top = `${elRect.top}px`;
        duplicate.style.width = `${elRect.width}px`;
        duplicate.style.height = `${elRect.height}px`;
        duplicate.style.transition = `all ${duration}ms cubic-bezier(.2, .8, .2, 1)`;
        duplicate.style.pointerEvents = 'none';
        duplicate.style.zIndex = 1000;
        document.body.appendChild(duplicate);

        const sourceCard = document.querySelector(`[data-card-id="${cardInfo.cardId}"]`);
        if (sourceCard) {
            sourceCard.classList.add('loading');
        }

        // Animate to deck center at normal size, fading out
        requestAnimationFrame(() => {
            duplicate.style.left = `${deckRect.left + deckRect.width / 2 - elRect.width / 2}px`;
            duplicate.style.top = `${deckRect.top + deckRect.height / 2 - elRect.height / 2}px`;
            duplicate.style.transform = 'scale(0.8)';
            duplicate.style.opacity = '0.3';
        });

        this._scheduler.schedule(() => {
            duplicate.remove();
            if (onComplete) onComplete();
        }, duration + 50);
    }

    _boardForParticipant(participantId) {
        // Try player board first
        const playerBoard = document.querySelector('.playerBoard');
        if (playerBoard && playerBoard.dataset.participantId == participantId) {
            return playerBoard;
        }
        // Search enemy boards
        const boards = document.querySelectorAll('.enemyBoard');
        for (const board of boards) {
            if (board.dataset.participantId == participantId) {
                return board;
            }
        }
        return null;
    }

    _wiggleDeck(participantId) {
        const board = this._boardForParticipant(participantId);
        if (!board) return;
        const deck = activeDeckForBoard(board);
        if (!deck) return;
        deck.classList.add('deck-shuffle');
        this._scheduler.schedule(() => {
            deck.classList.remove('deck-shuffle');
        }, 600);
    }

    _highlightLane(participantId, laneNumber, duration, isTrigger) {
        const laneNames = {1: 'Intelligence', 2: 'Speed', 3: 'Visciousness', 4: 'Resolve'};
        const name = laneNames[laneNumber];
        if (!name) return;

        // Find the board for this participant
        const board = this._boardForParticipant(participantId);
        if (!board) return;

        const lane = board.querySelector(`.lane.${name}`);
        if (!lane) return;
        lane.classList.add('lane-highlight');

        // Also highlight revealed cards in this lane
        const revealedCards = lane.querySelectorAll('.cardContainer:not(.faceDown)');
        revealedCards.forEach(c => c.classList.add('card-highlight'));

        this._scheduler.schedule(() => {
            lane.classList.remove('lane-highlight');
            revealedCards.forEach(c => c.classList.remove('card-highlight'));
        }, duration);
    }

    _dimBoard(participantId) {
        // Dim the board of the given participant
        const board = this._boardForParticipant(participantId);
        if (board) {
            board.classList.add('board-dimmed');
        }
    }
}

function possessive(name) {
    const trimmed = name.trim();
    return /s$/i.test(trimmed) ? `${trimmed}'` : `${trimmed}'s`;
}

function showBanner(text, holdMs = 2000, variant = 'special', scheduler = null) {
    const timer = scheduler ? (fn, ms) => scheduler.schedule(fn, ms) : (fn, ms) => window.setTimeout(fn, ms);
    const banner = document.createElement('div');
    banner.className = `timeline-banner banner-${variant}`;
    banner.textContent = text;
    Object.assign(banner.style, {
        position: 'fixed',
        top: '30%',
        left: '50%',
        transform: 'translate(-50%, -50%)',
        padding: '0.75em 2em',
        fontSize: '1.5rem',
        fontWeight: 'bold',
        color: '#fff',
        borderRadius: '0.5em',
        border: '3px solid',
        boxShadow: '0 0 1.5em rgba(0, 0, 0, 0.7)',
        zIndex: 1000,
        pointerEvents: 'none',
        opacity: '0',
        transition: 'opacity 0.3s ease-in-out',
        textAlign: 'center',
        maxWidth: '80%',
    });

    // Variant styling
    if (variant === 'special') {
        banner.style.borderColor = 'gold';
        banner.style.background = 'linear-gradient(135deg, #2a1a00, #4a3000)';
    } else if (variant === 'defeat') {
        banner.style.borderColor = '#ff4444';
        banner.style.background = 'linear-gradient(135deg, #2a0000, #4a0000)';
    } else if (variant === 'flee') {
        banner.style.borderColor = '#888';
        banner.style.background = 'linear-gradient(135deg, #1a1a2a, #2a2a3a)';
    }

    document.body.appendChild(banner);
    requestAnimationFrame(() => {
        banner.style.opacity = '1';
    });
    timer(() => {
        banner.style.opacity = '0';
        timer(() => banner.remove(), 300);
    }, Math.max(holdMs, 0));
    return banner;
}

function turnMarker(holdMs = 1200, text = 'Enemy turn', scheduler = null) {
    const timer = scheduler ? (fn, ms) => scheduler.schedule(fn, ms) : (fn, ms) => window.setTimeout(fn, ms);
    const marker = document.createElement('div');
    marker.className = 'enemyTurnMarker';
    marker.textContent = text;
    Object.assign(marker.style, {
        position: 'fixed',
        top: '35%',
        left: '50%',
        transform: 'translate(-50%, -50%)',
        padding: '0.5em 1.5em',
        fontSize: '2rem',
        fontWeight: 'bold',
        color: '#fff',
        background: 'rgba(20, 20, 30, 0.8)',
        border: '2px solid rgba(255, 255, 255, 0.6)',
        borderRadius: '0.5em',
        boxShadow: '0 0 1em rgba(0, 0, 0, 0.6)',
        zIndex: 1000,
        pointerEvents: 'none',
        opacity: '0',
        transition: 'opacity 0.3s ease-in-out',
    });
    document.body.appendChild(marker);
    requestAnimationFrame(() => {
        marker.style.opacity = '1';
    });
    timer(() => {
        marker.style.opacity = '0';
        timer(() => marker.remove(), 300);
    }, Math.max(holdMs, 0));
    return marker;
}

function focusEnemySide() {
    const playerScreen = document.querySelector('.playerScreen');
    if (playerScreen) {
        playerScreen.classList.add('enemyTurnFocus');
    }
    window.scrollTo({ top: 0, behavior: 'smooth' });
}

function activeDeckForBoard(board) {
    if (!board) return null;
    return board.querySelector('.deck-stack .active-deck');
}

function findCardRowForOrdinal(laneElement, ordinal, cardsPerRow) {
    const rows = laneElement.querySelectorAll(':scope > ul.cardRow[title="cards"]');
    if (rows.length === 0) return null;
    if (rows.length === 1) return rows[0];
    const storedCardsPerRow = parseInt(rows[0].dataset.cardsPerRow, 10);
    const cpr = (Number.isFinite(storedCardsPerRow) && storedCardsPerRow > 0)
        ? storedCardsPerRow
        : (cardsPerRow || 5);
    const rowIndex = Math.min(Math.max(0, Math.floor((ordinal - 1) / cpr)), rows.length - 1);
    return rows[rowIndex];
}

const HAND_FAN_SIZE = 9;

function handContainersForBoard(board) {
    if (!board) return [];

    const isPlayerBoard = board.classList.contains('playerBoard');
    const root = isPlayerBoard ? document : board;
    const selector = isPlayerBoard
        ? '.playerScreen .deckHand .hand-fan'
        : '.enemyDeckHand .hand-fan';
    const fans = Array.from(root.querySelectorAll(selector));
    if (fans.length > 0) {
        return fans.sort(
            (left, right) => (parseInt(left.dataset.fanIndex, 10) || 0)
                - (parseInt(right.dataset.fanIndex, 10) || 0)
        );
    }

    const fallbackSelector = isPlayerBoard
        ? '.playerScreen .deckHand .hand'
        : '.enemyDeckHand .hand';
    return Array.from(root.querySelectorAll(fallbackSelector));
}

function handSourceForOrdinal(board, ordinal) {
    const containers = handContainersForBoard(board);
    if (containers.length === 0) return null;

    const numericOrdinal = parseInt(ordinal, 10);
    const normalizedOrdinal = Number.isFinite(numericOrdinal) && numericOrdinal > 0
        ? numericOrdinal
        : 1;
    const requestedFanIndex = Math.floor((normalizedOrdinal - 1) / HAND_FAN_SIZE);
    const hasRequestedFan = requestedFanIndex < containers.length;
    const container = containers[Math.min(requestedFanIndex, containers.length - 1)];
    const cardCount = container.querySelectorAll(':scope > li.cardContainer').length;
    const cardIndex = hasRequestedFan
        ? (normalizedOrdinal - 1) % HAND_FAN_SIZE
        : cardCount;

    return {container, cardIndex};
}

function insertHandClone(source, clone) {
    if (!source?.container || !clone) return;

    const cards = Array.from(
        source.container.querySelectorAll(':scope > li.cardContainer')
    );
    const beforeCard = cards[source.cardIndex] || null;
    const placeholder = Array.from(source.container.children)
        .find(child => !child.matches('.cardContainer')) || null;
    const beforeElement = beforeCard || placeholder;
    if (beforeElement) {
        source.container.insertBefore(clone, beforeElement);
    } else {
        source.container.appendChild(clone);
    }
}

function duplicateCard(element, lane, ordinal, keepFaceUp = false)
{
    let laneElement  = null;
    const enemyBoard = element.closest('.enemyBoard');
    const sourceLane = Number.parseInt(lane, 10);
    const cardsPerRow = 5; // Fallback when LaneCardStacking has not stored cards-per-row
    const duplicate = element.cloneNode(true);
    duplicate.classList.add('duplicate');
    if (sourceLane < 0) {
        const deckElement = activeDeckForBoard(enemyBoard ?? document.querySelector('.playerBoard'));
        if (!deckElement) return null;
        duplicate.classList.add('duplicate-deck-flight');
        if (!enemyBoard) {
            duplicate.classList.add('faceDown');
            const innerCard = duplicate.querySelector('.card');
            if (innerCard) {
                innerCard.classList.add('back');
                innerCard.replaceChildren();
            }
        }
        const topStackCard = deckElement.querySelector('li:last-of-type');
        const stackRect = (topStackCard?.querySelector('.card') ?? topStackCard ?? deckElement).getBoundingClientRect();
        duplicate.style.position = 'fixed';
        duplicate.style.left = `${stackRect.left}px`;
        duplicate.style.top = `${stackRect.top}px`;
        duplicate.style.width = `${stackRect.width}px`;
        duplicate.style.height = `${stackRect.height}px`;
        (element.closest('.playingCards') ?? document.body).appendChild(duplicate);
        const originalRect = element.getBoundingClientRect();
        const duplicateRect = duplicate.getBoundingClientRect();
        duplicate.style.setProperty('--move-x', `${originalRect.left - duplicateRect.left}px`);
        duplicate.style.setProperty('--move-y', `${originalRect.top - duplicateRect.top}px`);
        return duplicate;
    }
    if (enemyBoard) {
        const enemyLaneNames = {1: 'Intelligence', 2: 'Speed', 3: 'Visciousness', 4: 'Resolve'};
        if (sourceLane === 0) {
            const handSource = handSourceForOrdinal(enemyBoard, ordinal);
            if (handSource) insertHandClone(handSource, duplicate);
        } else if (enemyLaneNames[sourceLane]) {
            const enemyLane = enemyBoard.querySelector(`.lane.${enemyLaneNames[sourceLane]}`);
            if (enemyLane) {
                laneElement = findCardRowForOrdinal(enemyLane, ordinal, cardsPerRow);
            }
        }
    } else {
        const playerBoard = document.querySelector('.playerBoard');
        switch (sourceLane) {
            case 0: {
                const handSource = handSourceForOrdinal(playerBoard, ordinal);
                if (handSource) insertHandClone(handSource, duplicate);
                break;
            }
            case 1:
                laneElement = findCardRowForOrdinal(
                    document.querySelector('.playerScreen .playerBoard .lane.Intelligence'), ordinal, cardsPerRow);
                break;
            case 2:
                laneElement = findCardRowForOrdinal(
                    document.querySelector('.playerScreen .playerBoard .lane.Speed'), ordinal, cardsPerRow);
                break;
            case 3:
                laneElement = findCardRowForOrdinal(
                    document.querySelector('.playerScreen .playerBoard .lane.Visciousness'), ordinal, cardsPerRow);
                break;
            case 4:
                laneElement = findCardRowForOrdinal(
                    document.querySelector('.playerScreen .playerBoard .lane.Resolve'), ordinal, cardsPerRow);
                break;
        }
    }
    if (sourceLane === 0) {
        if (!duplicate.parentNode) return null;
        const originalRect = element.getBoundingClientRect();
        const duplicateRect = duplicate.getBoundingClientRect();
        duplicate.style.setProperty('--move-x', `${originalRect.left - duplicateRect.left}px`);
        duplicate.style.setProperty('--move-y', `${originalRect.top - duplicateRect.top}px`);
        return duplicate;
    }
    if (laneElement) {
        const insertIndex = Math.min(Math.max(0, ordinal - 1), laneElement.children.length);
        const beforeElement = laneElement.children[insertIndex] ?? null;

        if (beforeElement) {
            laneElement.insertBefore(duplicate, beforeElement);
        } else {
            laneElement.appendChild(duplicate);
        }
        if (keepFaceUp) {
            // A trust flight departs from a face-up lane card: the clone
            // keeps the card's upright face-up look at its source slot.
            return duplicate;
        }
        duplicate.classList.add('flipFaceUp');
        duplicate.classList.add('faceDown');
        const innerCard = duplicate.querySelector('.card');
        if (innerCard) {
            innerCard.classList.add('back');
            innerCard.replaceChildren();
        }
        return duplicate;
    }
    return null;
}

document.addEventListener('DOMContentLoaded', () => {
    window.loadingAnimations = new loadingAnimationsSystem();
});
