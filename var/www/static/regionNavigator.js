class RegionNavigator {
    static handCardSelector =
        '.playerScreen .deckHand .hand-scroll ul.hand li.cardContainer, ' +
        '.playerScreen .deckHand ul.hand li.cardContainer';

    constructor({ system, control }) {
        this.system = system;
        this.control = control;
    }

    regionFor(element) {
        if (!element || typeof element.closest !== 'function') return null;
        if (element.closest(RegionNavigator.handCardSelector)) return 'hand';
        if (element.closest('.playerScreen .lanes .cardContainer')) return 'field';
        if (element.closest('.playerScreen .end-turn')) return 'end-turn';
        if (element.closest('.playerBoard .deck-stack .active-deck button.draw')) return 'draw';
        return null;
    }

    fieldCardForFocus(fromElement) {
        if (!fromElement || typeof fromElement.closest !== 'function') return null;
        return fromElement.closest('.playerScreen .lanes .cardContainer');
    }

    focusableFieldCards() {
        return Array.from(
            document.querySelectorAll(
                '.playerScreen .playerBoard .lanes .cardContainer[tabindex="0"]'
            )
        );
    }

    firstFieldCard() {
        const cards = this.focusableFieldCards().sort((a, b) => {
            const ra = a.getBoundingClientRect();
            const rb = b.getBoundingClientRect();
            if (ra.top !== rb.top) return ra.top - rb.top;
            return ra.left - rb.left;
        });
        return cards[0] || null;
    }

    nextFieldCard(fromElement, step) {
        const cards = this.focusableFieldCards().sort((a, b) => {
            const ra = a.getBoundingClientRect();
            const rb = b.getBoundingClientRect();
            if (ra.left !== rb.left) return ra.left - rb.left;
            return ra.top - rb.top;
        });
        const currentIndex = cards.indexOf(this.fieldCardForFocus(fromElement));
        if (currentIndex === -1) return null;
        return cards[currentIndex + step] ?? null;
    }

    handCardAt(slot) {
        const cards = this.control.orderableKeyboardCards();
        if (cards.length === 0) return null;
        const clamped = Math.max(1, Math.min(slot, cards.length));
        return cards[clamped - 1] || null;
    }

    handCardForFocus(fromElement) {
        if (!fromElement || typeof fromElement.closest !== 'function') return null;
        return fromElement.closest(RegionNavigator.handCardSelector);
    }

    nextHandCard(fromElement, step) {
        const orderableCards = this.control.orderableKeyboardCards();
        if (orderableCards.length === 0) return null;
        const currentIndex = orderableCards.indexOf(this.handCardForFocus(fromElement));
        const fallbackIndex = step > 0 ? 0 : orderableCards.length - 1;
        const nextIndex = currentIndex === -1 ? fallbackIndex : currentIndex + step;
        return orderableCards[nextIndex] ?? null;
    }

    handArrowAtBoundary(fromElement, step) {
        const orderableCards = this.control.orderableKeyboardCards();
        const currentIndex = orderableCards.indexOf(this.handCardForFocus(fromElement));
        if (currentIndex === -1) return false;
        return step < 0 ? currentIndex === 0 : currentIndex === orderableCards.length - 1;
    }

    handArrowExitButton(step) {
        return step < 0 ? this.drawButton() : this.endTurnButton();
    }

    focusableOrderableHandCards() {
        return this.control.orderableKeyboardCards().filter(
            card => card?.getAttribute?.('tabindex') === '0'
        );
    }

    firstFocusableOrderableHandCard() {
        return this.focusableOrderableHandCards()[0] || null;
    }

    lastFocusableOrderableHandCard() {
        const focusableCards = this.focusableOrderableHandCards();
        return focusableCards[focusableCards.length - 1] || null;
    }

    endTurnButton() {
        return this.system._findEndTurnControl()?.button || null;
    }

    drawButton() {
        return this.system._findDrawControl()?.button || null;
    }
}

window.RegionNavigator = RegionNavigator;
