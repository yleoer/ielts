/* Android pages: the spelling keyboard, /api over IPC, the back gesture, reminders and updates. */
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const settle = () => new Promise(resolve => setImmediate(resolve));
// Objects made inside the vm context have their own prototypes.
const plain = value => JSON.parse(JSON.stringify(value));

function harness({ word = 'ice cream' } = {}) {
    let options;
    let now = 0;
    const timers = [];
    const requests = [];
    const invokes = [];
    const backHandlers = [];
    const replaced = [];
    const values = {};
    const keys = {};
    const document = {
        hidden: false, activeElement: null,
        documentElement: { dataset: { platform: 'android' } },
        elementFromPoint: (x) => keys[x] || null
    };
    const context = {
        Vue: { createApp: value => { options = value; return { mount() {} }; }, markRaw: value => value },
        window: {
            setTimeout: (fn, delay) => { timers.push({ fn, delay, active: true }); return timers.length; },
            clearTimeout: id => { if (timers[id - 1]) timers[id - 1].active = false; },
            setInterval: (fn, delay) => { timers.push({ fn, delay, active: true, repeat: true }); return timers.length; },
            clearInterval: id => { if (timers[id - 1]) timers[id - 1].active = false; },
            addEventListener() {},
            matchMedia: () => ({ matches: true, addEventListener() {} }),
            __TAURI__: {
                event: { listen() {} },
                app: { getVersion: async () => '0.8.0' },
                core: { invoke: async (name, args) => { invokes.push([name, args]); return context.replies[name]?.(args); } }
            }
        },
        replies: {},
        location: { pathname: '/index.html', replace: path => replaced.push(path) },
        document,
        localStorage: { getItem: key => values[key] ?? null, setItem: (key, value) => { values[key] = String(value); } },
        cijianMobile: { setBackHandler: handler => backHandlers.push(handler) },
        performance: { now: () => now }, crypto: { randomUUID: () => 'session' },
        console, Date, Map, JSON, Math, Object,
        setInterval: () => {},
        axios: {
            get: async () => ({ data: { data: { last_sync_at: null } } }),
            post: async (url, payload) => { requests.push({ url, payload: JSON.parse(JSON.stringify(payload)) }); throw new Error('offline'); }
        }
    };
    context.document.addEventListener = () => {};
    vm.createContext(context);
    for (const name of ['workspace.js', 'pronunciation.js', 'keyboard.js', 'app.js']) {
        vm.runInContext(fs.readFileSync(`${__dirname}/${name}`, 'utf8'), context);
    }
    const app = options.data();
    app.$nextTick = fn => { if (fn) fn(); return Promise.resolve(); };
    const field = { focused: 0, selection: null, focus() { this.focused++; document.activeElement = field; }, setSelectionRange(a, b) { this.selection = [a, b]; } };
    app.$refs = { inputField: field };
    app.$watch = (name, callback, watchOptions) => { if (watchOptions?.immediate) callback(app[name]); app.watched = { name, callback }; };
    for (const [name, fn] of Object.entries(options.methods)) app[name] = fn.bind(app);
    for (const [name, fn] of Object.entries(options.computed)) Object.defineProperty(app, name, { get: fn.bind(app) });
    app.sessionId = 'session';
    app.words = [{ word, source_id: 'w', chinese_meaning: '冰淇淋', attempt_id: 'attempt' }];
    const key = (id, x) => { keys[x] = { dataset: { key: id }, closest() { return this; } }; return { clientX: x, clientY: 0, target: keys[x] }; };
    return {
        app, context, timers, requests, invokes, backHandlers, replaced, field, values,
        tick(ms) { now += ms; },
        // A finger on the key `id` at horizontal position `x` (ids are looked up by x in elementFromPoint).
        touch(id, x, pointerId = 1) { return { ...key(id, x), pointerId }; },
        tap(id, pointerId = 1) {
            const event = { ...key(id, 1000 + Object.keys(keys).length), pointerId };
            app.keyPointerDown(event);
            app.keyPointerUp(event);
        },
        type(text) { for (const ch of text) this.tap(ch); }
    };
}

test('keys type the answer like a hardware keyboard, timing the first input', () => {
    const h = harness();
    h.app.beginCurrentWord();
    h.tick(1200);
    h.type('ice');
    assert.equal(h.app.userInput, 'ice');
    assert.equal(h.app.firstInputMs, 1200);
    assert.deepEqual(h.field.selection, [3, 3], 'the caret stays at the end');
    // Spaces only separate words: never first, never twice.
    h.tap(' '); h.tap(' ');
    h.type('cream');
    assert.equal(h.app.userInput, 'ice cream');
    h.tap('backspace');
    assert.equal(h.app.userInput, 'ice crea');
    const empty = harness();
    empty.tap(' ');
    assert.equal(empty.app.userInput, '');
});

