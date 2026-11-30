// Android page services, loaded after axios and before the page scripts.
//
// The Android WebView hands custom-protocol requests to the app without their body, so
// every axios call goes through the `api` command instead (IPC carries the body) and
// reaches the same core router (`App::handle`). JSON travels as text; binary uploads
// (media package chunks) as base64. Media files are plain GETs and still load by URL.
const cijianMobile = (() => {
    const invoke = (...args) => window.__TAURI__.core.invoke(...args);

    const base64 = data => new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result).slice(String(reader.result).indexOf(',') + 1));
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(new Blob([data]));
    });

    async function adapter(config) {
        const binary = config.data instanceof ArrayBuffer || ArrayBuffer.isView(config.data);
        const reply = await invoke('api', {
            method: (config.method || 'get').toUpperCase(),
            url: axios.getUri(config),
            // transformRequest has already turned objects into JSON text.
            body: binary || config.data == null ? null : String(config.data),
            bodyBase64: binary ? await base64(config.data) : null
        });
        // transformResponse parses the JSON text like a network response.
        const response = { data: reply.body, status: reply.status, statusText: '', headers: { 'content-type': reply.content_type }, config, request: null };
        const valid = config.validateStatus ? config.validateStatus(reply.status) : reply.status < 300;
        if (valid) return response;
        const code = reply.status >= 500 ? axios.AxiosError.ERR_BAD_RESPONSE : axios.AxiosError.ERR_BAD_REQUEST;
        throw new axios.AxiosError(`Request failed with status code ${reply.status}`, code, config, null, response);
    }

    // The back gesture: the page claims it only while it has something to close or leave
    // (see workspace.js), otherwise Android's default sends the app to the background.
    let listener = null;
    let handler = null;
    let pending = Promise.resolve();
    function setBackHandler(next) {
        handler = next;
        pending = pending.then(async () => {
            if (handler && !listener) listener = await window.__TAURI__.app.onBackButtonPress(() => handler?.());
            else if (!handler && listener) {
                const current = listener;
                listener = null;
                await current.unregister();
            }
        }).catch(() => {});
        return pending;
    }

    if (typeof axios !== 'undefined') axios.defaults.adapter = adapter;
    return { adapter, setBackHandler, invoke };
})();
