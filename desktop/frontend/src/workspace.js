// Settings, media import, sync and software updates are shared by both pages.
// The Android build renders the same pages with data-platform="android" (see build_frontend.py).
const workspaceControls = {
    data() {
        return {
            android: globalThis.document?.documentElement?.dataset?.platform === 'android',
            notificationSettings: { loaded: false, state: '', requesting: false, error: '' },
            reviewBatchSize: Number(globalThis.localStorage?.getItem('cijian:review-batch') ?? 20),
            dailyReviewGoal: Number(globalThis.localStorage?.getItem('cijian:review-goal') ?? 60),
            syncModal: { visible: false, loading: false, syncing: false, error: '', status: null },
            lastSyncAt: null,
            needsVocabularySync: false,
            sidebarCollapsed: false,
            narrowWindow: false,
            resources: { loading: false, transferring: false, status: null, error: '', appliedId: '' },
            updates: { current: '', available: null, phase: 'idle', downloaded: 0, total: 0, error: '' },
            desktopSettings: { loaded: false, saving: false, closeToTray: true, savedCloseToTray: true, error: '' },
            autostartSettings: { loaded: false, saving: false, enabled: false, savedEnabled: false, error: '' },
            setup: { visible: false },
            // Hidden in the tray; the practice timer stays paused even if the page reloads a word.
            windowHidden: false,
            // The sync panel owns the server form, including first-run connection.
            serverSettings: { loaded: false, required: false, editing: false, url: '', savedUrl: '', token: '', hasToken: false, editable: true, saving: false, error: '' },
        };
    },
    computed: {
        updateBusy() { return ['checking', 'downloading', 'installing'].includes(this.updates.phase); },
        updateInstalling() { return ['downloading', 'installing'].includes(this.updates.phase); },
        updateProgress() { return this.updates.total ? Math.floor(this.updates.downloaded * 100 / this.updates.total) : null; },
        syncSummaryText() {
            if (this.syncModal.syncing) return '正在同步…';
            if (!this.lastSyncAt) return '尚未同步';
            const time = new Date(this.lastSyncAt);
            const day = value => value.toLocaleDateString('zh-CN', { timeZone: 'Asia/Shanghai' });
            const options = day(time) === day(new Date())
                ? { hour: '2-digit', minute: '2-digit', hour12: false }
                : { month: 'numeric', day: 'numeric' };
            return `上次 ${time.toLocaleString('zh-CN', { ...options, timeZone: 'Asia/Shanghai' })}`;
        },
        // Narrow windows always use the icon rail; the toggle only applies to wide windows.
        sidebarRail() { return this.sidebarCollapsed || this.narrowWindow; },
        workspaceModalOpen() { return this.setup.visible || this.syncModal.visible; },
        // Android back gesture: claimed only when there is something to close or leave (see handleBack).
        backAvailable() {
            if (this.setup.visible || this.detailModal?.visible) return true;
            if (this.syncModal.visible) return !this.serverSettings.required;
            return Boolean(this.pageBackAvailable);
        },
        resourceBusy() { return this.resources.transferring || Boolean(this.resources.status?.busy); },
        resourceProgress() {
            const status = this.resources.status;
            return status?.phase === 'uploading' && status.total ? Math.floor(status.done * 100 / status.total) : null;
        },
        resourceSummaryText() {
            const status = this.resources.status;
            if (!status?.installed) return '';
            return `已安装 ${status.counts.files.toLocaleString()} 段读音 · `
                + (status.version ? `版本 ${status.version}` : '未标注版本');
        },
        resourceProgressText() {
            const status = this.resources.status;
            if (!status) return '';
            if (status.phase === 'installing') return '正在安装…';
            if (status.phase !== 'uploading') return '';
            return `正在导入 ${(status.done / 1048576).toFixed(1)} / ${(status.total / 1048576).toFixed(1)} MiB`;
        },
    },
    methods: {
        // Desktop conventions shared by both pages: shortcuts, collapsible sidebar, no browser reload or context menu.
        initDesktopShell() {
            this.sidebarCollapsed = localStorage.getItem('cijian:sidebar') === 'collapsed';
            const narrow = window.matchMedia('(max-width: 960px)');
            this.narrowWindow = narrow.matches;
            narrow.addEventListener('change', event => { this.narrowWindow = event.matches; });
            this.refreshSyncSummary();
            // The app syncs in the background every few minutes; keep the sidebar time current.
            setInterval(() => { if (!document.hidden) this.refreshSyncSummary(); }, 60000);
            document.addEventListener('visibilitychange', () => { if (!document.hidden) this.refreshSyncSummary(); });
            document.addEventListener('contextmenu', event => event.preventDefault());
            window.addEventListener('keydown', event => this.handleDesktopShortcut(event), true);
            window.__TAURI__.event.listen('cijian-window-hidden', () => {
                this.windowHidden = true;
                this.stopWordAudio?.();
                this.pauseClock?.();
                this.closeResults?.();
            });
            window.__TAURI__.event.listen('cijian-window-shown', () => { this.windowHidden = false; return this.afterWindowShown?.(); });
            // A background sync merged answers from another device.
            window.__TAURI__.event.listen('cijian-answers-merged', () => { this.refreshSyncSummary(); return this.afterSync(); });
            if (this.android) return this.initAndroidShell();
            // Login startup creates the window hidden in the tray (`--autostart`) without a hide event,
            // so practice is not timed until the window is known to be visible. Words still load at once.
            this.windowHidden = true;
            return window.__TAURI__.window.getCurrentWindow().isVisible().then(visible => {
                if (visible) { this.windowHidden = false; this.resumeClock?.(); }
            });
        },
        // The app is in the foreground whenever the page runs; back and hide events come from the shell.
        initAndroidShell() {
            this.windowHidden = false;
            this.$watch('backAvailable', available => cijianMobile.setBackHandler(available ? () => this.handleBack() : null), { immediate: true });
            // Ask for reminders once; later only from the settings.
            if (localStorage.getItem('cijian:notifications-asked') !== '1') {
                localStorage.setItem('cijian:notifications-asked', '1');
                this.requestNotifications();
            }
        },
        handleBack() {
            if (this.setup.visible) return this.closeSettings();
            if (this.syncModal.visible) return this.closeSyncModal();
            if (this.detailModal?.visible) return this.closeDetailModal();
            return this.pageBack?.();
        },
        // Tabs replace the page so the back gesture never walks through earlier pages.
        goToPage(path) {
            if (location.pathname !== path && !(path === '/index.html' && location.pathname === '/')) location.replace(path);
        },
        handleDesktopShortcut(event) {
            const ctrl = event.ctrlKey || event.metaKey;
            const reload = event.key === 'F5' || (ctrl && event.key.toLowerCase() === 'r');
            const blocked = reload || (ctrl && ['p', 'f', 'g', 'j', 'u'].includes(event.key.toLowerCase()));
            if (blocked) event.preventDefault();
            if (event.key === 'Escape') {
                if (this.setup.visible) this.closeSettings();
                else if (this.syncModal.visible) this.closeSyncModal();
                else if (this.detailModal?.visible) this.closeDetailModal();
                return;
            }
            if (this.workspaceModalOpen) return;
            const pages = { 1: '/index.html', 2: '/stats.html' };
            if (ctrl && !event.shiftKey && !event.altKey && pages[event.key]) {
                event.preventDefault();
                if (location.pathname !== pages[event.key] && !(event.key === '1' && location.pathname === '/')) location.href = pages[event.key];
            } else if (ctrl && event.key.toLowerCase() === 'b' && !this.narrowWindow) {
                event.preventDefault();
                this.toggleSidebar();
            } else if (ctrl && event.key === ',') {
                event.preventDefault();
                this.openSettings();
            } else if (reload) {
                return this.refreshPageData();
            }
        },
        toggleSidebar() {
            this.sidebarCollapsed = !this.sidebarCollapsed;
            localStorage.setItem('cijian:sidebar', this.sidebarCollapsed ? 'collapsed' : 'expanded');
        },
        applySyncSummary(status) {
            this.lastSyncAt = status.last_sync_at;
            // Answer-only sync also updates last_sync_at. Only the vocabulary snapshot counts here.
            this.needsVocabularySync = status.last_anki_sync_at === null;
        },
        async refreshSyncSummary() {
            this.applySyncSummary((await axios.get(`${this.apiBaseUrl}/sync/status`)).data.data);
        },
        async initUpdates() {
            this.updates.current = await window.__TAURI__.app.getVersion();
            await this.checkForUpdates(true);
        },
        async checkForUpdates(silent = false) {
            if (this.updateBusy) return;
            this.updates.phase = 'checking';
            this.updates.error = '';
            try {
                await this.updates.available?.close?.();
                this.updates.available = null;
                const update = this.android ? await this.checkAndroidUpdate() : await window.__TAURI__.updater.check({ timeout: 15000 });
                // Tauri resources contain private fields, so keep Vue from proxying them.
                this.updates.available = update ? Vue.markRaw(update) : null;
                this.updates.phase = update ? 'available' : 'current';
            } catch (error) {
                this.updates.phase = 'idle';
                if (!silent) this.updates.error = '检查更新失败，请检查网络后重试。';
            }
        },
        // Android has no in-app updater: the newer APK is downloaded in the browser and installed over this one.
        async checkAndroidUpdate() {
            const update = await window.__TAURI__.core.invoke('check_update');
            return update && { version: update.version, body: update.notes || '', url: update.url };
        },
        async installUpdate() {
            if (this.updateBusy || this.resourceBusy) return;
            this.updates.error = '';
            if (this.android) {
                try {
                    await window.__TAURI__.core.invoke('open_update', { url: this.updates.available.url });
                } catch (error) {
                    this.updates.error = '无法打开下载页面，请稍后重试。';
                }
                return;
            }
            if (this.pendingAttempt) {
                this.updates.error = '还有答案未保存，请保存成功后再更新。';
                return;
            }
            Object.assign(this.updates, { phase: 'downloading', downloaded: 0, total: 0 });
            try {
                await this.updates.available.download(event => {
                    if (event.event === 'Started') this.updates.total = event.data.contentLength || 0;
                    if (event.event === 'Progress') this.updates.downloaded += event.data.chunkLength;
                });
                this.updates.phase = 'installing';
                // On Windows the updater exits this process and the installer restarts it.
                await this.updates.available.install();
            } catch (error) {
                this.updates.phase = 'available';
                this.updates.error = '更新失败，请稍后重试。';
            }
        },
        dialogKeydown(event) {
            if (event.key !== 'Tab') return;
            const controls = [...event.currentTarget.querySelectorAll('button:not(:disabled), input:not(:disabled):not([tabindex="-1"]), select:not(:disabled)')];
            const first = controls[0], last = controls[controls.length - 1];
            if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
            else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
        },
        async loadResourceStatus() {
            this.resources.loading = true;
            try {
                const status = (await axios.get(`${this.apiBaseUrl}/resources/status`)).data.data;
                this.resources.status = status;
                if (status.phase === 'ready' && this.resources.appliedId !== status.id) {
                    await this.refreshResourceUrls?.();
                    this.resources.appliedId = status.id;
                }
                this.resources.error = '';
            } catch (error) {
                this.resources.error = error.response?.data?.error || '无法读取资源状态，请重试。';
            } finally {
                this.resources.loading = false;
            }
        },
        async importResources(event) {
            const file = event.target.files?.[0];
            event.target.value = '';
            if (!file || this.resourceBusy || this.updateInstalling) return;
            this.resources.error = '';
            if (!/\.zip$/i.test(file.name) || !file.size) {
                this.resources.error = '请选择非空 ZIP 资源包。'; return;
            }
            this.resources.transferring = true;
            let id;
            try {
                const session = (await axios.post(`${this.apiBaseUrl}/resources/upload`, { size: file.size })).data.data;
                id = session.id;
                for (let offset = 0; offset < file.size; offset += session.chunk_size) {
                    const chunk = await file.slice(offset, offset + session.chunk_size).arrayBuffer();
                    await axios.post(`${this.apiBaseUrl}/resources/chunk?id=${id}&offset=${offset}`, chunk,
                        { headers: { 'Content-Type': 'application/octet-stream' }, timeout: 60000 });
                    this.resources.status = { ...this.resources.status, phase: 'uploading', busy: true, done: Math.min(offset + session.chunk_size, file.size), total: file.size };
                }
                this.resources.status = { ...this.resources.status, phase: 'installing', busy: true };
                await axios.post(`${this.apiBaseUrl}/resources/finish?id=${id}`);
            } catch (error) {
                if (id) { try { await axios.post(`${this.apiBaseUrl}/resources/cancel?id=${id}`); } catch (_) {} }
                this.resources.error = error.response?.data?.error || '导入失败，请重新选择资源包。';
                if (this.resources.status) this.resources.status.busy = false;
                return;
            } finally {
                this.resources.transferring = false;
            }
            await this.loadResourceStatus();
        },
        async cancelResourceUpload() {
            if (this.resources.transferring || this.resources.status?.phase !== 'uploading') return;
            try {
                await axios.post(`${this.apiBaseUrl}/resources/cancel?id=${this.resources.status.id}`);
                await this.loadResourceStatus();
            } catch (error) {
                this.resources.error = error.response?.data?.error || '无法取消导入，请重试。';
            }
        },

        saveReviewSettings() {
            localStorage.setItem('cijian:review-batch', this.reviewBatchSize);
            localStorage.setItem('cijian:review-goal', this.dailyReviewGoal);
        },

        async loadDesktopSettings() {
            const settings = this.desktopSettings;
            settings.loaded = false;
            settings.error = '';
            try {
                const enabled = await window.__TAURI__.core.invoke('get_close_to_tray');
                Object.assign(settings, { closeToTray: enabled, savedCloseToTray: enabled, loaded: true });
            } catch (error) {
                settings.error = '无法读取关闭设置，请重试。';
            }
        },

        async saveDesktopSettings() {
            const settings = this.desktopSettings;
            if (!settings.loaded || settings.saving) return;
            settings.saving = true;
            settings.error = '';
            try {
                await window.__TAURI__.core.invoke('set_close_to_tray', { enabled: settings.closeToTray });
                settings.savedCloseToTray = settings.closeToTray;
            } catch (error) {
                settings.closeToTray = settings.savedCloseToTray;
                settings.error = '无法保存关闭设置，请重新选择后重试。';
            } finally {
                settings.saving = false;
            }
        },

        async loadAutostartSettings() {
            const settings = this.autostartSettings;
            settings.loaded = false;
            settings.error = '';
            try {
                const enabled = await window.__TAURI__.core.invoke('get_autostart');
                Object.assign(settings, { enabled, savedEnabled: enabled, loaded: true });
            } catch (error) {
                settings.error = '无法读取开机自启动状态，请重试。';
            }
        },

        async saveAutostartSettings() {
            const settings = this.autostartSettings;
            if (!settings.loaded || settings.saving) return;
            settings.saving = true;
            settings.error = '';
            try {
                await window.__TAURI__.core.invoke('set_autostart', { enabled: settings.enabled });
                settings.savedEnabled = settings.enabled;
            } catch (error) {
                settings.enabled = settings.savedEnabled;
                settings.error = '无法修改开机自启动，请重新选择后重试。';
            } finally {
                settings.saving = false;
            }
        },

        async loadNotificationSettings() {
            const settings = this.notificationSettings;
            settings.error = '';
            try {
                settings.state = await window.__TAURI__.core.invoke('notification_permission', { request: false });
                settings.loaded = true;
            } catch (error) {
                settings.error = '无法读取通知权限，请重试。';
            }
        },

        async requestNotifications() {
            const settings = this.notificationSettings;
            if (settings.requesting) return;
            settings.requesting = true;
            settings.error = '';
            try {
                settings.state = await window.__TAURI__.core.invoke('notification_permission', { request: true });
                settings.loaded = true;
            } catch (error) {
                settings.error = '无法开启通知，请在系统设置中为词间开启。';
            } finally {
                settings.requesting = false;
            }
        },

        async loadServerSettings() {
            // This reads the desktop core's in-memory configuration, not the remote server.
            const settings = (await axios.get(`${this.apiBaseUrl}/settings/server`)).data.data;
            Object.assign(this.serverSettings, { url: settings.url || '', savedUrl: settings.url || '', token: '', hasToken: settings.has_token,
                editable: settings.editable, required: !settings.configured, editing: !settings.configured, loaded: true });
            return settings;
        },

        async openSettings() {
            this.setupOpener = document.activeElement;
            this.pauseClock?.();
            this.setup.visible = true;
            await Promise.all(this.android ? [this.loadNotificationSettings(), this.loadResourceStatus()]
                : [this.loadDesktopSettings(), this.loadAutostartSettings(), this.loadResourceStatus()]);
            this.$nextTick(() => (this.desktopSettings.loaded ? this.$refs.closeBehavior : this.$refs.resourceChoose)?.focus());
        },

        closeSettings() {
            if (this.desktopSettings.saving || this.autostartSettings.saving || this.resources.transferring || this.updateInstalling) return;
            this.setup.visible = false;
            this.resumeClock?.();
            this.$nextTick(() => this.setupOpener?.focus());
        },

        editServerSettings() {
            const server = this.serverSettings;
            if (server.saving || this.syncModal.syncing) return;
            Object.assign(server, { editing: true, url: server.savedUrl, token: '', error: '' });
            this.$nextTick(() => this.$refs.serverUrl?.focus());
        },

        cancelServerEdit() {
            const server = this.serverSettings;
            if (server.saving || this.syncModal.syncing) return;
            Object.assign(server, { editing: false, url: server.savedUrl, token: '', error: '' });
            this.$nextTick(() => this.$refs.serverEdit?.focus());
        },

        async saveServerSettings() {
            const server = this.serverSettings;
            if (server.saving || this.syncModal.syncing) return;
            const firstRun = server.required;
            server.saving = true;
            server.error = '';
            try {
                const response = await axios.post(`${this.apiBaseUrl}/settings/server`, { url: server.url, token: server.token });
                const settings = response.data.data;
                Object.assign(server, { url: settings.url, savedUrl: settings.url, hasToken: settings.has_token, required: false, editing: false, token: '' });
                await this.syncNow();
                if (firstRun) await this.fetchWords?.();
            } catch (error) {
                server.error = error.response?.data?.error || '无法连接同步服务器';
            } finally {
                server.saving = false;
            }
            if (!server.editing) this.$nextTick(() => this.$refs.serverEdit?.focus());
        },

        async openSyncModal() {
            this.syncOpener = document.activeElement;
            this.pauseClock?.();
            if (!this.serverSettings.loaded) await this.loadServerSettings();
            this.syncModal.visible = true;
            await this.loadSyncStatus();
            this.$nextTick(() => (this.serverSettings.required ? this.$refs.serverUrl : this.$refs.syncClose)?.focus());
        },

        closeSyncModal() {
            if (this.serverSettings.required || this.serverSettings.saving || this.syncModal.syncing) return;
            this.syncModal.visible = false;
            Object.assign(this.serverSettings, { editing: false, url: this.serverSettings.savedUrl, token: '', error: '' });
            this.resumeClock?.();
            this.$nextTick(() => this.syncOpener?.focus());
        },

        async loadSyncStatus() {
            this.syncModal.loading = true;
            this.syncModal.error = '';
            try {
                const response = await axios.get(`${this.apiBaseUrl}/sync/status`);
                this.syncModal.status = response.data.data;
                this.applySyncSummary(this.syncModal.status);
            } catch (error) {
                this.syncModal.error = '无法加载同步状态';
            } finally {
                this.syncModal.loading = false;
            }
        },

        async syncNow() {
            if (this.syncModal.syncing) return;
            this.syncModal.syncing = true;
            this.syncModal.error = '';
            try {
                const response = await axios.post(`${this.apiBaseUrl}/sync/now`);
                this.syncModal.status = response.data.data;
                this.applySyncSummary(this.syncModal.status);
                await this.afterSync();
            } catch (error) {
                this.syncModal.error = error.response?.data?.error || '同步失败';
            } finally {
                this.syncModal.syncing = false;
            }
        },

        // Beijing time without seconds: 今天 / 明天 / 昨天 21:34, otherwise the date (with the year when it differs).
        formatDateTime(value, now = Date.now()) {
            const time = new Date(value);
            const zone = { timeZone: 'Asia/Shanghai' };
            const dayOf = offset => new Date(now + offset * 86400000).toLocaleDateString('zh-CN', zone);
            const named = { [dayOf(-1)]: '昨天', [dayOf(0)]: '今天', [dayOf(1)]: '明天' }[time.toLocaleDateString('zh-CN', zone)];
            const year = date => date.toLocaleDateString('zh-CN', { ...zone, year: 'numeric' });
            const date = named || time.toLocaleDateString('zh-CN', { ...zone, month: 'long', day: 'numeric',
                ...(year(time) === year(new Date(now)) ? {} : { year: 'numeric' }) });
            return `${date} ${time.toLocaleTimeString('zh-CN', { ...zone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })}`;
        },
        formatSyncTime(value) {
            return value ? new Date(value).toLocaleString('zh-CN', { hour12: false, timeZone: 'Asia/Shanghai' }) : '暂无';
        },
        syncHistory() { return this.syncModal.status?.history || []; },
    }
};
