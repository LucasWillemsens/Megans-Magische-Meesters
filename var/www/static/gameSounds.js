const SOUND_LIBRARY = {
    'draw': [
        'Cards/DrawCard2.mp3',
    ],
    'play': [
        'Cards/PlayCard2.mp3',
    ],
    'play-slide': [
        'Cards/DrawCard1.mp3',
        'Cards/DrawCard3.mp3',
        'Cards/DrawCard4.mp3',
        'Cards/SlideCardDrop.mp3',
    ],
    'trust': [
        'Cards/SlideCard1.mp3',
        'Cards/SlideCard2.mp3',
        'Cards/SlideCard3.mp3',
    ],
    'shuffle': [
        'Cards/ShuffleCards1.mp3',
        'Cards/ShuffleCards2.mp3',
        'Cards/ShuffleCards3.mp3',
        'Cards/ShuffleCards4.mp3',
        'Cards/ShuffleCards5.mp3',
    ],
    'end-turn': [
        'End turn/EndTurnPing1.mp3',
        'End turn/EndTurnPing2.mp3',
        'End turn/EndTurnPing3.mp3',
    ],
    'special-start': [
        'Leather/SlowdownWeird1.mp3',
        'Leather/SlowdownWeird2.mp3',
        'Leather/SlowdownWeird3.mp3',
        'Leather/SlowdownWeird4.mp3',
        'Leather/SlowdownWeird5.mp3',
    ],
    'board-card-hover': [
        'Knoppen/KnopjeDicht3.mp3',
        'Cards/PlayCard3.mp3',
    ],
    'hand-card-hover': [
        'Cards/DrawCard4.mp3',
    ],
    'card-click': [
        'Cards/PickCard1.mp3',
        'Cards/PickCard2.mp3',
        'Cards/PickCard3.mp3',
    ],
    'card-drop': [
        'Cards/PlayCard1.mp3',
        'Cards/PlayCard3.mp3',
    ],
    'button-hover': [
        'Knoppen/KnopjeDicht1.mp3',
        'Knoppen/KnopjeDicht2.mp3',
        'Knoppen/KnopjeDicht3.mp3',
    ],
    'button-click': [
        'Knoppen/Schakelaar1.mp3',
        'Knoppen/SchakelaarDicht1.mp3',
    ],
};

const SOUND_EVENT_OPTIONS = {
    'end-turn': {playbackRate: 1.5, volume: 0.3},
};

class GameSounds {
    constructor() {
        this.audioByPath = new Map();
        this.deadPaths = new Set();
    }

    play(eventName) {
        if (typeof Audio !== 'function') return;
        const paths = SOUND_LIBRARY[eventName];
        if (!paths || paths.length === 0) return;
        const path = paths[Math.floor(Math.random() * paths.length)];
        if (this.deadPaths.has(path)) return;
        let audio = this.audioByPath.get(path);
        if (!audio) {
            audio = new Audio(`/static/sounds/${encodeURI(path)}`);
            audio.addEventListener('error', () => {
                this.deadPaths.add(path);
                this.audioByPath.delete(path);
                console.warn(`Board sound missing or unreadable: sounds/${path}`);
            });
            this.audioByPath.set(path, audio);
        }
        const options = SOUND_EVENT_OPTIONS[eventName] ?? {};
        audio.playbackRate = options.playbackRate ?? 1;
        audio.volume = options.volume ?? 1;
        audio.currentTime = 0;
        audio.play().catch(() => {});
    }
}

class BoardSoundTriggers {
    constructor(sounds) {
        this.sounds = sounds;
    }

    start() {
        const playerScreen = document.querySelector('.playerScreen');
        if (!playerScreen) return false;
        window.cardHoverManager?.addHoverListener((hovered) => this.playCardHoverSound(hovered));
        playerScreen.addEventListener('mouseover', (event) => this.playButtonHoverSound(event));
        playerScreen.addEventListener('click', (event) => this.playClickSound(event));
        return true;
    }

    playCardHoverSound(hovered) {
        if (!hovered || typeof hovered.closest !== 'function') return;
        if (hovered.closest('.deckHand')) {
            this.sounds.play('hand-card-hover');
        } else if (hovered.closest('li.lane')) {
            this.sounds.play('board-card-hover');
        }
    }

    playButtonHoverSound(event) {
        const button = event.target?.closest?.('button');
        if (!button) return;
        if (event.relatedTarget && button.contains(event.relatedTarget)) return;
        if (button.disabled || button.closest('.blocked')) return;
        this.sounds.play('button-hover');
    }

    playClickSound(event) {
        const target = event.target;
        if (!target || typeof target.closest !== 'function') return;
        const button = target.closest('button');
        if (button) {
            if (!button.disabled && !button.closest('.blocked')) this.sounds.play('button-click');
            return;
        }
        const card = target.closest('.cardContainer');
        if (!card || card.classList.contains('loading') || card.classList.contains('duplicate')) return;
        if (card.closest('.blocked, .enemyBoard, .keyboard-preview, .cardZoomStage')) return;
        this.sounds.play('card-click');
    }
}

window.gameSounds = new GameSounds();

document.addEventListener('DOMContentLoaded', () => {
    new BoardSoundTriggers(window.gameSounds).start();
});
