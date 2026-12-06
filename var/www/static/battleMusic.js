const BATTLE_MUSIC_POSITION_KEY = 'mmmBattleMusicPosition';
const BATTLE_MUSIC_TRACKS = {
    regular: 'MMM battle.mp3',
    enemy: 'MMM battle enemy.mp3',
};

class BattleMusic {
    constructor() {
        this.regularTrack = this.loopingTrack(BATTLE_MUSIC_TRACKS.regular);
        this.enemyTrack = this.loopingTrack(BATTLE_MUSIC_TRACKS.enemy);
        this.activeTrack = null;
        this.lastSavedSecond = -1;
        this.interactionResume = null;
    }

    loopingTrack(fileName) {
        const track = new Audio(`/static/music/${encodeURI(fileName)}`);
        track.loop = true;
        track.addEventListener('timeupdate', () => this.savePosition(track.currentTime));
        return track;
    }

    start() {
        const enemyTurn = document.getElementById('turnPhase')?.dataset.phase === 'enemy';
        this.activeTrack = enemyTurn ? this.enemyTrack : this.regularTrack;
        const position = this.savedPosition();
        if (position > 0) {
            this.activeTrack.currentTime = position;
        }
        this.playActiveTrack();
    }

    playActiveTrack() {
        this.activeTrack.play().then(
            () => this.forgetInteractionResume(),
        ).catch(
            () => this.rememberInteractionResume(),
        );
    }

    rememberInteractionResume() {
        if (this.interactionResume) return;
        this.interactionResume = () => {
            this.forgetInteractionResume();
            this.playActiveTrack();
        };
        document.addEventListener('click', this.interactionResume);
        document.addEventListener('keydown', this.interactionResume);
    }

    forgetInteractionResume() {
        if (!this.interactionResume) return;
        document.removeEventListener('click', this.interactionResume);
        document.removeEventListener('keydown', this.interactionResume);
        this.interactionResume = null;
    }

    savePosition(seconds) {
        const wholeSecond = Math.floor(seconds);
        if (wholeSecond === this.lastSavedSecond) return;
        this.lastSavedSecond = wholeSecond;
        try {
            sessionStorage.setItem(BATTLE_MUSIC_POSITION_KEY, String(wholeSecond));
        } catch {
            return;
        }
    }

    savedPosition() {
        try {
            return Number.parseFloat(sessionStorage.getItem(BATTLE_MUSIC_POSITION_KEY)) || 0;
        } catch {
            return 0;
        }
    }
}

document.addEventListener('DOMContentLoaded', () => {
    new BattleMusic().start();
});
