const { createApp } = Vue;

createApp({
    data() {
        return {
            ...workspaceControls.data(),
            loading: true,
            audioError: '',
            loadError: false,
            overview: {},
            calendar: null,
            calendarFocusDate: '',
            optimization: { status: null, items: [], loading: false, error: '' },
            vocabulary: null,
            vocabularyFilters: [
                { value: 'all', label: '全部' }, { value: 'new', label: '未开始' },
                { value: 'learning', label: '学习中' }, { value: 'mastered', label: '已掌握' }
            ],
            today: new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date()),
            trendData: [],
            trendChart: null,
            detailModal: {
                visible: false,
                loading: false,
                title: '',
                subtitle: '',
                type: '',
                error: '',
                items: []
            },
            // Relative on purpose: axios rejects absolute URLs with the cijian: scheme used on Linux,
            // while a relative path resolves to the page's own origin on every platform.
            apiBaseUrl: '/api'
        };
    },
    computed: {
        ...workspaceControls.computed,
        // Android back returns to practice.
        pageBackAvailable() { return true; },
        workspaceModalOpen() { return this.setup.visible || this.syncModal.visible || this.detailModal.visible; },
        overviewCards() {
            const o = this.overview;
            const minutes = o.total_time_minutes || 0;
            const time = minutes >= 60
                ? { value: (minutes / 60).toFixed(1), unit: '小时' }
                : { value: minutes > 0 && minutes < 1 ? '<1' : Math.round(minutes), unit: '分钟' };
            const totals = this.vocabulary?.overall;
            return [
                { label: '连续学习', value: o.current_streak || 0, unit: '天' },
                { label: '已学习', value: totals ? totals.learned : '—', unit: '词' },
                { label: '已掌握', value: totals ? totals.mastered : '—', unit: '词' },
                { label: '累计时长', value: time.value, unit: time.unit }
            ];
        },
        calendarWeeks() {
            return this.calendar ? this.buildCalendarWeeks(this.calendar) : [];
        },
        calendarMaxima() {
            const days = this.calendar?.days || [];
            return { practiced: Math.max(1, ...days.map(day => day.practiced)),
                due_count: Math.max(1, ...days.map(day => day.due_count)) };
        },
        calendarMonths() {
            const labels = [];
            const seen = new Set();
            this.calendarWeeks.forEach((week, index) => {
                const day = week.find(day => day && !seen.has(day.date.slice(0, 7)));
                if (day) {
                    const month = day.date.slice(0, 7);
                    seen.add(month);
                    labels.push({ month, label: `${Number(month.slice(5))}月`, column: index + 2,
                        current: month === this.today.slice(0, 7) });
                }
            });
            return labels;
        },
        calendarActiveDays() {
            return this.calendar?.days.filter(day => day.practiced > 0).length || 0;
        },
        calendarRangeLabel() {
            return this.calendar ? `${this.calendar.start_date.slice(0, 7).replace('-', '.')} — ${this.calendar.end_date.slice(0, 7).replace('-', '.')}` : '';
        },
        titlebarNote() { return this.monthLabel; },
        monthLabel() {
            const [year, month] = this.today.split('-');
            return `${year} 年 ${Number(month)} 月`;
        },
        trendRangeLabel() {
            if (!this.trendData.length) return '最近 30 天';
            const start = this.trendData[0].date.replaceAll('-', '.');
            const end = this.trendData[this.trendData.length - 1].date.replaceAll('-', '.');
            return `最近 30 天 · ${start} — ${end}`;
        },
        trendEmpty() {
            return !this.trendData.some(item => item.words > 0);
        }
    },
    mounted() {
        this.initUpdates();
        this.initDesktopShell();
        this.loadAllData();
        window.addEventListener('pagehide', this.stopWordAudio);
        document.addEventListener('visibilitychange', () => { if (document.hidden) this.stopWordAudio(); });

        window.addEventListener('resize', () => this.trendChart?.resize());
    },
    methods: {
        ...workspaceControls.methods,
        pageBack() { this.goToPage('/index.html'); },
        async refreshPageData() {
            await this.loadAllData({ refresh: true });
            if (this.optimization.status || this.optimization.error) await this.loadOptimization();
        },
        async afterSync() { await this.loadAllData({ refresh: true }); },
        ...wordAudio,
        // The core reads local SQLite in milliseconds, so the page loads and fails as a whole.
        async loadAllData({ refresh = false } = {}) {
            if (!refresh) this.loading = true;
            this.loadError = false;
            try {
                const get = async path => (await axios.get(`${this.apiBaseUrl}/stats/${path}`)).data.data;
                const [overview, calendar, trend, vocabulary] = await Promise.all(
                    [get('overview'), get('calendar'), get('recent-activity'), get('vocabulary-progress')]);
                Object.assign(this, { overview, calendar, vocabulary, trendData: trend.days,
                    today: calendar.today, calendarFocusDate: calendar.today });
            } catch (error) {
                this.loadError = true;
                return;
            } finally {
                this.loading = false;
            }
            await this.$nextTick();
            this.centerCalendar();
            this.renderTrend();
        },

        onOptimizationToggle(event) {
            if (event.target.open && !this.optimization.status) return this.loadOptimization();
        },

        async loadOptimization() {
            const state = this.optimization;
            if (state.loading) return;
            state.loading = true;
            state.error = '';
            try {
                const [status, runs] = await Promise.all([
                    axios.get(`${this.apiBaseUrl}/memory/optimization`),
                    axios.get(`${this.apiBaseUrl}/memory/optimization/runs`)
                ]);
                state.status = status.data.data;
                state.items = runs.data.data.items;
            } catch (error) {
                state.error = '无法加载参数优化记录。';
            } finally {
                state.loading = false;
            }
        },

        optimizationSummary(status) {
            // One desktop optimizes; the other devices replay with the parameters it published.
            if (status.parameters?.follows) return `参数由主设备优化：本机使用其 ${this.formatDateTime(status.parameters.adopted_at)} 启用的参数，不再自行优化。`;
            if (this.android) return '手机不优化参数：主设备（电脑）发布优化参数后，同步时自动采用；目前使用默认参数。';
            if (!status.enabled) return '自动优化已关闭';
            if (status.running_run_id) return '正在后台训练与验证，完成后将保存结果。';
            if (status.effective_reviews < status.minimum_reviews) {
                return `已积累 ${status.effective_reviews} / ${status.minimum_reviews} 条有效间隔复习，达到门槛后自动评估。`;
            }
            return status.next_evaluation_at ? `下次评估：${this.formatDateTime(status.next_evaluation_at)}` : '已达到门槛，等待后台评估。';
        },

        optimizationOutcome(status) {
            return { running: '评估中', accepted: '已启用', rejected: '保留现用参数', skipped: '已跳过',
                failed: '评估失败', interrupted: '任务中断', superseded: '配置已变更' }[status] || status;
        },

        formatMetric(value) {
            return value == null ? '—' : value.toFixed(4);
        },

        progressPercent(group, key) {
            return group.total ? group[key] / group.total * 100 : 0;
        },

        progressDescription(group) {
            return `${group.value}：学习中 ${group.learning} 个，已掌握 ${group.mastered} 个，总单词数 ${group.total} 个`;
        },

        progressCounts(group) {
            return `${group.learning} / ${group.mastered} / ${group.total}`;
        },

        memoryLabel(status) {
            return { new: '未开始', learning: '学习中', mastered: '已掌握' }[status] || '';
        },

        highlightInput(expected, input) {
            const raw = Array.from(String(input || ''));
            const tokens = [];
            raw.forEach((text, index) => {
                if (/^[a-z'-]$/i.test(text)) tokens.push({ text: text.toLowerCase(), index });
                else if (/\s/.test(text) && tokens.length && tokens[tokens.length - 1].text !== ' ') {
                    tokens.push({ text: ' ', index });
                }
            });
            if (tokens[tokens.length - 1]?.text === ' ') tokens.pop();
            if (!tokens.length) return raw.map(text => ({ text, kind: 'wrong', description: '无效输入' }));
            const actual = tokens.map(token => token.text).join('');
            const normalize = value => value.replace(/[^a-zA-Z\s'-]/g, '').replace(/\s+/g, ' ').trim().toLowerCase();
            const candidates = String(expected || '').split('/').map(normalize).filter(Boolean);
            let best;
            for (const word of candidates.length ? candidates : ['']) {
                const matrix = Array.from({ length: word.length + 1 }, (_, i) =>
                    Array.from({ length: actual.length + 1 }, (_, j) => i ? (j ? 0 : i) : j));
                for (let i = 1; i <= word.length; i++) {
                    for (let j = 1; j <= actual.length; j++) {
                        matrix[i][j] = Math.min(matrix[i - 1][j] + 1, matrix[i][j - 1] + 1,
                            matrix[i - 1][j - 1] + (word[i - 1] === actual[j - 1] ? 0 : 1));
                    }
                }
                const distance = matrix[word.length][actual.length];
                if (!best || distance < best.distance) best = { word, matrix, distance };
            }
            const changes = new Map(), gaps = new Map();
            let i = best.word.length, j = actual.length;
            while (i || j) {
                if (i && j && best.word[i - 1] === actual[j - 1] && best.matrix[i][j] === best.matrix[i - 1][j - 1]) {
                    changes.set(tokens[j - 1].index, 'match'); i--; j--;
                } else if (i && j && best.matrix[i][j] === best.matrix[i - 1][j - 1] + 1) {
                    changes.set(tokens[j - 1].index, 'wrong'); i--; j--;
                } else if (i && best.matrix[i][j] === best.matrix[i - 1][j] + 1) {
                    const boundary = j < tokens.length ? tokens[j].index : tokens[j - 1].index + 1;
                    gaps.set(boundary, (gaps.get(boundary) || 0) + 1); i--;
                } else {
                    changes.set(tokens[j - 1].index, 'extra'); j--;
                }
            }
            const result = [];
            const descriptions = { match: '', wrong: '拼写错误', extra: '多写字符' };
            for (let index = 0; index <= raw.length; index++) {
                for (let gap = 0; gap < (gaps.get(index) || 0); gap++) {
                    result.push({ text: '□', kind: 'missing', description: '此处漏写一个字符' });
                }
                if (index < raw.length) {
                    const kind = changes.get(index) || 'match';
                    result.push({ text: raw[index], kind, description: descriptions[kind] });
                }
            }
            return result;
        },

        toggleWordErrors(item) {
            if (!item.total_attempts) return;
            if (!item.errorHistory) item.errorHistory = { expanded: false, loaded: false, loading: false, error: '', items: [] };
            const history = item.errorHistory;
            history.expanded = !history.expanded;
            // Collapsing and expanding again retries a failed load.
            if (history.expanded && !history.loaded && !history.loading) return this.loadWordErrors(item);
        },

        async loadWordErrors(item) {
            const history = item.errorHistory;
            history.loading = true;
            history.error = '';
            try {
                const data = (await axios.get(`${this.apiBaseUrl}/stats/word-errors`, { params: { source_id: item.source_id } })).data.data;
                history.items = data.items.map(record => ({ ...record, inputSegments: this.highlightInput(record.word, record.user_input) }));
                history.loaded = true;
                item.correct_attempts = data.correct_attempts;
                item.total_attempts = data.total_attempts;
            } catch (error) {
                history.error = '无法加载答错记录。';
            } finally {
                history.loading = false;
            }
        },

        renderTrend() {
            const container = document.getElementById('trend-chart');
            if (!container || this.trendEmpty) return;
            // A failed load replaces the page, so a retry gets a fresh container.
            if (this.trendChart?.getDom() !== container) {
                this.trendChart?.dispose();
                // ECharts owns a mutable object graph; Vue proxies break resize layout.
                this.trendChart = Vue.markRaw(echarts.init(container));
            }

            const barColor = '#c8d5cc';
            const lineColor = '#375d4c';
            const dates = this.trendData.map(item => `${Number(item.date.slice(5, 7))}/${Number(item.date.slice(8))}`);

            this.trendChart.setOption({
                animation: false,
                grid: { left: 40, right: 44, top: 16, bottom: 28 },
                tooltip: {
                    trigger: 'axis',
                    axisPointer: { type: 'shadow', shadowStyle: { color: 'rgba(45, 62, 53, .05)' } },
                    // Matches the page's popover style: paper fill, faint outline, soft shadow.
                    backgroundColor: '#fffefb',
                    borderColor: 'rgba(45, 62, 53, .09)',
                    textStyle: { color: '#2d3e35', fontSize: 13 },
                    extraCssText: 'border-radius: 8px; box-shadow: 0 10px 32px rgba(31, 42, 36, .12);',
                    formatter: (params) => {
                        const item = this.trendData[params[0].dataIndex];
                        if (!item.words) {
                            return `${item.date}<br/>未练习`;
                        }
                        return `${item.date}<br/>作答: ${item.words} 次<br/>正确率: ${item.accuracy.toFixed(1)}%`;
                    }
                },
                xAxis: {
                    type: 'category',
                    data: dates,
                    axisTick: { show: false },
                    axisLine: { lineStyle: { color: '#e3e5dd' } },
                    axisLabel: { color: '#5f6b62', fontSize: 12, interval: 4 }
                },
                yAxis: [
                    {
                        type: 'value',
                        minInterval: 1,
                        splitLine: { lineStyle: { color: '#efefea' } },
                        axisLabel: { color: '#5f6b62', fontSize: 12 }
                    },
                    {
                        type: 'value',
                        min: 0,
                        max: 100,
                        interval: 25,
                        splitLine: { show: false },
                        axisLabel: { color: '#5f6b62', fontSize: 12, formatter: '{value}%' }
                    }
                ],
                series: [
                    {
                        name: '作答次数',
                        type: 'bar',
                        data: this.trendData.map((item) => item.words),
                        barMaxWidth: 14,
                        itemStyle: { color: barColor, borderRadius: [3, 3, 0, 0] }
                    },
                    {
                        name: '正确率',
                        type: 'line',
                        yAxisIndex: 1,
                        data: this.trendData.map((item) => item.accuracy),
                        connectNulls: false,
                        symbol: 'circle',
                        symbolSize: 5,
                        lineStyle: { width: 2, color: lineColor },
                        itemStyle: { color: lineColor }
                    }
                ]
            }, true);
        },

        buildCalendarWeeks(calendar) {
            const byDate = new Map(calendar.days.map(day => [day.date, day]));
            const start = new Date(calendar.start_date + 'T00:00:00Z');
            start.setUTCDate(start.getUTCDate() - start.getUTCDay());
            const end = new Date(calendar.end_date + 'T00:00:00Z');
            end.setUTCDate(end.getUTCDate() + 6 - end.getUTCDay());
            const weeks = [];
            for (let cursor = new Date(start); cursor <= end;) {
                const week = [];
                for (let index = 0; index < 7; index++) {
                    week.push(byDate.get(cursor.toISOString().slice(0, 10)) || null);
                    cursor.setUTCDate(cursor.getUTCDate() + 1);
                }
                weeks.push(week);
            }
            return weeks;
        },

        calendarDayClass(day) {
            const field = day.practiced ? 'practiced' : 'due_count';
            const max = this.calendarMaxima[field];
            return [day.practiced ? `calendar-history-${this.calendarLevel(day.practiced, max)}`
                : `calendar-due-${this.calendarLevel(day.due_count, max)}`,
                day.date === this.today ? 'calendar-today' : ''];
        },

        calendarDayHasWords(day) {
            return day.practiced > 0 || day.due_count > 0;
        },

        // Past days only have history and future days only plans (overdue words count on today).
        calendarKinds(date) {
            return date < this.today ? ['practiced'] : date > this.today ? ['due'] : ['practiced', 'due'];
        },

        calendarSummary(date, counts) {
            const labels = { practiced: '已学习', due: '待复习' };
            return this.calendarKinds(date).map(kind => `${labels[kind]} ${counts[kind]} 个词`);
        },

        calendarDayDescription(day) {
            return `${day.date}：${this.calendarSummary(day.date, { practiced: day.practiced, due: day.due_count }).join('，')}`;
        },

        centerCalendar() {
            const scroll = this.$refs.calendarScroll;
            const today = scroll?.querySelector(`[data-date="${this.today}"]`);
            if (today && scroll.scrollWidth > scroll.clientWidth) {
                scroll.scrollLeft += today.getBoundingClientRect().left - scroll.getBoundingClientRect().left - scroll.clientWidth / 2;
            }
        },

        onCalendarKeydown(event, day) {
            const offsets = { ArrowDown: 1, ArrowUp: -1, ArrowRight: 7, ArrowLeft: -7 };
            const selected = new Date(day.date + 'T00:00:00Z');
            const offset = event.key === 'Home' ? -selected.getUTCDay()
                : event.key === 'End' ? 6 - selected.getUTCDay() : offsets[event.key];
            if (offset == null) return;
            event.preventDefault();
            selected.setUTCDate(selected.getUTCDate() + offset);
            const date = selected.toISOString().slice(0, 10);
            this.calendarFocusDate = date < this.calendar.start_date ? this.calendar.start_date
                : date > this.calendar.end_date ? this.calendar.end_date : date;
            this.$nextTick(() => this.$refs.calendarScroll.querySelector(`[data-date="${this.calendarFocusDate}"]`)?.focus());
        },

        calendarLevel(count, maxCount) {
            if (!count) return 0;
            if (maxCount <= 4) return Math.min(4, count);
            const ratio = count / maxCount;
            if (ratio <= 0.25) return 1;
            if (ratio <= 0.5) return 2;
            if (ratio <= 0.75) return 3;
            return 4;
        },

        closeDetailModal() {
            this.stopWordAudio();
            this.audioError = '';
            this.detailModal.visible = false;
            this.detailOpener?.focus();
        },

        beginDetail(values) {
            if (!this.detailModal.visible) this.detailOpener = document.activeElement;
            this.detailModal = { visible: true, loading: true, error: '', items: [], ...values };
            this.$nextTick(() => this.$refs.detailClose?.focus());
        },

        openCalendarWords(day) {
            if (!this.calendarDayHasWords(day)) return;
            const labels = { practiced: '学习记录', due: '复习安排' };
            this.beginDetail({ type: 'calendar', title: day.date,
                subtitle: this.calendarKinds(day.date).map(kind => labels[kind]).join('与'), calendarDate: day.date,
                calendarMode: day.practiced ? 'practiced' : 'due',
                calendarGroups: { practiced: [], due: [] } });
            return this.loadCalendarWords();
        },

        async loadCalendarWords() {
            const modal = this.detailModal;
            modal.loading = true;
            modal.error = '';
            try {
                const response = await axios.get(`${this.apiBaseUrl}/stats/calendar-words`, { params: { date: modal.calendarDate } });
                modal.calendarGroups = response.data.data;
                const groups = modal.calendarGroups;
                modal.subtitle = this.calendarSummary(modal.calendarDate, { practiced: groups.practiced.length, due: groups.due.length }).join(' · ');
                if (!modal.calendarGroups[modal.calendarMode].length) {
                    modal.calendarMode = modal.calendarMode === 'practiced' ? 'due' : 'practiced';
                }
                modal.items = modal.calendarGroups[modal.calendarMode];
            } catch (error) {
                modal.error = '无法加载这一天的单词。';
            } finally {
                modal.loading = false;
            }
        },

        selectCalendarMode(mode) {
            this.detailModal.calendarMode = mode;
            this.detailModal.items = this.detailModal.calendarGroups[mode];
        },

        openVocabularyWords(dimension, group) {
            if (!group.total) return;
            this.beginDetail({
                type: 'vocabulary', title: dimension === 'cefr' ? `${group.value} · ${group.label}` : group.label,
                subtitle: `学习中 / 已掌握 / 总单词数：${this.progressCounts(group)}`,
                dimension, value: group.value, status: 'all', nextOffset: null, total: 0
            });
            return this.loadVocabularyWords();
        },

        async loadVocabularyWords(append = false) {
            const modal = this.detailModal;
            if (append && (modal.loading || modal.nextOffset == null)) return;
            const request = (modal.request || 0) + 1;
            modal.request = request;
            modal.loading = true;
            modal.error = '';
            const offset = append ? modal.nextOffset : 0;
            if (!append) {
                modal.items = [];
                modal.nextOffset = null;
            }
            try {
                const response = await axios.get(`${this.apiBaseUrl}/stats/vocabulary-words`, {
                    params: { dimension: modal.dimension, value: modal.value, status: modal.status, offset, limit: 100 }
                });
                if (modal.request !== request) return;
                const data = response.data.data;
                modal.items = append ? [...modal.items, ...data.items] : data.items;
                modal.total = data.total;
                modal.nextOffset = data.next_offset;
            } catch (error) {
                if (modal.request === request) modal.error = '无法加载单词。';
            } finally {
                if (modal.request === request) modal.loading = false;
            }
        },

        selectVocabularyStatus(status) {
            this.detailModal.status = status;
            return this.loadVocabularyWords();
        }
    }
}).mount('#app');