test('确认 submits, 看答案 saves the word as forgotten, and the correction continues with 确认', async () => {
    const h = harness({ word: 'apple' });
    h.app.beginCurrentWord();
    h.type('aple');
    h.tap('enter');
    await settle();
    assert.equal(h.requests[0].payload.user_input, 'aple');
    assert.ok(h.app.pendingAttempt, 'kept for retry while saving fails');
    h.tap('a');
    assert.equal(h.app.userInput, 'aple', 'locked while the answer is unsaved');

    const skipped = harness({ word: 'apple' });
    skipped.app.beginCurrentWord();
    skipped.tap('skip');
    await settle();
    assert.equal(skipped.requests[0].payload.user_input, '');

    const corrected = harness({ word: 'apple' });
    corrected.app.acceptAnswer({ is_correct: false }, 'aple');
    assert.equal(corrected.app.showAnswer, true);
    corrected.tap('skip');
    assert.equal(corrected.requests.length, 0, '看答案 does nothing while the answer is shown');
    corrected.type('apple');
    let advanced = 0;
    corrected.app.nextWord = () => { advanced++; };
    corrected.tap('enter');
    assert.equal(advanced, 1);
});

test('sliding to a neighbour types the key under the finger; a second finger commits the first key', () => {
    const h = harness();
    const down = h.touch('q', 10);
    h.app.keyPointerDown(down);
    assert.equal(h.app.isKeyPressed('q'), true);
    h.app.keyPointerMove(h.touch('w', 20));
    assert.equal(h.app.isKeyPressed('w'), true);
    assert.equal(h.app.userInput, '', 'nothing is typed before the finger lifts');
    h.app.keyPointerUp(h.touch('w', 20));
    assert.equal(h.app.userInput, 'w');

    h.app.keyPointerDown(h.touch('e', 30, 1));
    h.app.keyPointerDown(h.touch('r', 40, 2));
    assert.equal(h.app.userInput, 'we', 'the first finger counts when the second lands');
    h.app.keyPointerUp(h.touch('e', 30, 1));
    assert.equal(h.app.userInput, 'we', 'and is not typed again when it lifts');
    h.app.keyPointerUp(h.touch('r', 40, 2));
    assert.equal(h.app.userInput, 'wer');
    h.app.keyPointerDown(h.touch('t', 50, 3));
    h.app.keyPointerCancel(h.touch('t', 50, 3));
    assert.equal(h.app.userInput, 'wer', 'a cancelled touch types nothing');
    assert.deepEqual(plain(h.app.pressedKeys), {});
});

test('backspace deletes on press and repeats while held', () => {
    const h = harness();
    h.type('icecream');
    const hold = h.touch('backspace', 60);
    h.app.keyPointerDown(hold);
    assert.equal(h.app.userInput, 'icecrea');
    const delay = h.timers.at(-1);
    assert.equal(delay.delay, 400);
    delay.fn();
    const repeat = h.timers.at(-1);
    assert.equal(repeat.repeat, true);
    repeat.fn(); repeat.fn();
    assert.equal(h.app.userInput, 'icecr');
    h.app.keyPointerUp(hold);
    assert.equal(repeat.active, false);
    assert.equal(h.app.userInput, 'icecr', 'lifting does not delete again');
});

test('the keyboard shows only with a word on screen and outside dialogs', () => {
    const h = harness();
    assert.equal(h.app.keyboardVisible, true);
    h.app.setup.visible = true;
    assert.equal(h.app.keyboardVisible, false);
    h.app.setup.visible = false;
    h.app.isFinished = true;
    assert.equal(h.app.keyboardVisible, false);
    h.app.isFinished = false;
    h.app.words = [];
    assert.equal(h.app.keyboardVisible, false);
});

test('back closes dialogs, then leaves the round or the results; the waiting page lets the app go', async () => {
    const h = harness();
    h.context.replies.notification_permission = async () => 'granted';
    h.app.initDesktopShell();
    assert.equal(h.app.windowHidden, false);
    assert.equal(typeof h.backHandlers.at(-1), 'function', 'a word on screen claims back');
    h.app.syncModal.visible = true;
    h.app.handleBack();
    assert.equal(h.app.syncModal.visible, false);
    let quit = 0;
    h.app.quitPractice = () => { quit++; };
    h.app.handleBack();
    assert.equal(quit, 1);
    h.app.words = [];
    assert.equal(h.app.backAvailable, false);
    h.app.watched.callback(h.app.backAvailable);
    assert.equal(h.backHandlers.at(-1), null);
    h.app.serverSettings.required = true;
    h.app.syncModal.visible = true;
    assert.equal(h.app.backAvailable, false, 'first-run setup cannot be dismissed');
});

