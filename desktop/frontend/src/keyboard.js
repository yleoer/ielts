// Android spelling keyboard (templates/_keyboard.html), mixed into the practice page.
// The answer box keeps inputmode="none", so the system keyboard never opens and no
// suggestion, autocorrect or typing history can give the spelling away. Keys feed the
// same state as a hardware keyboard: letters go through sanitizeInput/handleInput (first
// input time), 确认 is Enter and 看答案 is Space on an empty answer.
//
// Touch: a key lights up when pressed and types when released, so sliding to the
// neighbouring key before lifting corrects a miss. A second finger commits the first
// key at once (fast two-thumb typing). Backspace deletes on press and repeats while held.
const softKeyboard = (() => {
    const REPEAT_DELAY = 400;
    const REPEAT_INTERVAL = 60;
    // Per page: the pointers currently on a key, pointerId → key.
    const pointers = new Map();
    let repeatTimer = null;

    const keyAt = (x, y) => document.elementFromPoint?.(x, y)?.closest?.('.soft-keyboard [data-key]') || null;
    const usable = element => element && !element.disabled ? element.dataset.key : null;

    return {
        data() {
            return { pressedKeys: {} };
        },
        computed: {
            keyboardVisible() { return Boolean(this.currentWord) && !this.isFinished && !this.workspaceModalOpen; },
            keyboardLocked() { return this.isAdvancing || this.isChecking || this.isLoadingWords || Boolean(this.pendingAttempt); },
            // Same rule as handleBeforeInput: an accepted answer only takes the correction or the retry after hearing.
            keyboardTypable() { return !this.keyboardLocked && !(this.answerAccepted && !this.showAnswer && !this.heardWord); }
        },
        methods: {
            isKeyPressed(key) { return Object.values(this.pressedKeys).includes(key); },
            pressKey(key) {
                if (key === 'enter') return this.keyboardEnter();
                if (key === 'skip') return this.keyboardSkip();
                if (key === 'backspace') return this.keyboardBackspace();
                if (!this.keyboardTypable) return;
                // Spaces only separate words of a phrase.
                if (key === ' ' && (!this.userInput.trim() || this.userInput.endsWith(' '))) return;
                this.userInput = this.sanitizeInput(this.userInput + key);
                this.afterKeyboardInput();
            },
            keyboardBackspace() {
                if (!this.keyboardTypable || !this.userInput) return;
                this.userInput = this.userInput.slice(0, -1);
                this.afterKeyboardInput();
            },
            keyboardEnter() {
                if (this.keyboardLocked) return;
                this.handleEnter({ preventDefault() {} });
            },
            keyboardSkip() {
                if (this.keyboardLocked || this.showAnswer) return;
                return this.skipWord();
            },
            // Keys only append, so the caret stays at the end of the answer.
            afterKeyboardInput() {
                this.handleInput();
                this.$nextTick(() => {
                    const field = this.$refs.inputField;
                    if (!field) return;
                    if (document.activeElement !== field) field.focus({ preventScroll: true });
                    field.setSelectionRange?.(this.userInput.length, this.userInput.length);
                });
            },
            stopKeyRepeat() {
                window.clearTimeout(repeatTimer);
                window.clearInterval(repeatTimer);
                repeatTimer = null;
            },
            keyPointerDown(event) {
                const key = usable(keyAt(event.clientX, event.clientY) || event.target.closest?.('[data-key]'));
                if (!key) return;
                // Another finger is still down: its key counts now, before this one.
                for (const [id, pending] of pointers) {
                    pointers.delete(id);
                    if (pending !== 'backspace') this.pressKey(pending);
                }
                this.stopKeyRepeat();
                pointers.set(event.pointerId, key);
                this.pressedKeys = { [event.pointerId]: key };
                if (key === 'backspace') {
                    this.keyboardBackspace();
                    repeatTimer = window.setTimeout(() => {
                        repeatTimer = window.setInterval(() => this.keyboardBackspace(), REPEAT_INTERVAL);
                    }, REPEAT_DELAY);
                }
            },
            keyPointerMove(event) {
                const current = pointers.get(event.pointerId);
                if (current === undefined || current === 'backspace') return;
                const key = usable(keyAt(event.clientX, event.clientY));
                if (key && key !== current && key !== 'backspace') {
                    pointers.set(event.pointerId, key);
                    this.pressedKeys = { ...this.pressedKeys, [event.pointerId]: key };
                }
            },
            keyPointerUp(event) {
                const key = pointers.get(event.pointerId);
                this.releasePointer(event.pointerId);
                if (key !== undefined && key !== 'backspace') this.pressKey(key);
            },
            keyPointerCancel(event) { this.releasePointer(event.pointerId); },
            releasePointer(id) {
                if (pointers.get(id) === 'backspace') this.stopKeyRepeat();
                pointers.delete(id);
                const { [id]: _, ...rest } = this.pressedKeys;
                this.pressedKeys = rest;
            }
        }
    };
})();
