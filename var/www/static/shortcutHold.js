class ShortcutHoldAction {
    static DEFAULT_DURATION_MS = 1000;

    constructor({duration = ShortcutHoldAction.DEFAULT_DURATION_MS, loadingClass = 'shortcut-hold-loading'} = {}) {
        this.duration = duration;
        this.loadingClass = loadingClass;
        this.timer = null;
        this.target = null;
        this.onComplete = null;
        this.completed = false;
        this.submitted = false;
        this.active = false;
        this.indicatorStates = [];
    }

    start(target, onComplete) {
        const targets = Array.isArray(target) ? [target.at(0)] : [target];
        const validTargets = [...new Set(targets)].filter((element) => {
            return element && typeof element.classList?.add === 'function';
        });
        if (
            validTargets.length === 0 ||
            this.active ||
            this.completed ||
            this.submitted
        ) return false;

        this.target = validTargets[0];
        this.onComplete = onComplete;
        this.completed = false;
        this.submitted = false;
        this.active = true;
        if (this.duration <= 0) {
            this._complete();
            return true;
        }
        this.indicatorStates = validTargets.map((element) => ({
            element,
            hadLoadingClass: element.classList.contains(this.loadingClass),
            previousAriaBusy: element.getAttribute('aria-busy'),
            previousDuration: element.style.getPropertyValue('--shortcut-hold-duration'),
            previousDurationPriority: element.style.getPropertyPriority('--shortcut-hold-duration'),
        }));
        this.indicatorStates.forEach((state) => {
            state.element.classList.add(this.loadingClass);
            state.element.setAttribute('aria-busy', 'true');
            state.element.style.setProperty('--shortcut-hold-duration', `${this.duration}ms`);
        });
        this.timer = window.setTimeout(() => this._complete(), this.duration);
        return true;
    }

    release() {
        if (this.active) {
            this.cancel();
            return true;
        }
        if (this.completed || this.submitted) {
            this._resetState();
            return true;
        }
        return false;
    }

    cancel() {
        if (!this.active && !this.target && this.timer === null) return false;
        this._clearTimer();
        this._clearIndicator();
        this._resetState();
        return true;
    }

    isActive() {
        return this.active;
    }

    isProtected() {
        return this.completed || this.submitted;
    }

    _complete() {
        if (!this.active || this.completed || this.submitted) return;
        this.completed = true;
        this.active = false;
        this._clearTimer();
        this._clearIndicator();
        this.submitted = true;
        const complete = this.onComplete;
        this.onComplete = null;
        if (complete) complete();
    }

    _clearTimer() {
        if (this.timer !== null) {
            window.clearTimeout(this.timer);
            this.timer = null;
        }
    }

    _clearIndicator() {
        this.indicatorStates.forEach((state) => {
            if (!state.hadLoadingClass) state.element.classList.remove(this.loadingClass);
            if (state.previousAriaBusy === null) {
                state.element.removeAttribute('aria-busy');
            } else {
                state.element.setAttribute('aria-busy', state.previousAriaBusy);
            }
            if (state.previousDuration === '') {
                state.element.style.removeProperty('--shortcut-hold-duration');
            } else {
                state.element.style.setProperty(
                    '--shortcut-hold-duration',
                    state.previousDuration,
                    state.previousDurationPriority,
                );
            }
        });
    }

    _resetState() {
        this.target = null;
        this.indicatorStates = [];
        this.onComplete = null;
        this.completed = false;
        this.submitted = false;
        this.active = false;
    }
}

window.ShortcutHoldAction = ShortcutHoldAction;