test('tabs replace the page, so back never walks through earlier pages', () => {
    const h = harness();
    h.app.goToPage('/stats.html');
    h.app.goToPage('/index.html');
    assert.deepEqual(h.replaced, ['/stats.html']);
});

test('reminders are requested once at first launch and from the settings afterwards', async () => {
    const h = harness();
    let state = 'prompt';
    h.context.replies.notification_permission = async ({ request }) => (request ? (state = 'granted') : state);
    h.app.initDesktopShell();
    await settle();
    assert.deepEqual(h.invokes.map(([name, args]) => [name, args.request]), [['notification_permission', true]]);
    assert.equal(h.app.notificationSettings.state, 'granted');
    h.app.initDesktopShell();
    await settle();
    assert.equal(h.invokes.length, 1, 'not asked again on later launches');
    h.context.replies.resources = null;
    h.app.loadResourceStatus = async () => {};
    await h.app.openSettings();
    assert.deepEqual(plain(h.invokes.at(-1)), ['notification_permission', { request: false }]);
});

test('a newer APK is offered and opened in the browser', async () => {
    const h = harness();
    h.context.replies.check_update = async () => ({ version: '0.9.0', notes: '安卓版', url: 'https://github.com/yleoer/ielts/releases/download/desktop-v0.9.0/a.apk' });
    await h.app.initUpdates();
    assert.equal(h.app.updates.current, '0.8.0');
    assert.deepEqual([h.app.updates.phase, h.app.updates.available.version, h.app.updates.available.body], ['available', '0.9.0', '安卓版']);
    await h.app.installUpdate();
    assert.deepEqual(plain(h.invokes.at(-1)), ['open_update', { url: 'https://github.com/yleoer/ielts/releases/download/desktop-v0.9.0/a.apk' }]);
    h.context.replies.check_update = async () => null;
    await h.app.checkForUpdates();
    assert.equal(h.app.updates.phase, 'current');
});

function adapterHarness(reply) {
    const calls = [];
    class AxiosError extends Error {
        constructor(message, code, config, request, response) { super(message); Object.assign(this, { code, config, response }); }
    }
    AxiosError.ERR_BAD_REQUEST = 'ERR_BAD_REQUEST';
    AxiosError.ERR_BAD_RESPONSE = 'ERR_BAD_RESPONSE';
    const context = {
        axios: { defaults: {}, AxiosError, getUri: config => config.url + (config.params ? `?mode=${config.params.mode}` : '') },
        window: { __TAURI__: { core: { invoke: async (name, args) => { calls.push([name, args]); return reply; } } } },
        Blob: class { constructor(parts) { this.parts = parts; } },
        FileReader: class { readAsDataURL(blob) { this.result = `data:application/octet-stream;base64,${Buffer.from(blob.parts[0]).toString('base64')}`; this.onload(); } },
        ArrayBuffer, String, Promise
    };
    vm.createContext(context);
    vm.runInContext(fs.readFileSync(__dirname + '/mobile.js', 'utf8') + '\nthis.mobile = cijianMobile;', context);
    return { context, calls, adapter: context.axios.defaults.adapter };
}

test('axios requests go to the core over IPC with their JSON or binary body', async () => {
    const ok = adapterHarness({ status: 200, content_type: 'application/json', body: '{"success":true}' });
    assert.equal(ok.adapter, ok.context.mobile.adapter, 'installed as the axios adapter');
    const response = await ok.adapter({ method: 'post', url: '/api/practice/attempts', data: '{"user_input":"apple"}' });
    assert.deepEqual(plain(ok.calls[0]), ['api', { method: 'POST', url: '/api/practice/attempts', body: '{"user_input":"apple"}', bodyBase64: null }]);
    assert.deepEqual([response.status, response.data], [200, '{"success":true}']);
    await ok.adapter({ method: 'get', url: '/api/practice/queue', params: { mode: 'free' } });
    assert.deepEqual(plain(ok.calls[1][1]), { method: 'GET', url: '/api/practice/queue?mode=free', body: null, bodyBase64: null });
    await ok.adapter({ method: 'post', url: '/api/resources/chunk', data: new Uint8Array([1, 2, 255]).buffer });
    assert.deepEqual([ok.calls[2][1].body, ok.calls[2][1].bodyBase64], [null, 'AQL/']);

    const conflict = adapterHarness({ status: 409, content_type: 'application/json', body: '{"success":false,"error":"已在其他设备完成"}' });
    await assert.rejects(conflict.adapter({ method: 'post', url: '/api/practice/attempts', data: '{}' }), error => {
        assert.equal(error.code, 'ERR_BAD_REQUEST');
        assert.equal(error.response.status, 409);
        assert.match(error.response.data, /已在其他设备完成/);
        return true;
    });
});
