/**
 * Board sound effects. Each entry maps a board event to the sound files
 * under /static/sounds/ it picks from at random — put custom files in
 * there and list their paths to hear them. A file that fails to load is
 * warned about once and never retried this page; a browser that blocks
 * autoplay until a gesture stays silent. loadingAnimations.js fires the
 * events: draw, play, shuffle, end-turn.
 */
const SOUND_LIBRARY = {
    'draw': [
        'Cards/DrawCard1.mp3',
        'Cards/DrawCard2.mp3',
        'Cards/DrawCard3.mp3',
        'Cards/DrawCard4.mp3',
    ],
    'play': [
        'Cards/PlayCard1.mp3',
        'Cards/PlayCard2.mp3',
        'Cards/PlayCard3.mp3',
        'Cards/PlayCard4.mp3',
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
        audio.currentTime = 0;
        audio.play().catch(() => {});
    }
}

window.gameSounds = new GameSounds();
