# Word Atlas Anki 牌组

完整牌组使用 `D:/me/word-atlas-main` 的词库与媒体，通过 `D:/me/genanki` 的 Python 源码生成。最终名称为 **Word Atlas**。卡片不含图片，只凭文字和读音回忆。

## 成品

文件：`deck/anki_export/word-atlas/Word Atlas.apkg`。

- 从 7,298 条原始词条中剔除 31 条重复项，生成 7,267 条笔记和 7,267 张英→汉新卡。包内无暂停卡。
- 英音 7,263 条，美音和日常例句朗读各 7,267 条，第二例句朗读 1,008 条。共 22,805 个音频文件，另有三个字体及授权文件。
- 成品目录包含 APKG、SHA-256 校验文件、`build-report.json` 和 `CONTENT_LICENSE.md`。成品字节数见报告的 `package_bytes`。

## 分级取卡

Word Atlas 使用单一牌组。完整构建按 SourceId 对各级词池排序，再用固定种子打乱。每组开始时按还有词的最低等级确定配额，取完后打乱组内顺序，按该顺序创建笔记并写入连续的新卡位置 1–7,267。各级配额如下。

| 起始等级 | A1 | A2 | B1 | B2 | C1 | C2 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A1 | 5 | 4 | 3 | 2 | 1 | 0 |
| A2 | 0 | 6 | 5 | 3 | 1 | 0 |
| B1 | 0 | 0 | 7 | 5 | 2 | 1 |
| B2 | 0 | 0 | 0 | 9 | 5 | 1 |
| C1 | 0 | 0 | 0 | 0 | 12 | 3 |
| C2 | 0 | 0 | 0 | 0 | 0 | 15 |

某级不足时，由剩余最低等级依次补齐。例如第 157 组为 2、7、3、2、1、0。最后一组有 7 张，共 485 组。这里的配额按连续 15 张新卡计算，某天少学时下次接着取。复习仍由 Anki 调度，学习成绩不会改变预排顺序。话题和 CEFR 均保留标签，CEFR 是词库估计分级。

**手机从头学习**时，先备份旧集合。在没有旧 Word Atlas 笔记的集合里导入，勾选导入牌组选项和学习进度（如有），以保留包内位置。核对每日新卡 15 张、按位置升序收集、按收集顺序显示、先复习后新卡。也可在电脑导入后同步到手机。相同 GUID 的旧卡可能保留原位置及进度，直接覆盖导入不会移除旧卡。

## 数据与卡片

源数据为 `data/word-atlas.json`，格式参考源仓库 `docs/dataset.md`；媒体位于 `dist/atlas/`。`audio/ex2/` 实际有 1,011 条第二例句音频，源格式文档尚未描述，生成器按文件存在性处理。

7,298 条词库的筛选依据见 [变体核对清单](word-atlas-variant-audit.md)。实际生成共同应用 [本地修订表与更新说明](../../deck/data/word-atlas-revisions/README.md)：原词库不改动，新 APKG 跳过 31 条重复项及其音频，48 条改写词头、英文语境及提示，SourceId、模型 ID、GUID 保持不变。旧集合的修订工具仍会标记和暂停重复项。服务器识别 `word_atlas::excluded` 标签，从统计词库和练习池同时排除；暂停的非过滤词（例如 leech）仍按原有规则同步。

| 词库字段 | 卡片表现 |
| --- | --- |
| `id` / `w` | 源 id / 词头；GUID 根据源 id 固定，便于更新 |
| `uk` / `us` | 独立音标与 Anki 原生音频控件 |
| `senses` | 首义项突出，其他义项直接展示词性与中英文释义 |
| `ex[0]` / `ex[1]` | 日常 / 雅思双语例句，目标词精确匹配加粗；中文译文默认折叠，朗读按媒体有无显示 |
| `col` / `tip` | 常用搭配、中文译文及用法提醒 |
| `fam` / `syn` / `ant` / `note` | 原始数据与稳定字段保留，不在卡面展示 |
| `topic` / `cefr` | 融入词头或题面，不另设顶部栏与横线 |

仅生成英→汉卡：正面显示词头、英美音标与播放按钮，回忆中文释义。背面保留全部义项、双语例句、搭配与用法提醒；“在语境里记住”先显示英文例句，中文译文默认折叠，可通过“查看中文”逐条展开。卡面移除品牌标题、引导语、页脚及“再多学一点”。

英文词头、释义、例句、搭配、词性和音标统一使用 Comic Sans MS，缺少时回退 Segoe UI、Arial 和系统无衬线字体。词头采用正常字重、自然字距，便于辨认拼写。卡片采用响应式 HTML/CSS；中文译文使用原生 `details` / `summary` 折叠，不依赖 JavaScript 或联网字体。媒体按 `wa_<id>_uk.mp3`、`wa_<id>_us.mp3`、`wa_<id>_ex.mp3`、`wa_<id>_ex2.mp3` 扁平命名，避免 Anki 中相同 basename 覆盖。已文档化媒体同时校验索引位与文件；缺失媒体省略。

## 重新生成

应用（Windows 与 Android）通过 `scripts/export_desktop_media.py` 单独生成 `cijian-media.zip`，只包含英美单词读音（不含两类例句朗读）、SourceId/文件名清单及授权，不生成逐文件 SHA 或整包 `.sha256`。无需生成 APKG，资源不随桌面安装包，首次设置时与服务器配置一起选择本地 ZIP 导入，之后可更换；没有下载功能。两种导出共用 `generate_word_atlas.media_report` 的选择与命名规则，见 [独立媒体资源包](../desktop/MEDIA.md)。

以下命令在本机的仓库根目录执行，使用本地 Python 虚拟环境；测试约定见 `AGENTS.md`。

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r deck/requirements-word-atlas.txt
.venv/Scripts/python.exe -X utf8 deck/scripts/generate_word_atlas.py
```

默认即生成完整牌组。`--all` 保留为兼容参数；可通过 `--source`、`--genanki-source`、`--output` 和 `--deck-name` 覆盖输入路径、输出目录和牌组名称。生成不调用 AI，也不修改源仓库。

本机缺少源仓库时，可复用以前完整导出留下的 `entries.json`、`build-report.json`、平铺音频、字体和授权。该模式沿用已修订的词条和录音，重新过滤重复项并使用当前模板，不重复应用词头改写。输出目录须与输入目录分开。本次构建使用以下命令。

```powershell
.venv/Scripts/python.exe -m pip install --no-deps --target .venv/atlas-build genanki==0.13.1
.venv/Scripts/python.exe -X utf8 deck/scripts/generate_word_atlas.py --from-export apkg-generator/anki_export/word-atlas --genanki-source .venv/atlas-build
```

已有完整文件只更新学习计划、名称和描述时，使用：

```powershell
.venv/Scripts/python.exe -B -X utf8 deck/scripts/generate_word_atlas.py --update-study-plan
```

该命令只更新集合元数据和校验文件，保留原有卡片位置、方向及媒体。更换取卡顺序、剔除重复项需要完整生成。

完整生成会写出词条、CSS、字体和授权文件。源仓库模式还会复制音频，复用导出模式直接读取输入目录的音频。`build-report.json` 记录实际入包顺序、各级词数、跳过数量、配额、随机种子和媒体清单。

模型 ID、牌组 ID 和 GUID 沿用已经导出的版本，便于更新。如果客户端已导入早期小牌组，可能保留原名称或已存在卡片的位置；可在 Anki 中改名并移动卡片。

重新导入不会自动清除客户端已有的汉→英卡片。若已导入旧双向版，在 Anki 的卡片模板编辑器中选择 **中→英 · 表达回忆**，通过选项菜单移除该卡片类型，再导入新包。移除时保留笔记本身，以保留英→汉卡片及其学习进度。旧词表模型对应的反向模板名为 `Reverse`。

## 导入与学习

牌组和选项组均名为 **Word Atlas**，牌组描述为空。音频仍按需播放，名称不附加播放方式。完整授权保留在包内 `_wa_content_license.txt`、输出目录 `CONTENT_LICENSE.md` 和本项目文档中。

每日 15 张的预设固定使用 ID `1958430019`，与旧版「Word Atlas · 手动播放」的 `1958430018` 分开。完整生成和 `--update-study-plan` 都将牌组指向新 ID，构建报告的 `study_plan.preset_id` 可用于核对。后续重建沿用该 ID，牌组 ID、模型 ID 和笔记 GUID 保持不变。

学习时间按用户提供的 **07:00、17:00、23:00** 设置：

| 时间 | 学习安排 |
| --- | --- |
| 07:00 早上通勤 | 先完成到期旧卡，再学当天新卡；每天新卡额度为 15 张 |
| 17:00 下午通勤 | 处理当时实际到期的学习卡与复习卡，不强制重复早上的全部新词 |
| 23:00 睡前 | 清理当时实际到期的卡片；没有到期卡时无需额外刷一轮 |

推荐配置以 Anki 官方手册和 FSRS 教程为基准：学习/重学步骤应能在同一天完成、数量尽量少，长期调度交给 FSRS。Word Atlas 使用以下设置：

| 设置 | 值 | 实际效果 |
| --- | --- | --- |
| 初学步骤 | `10m` | 新卡答错并选择“重来”后约 10 分钟再测；已经会并选择“良好”时不强制当天重复多轮，由 FSRS 安排后续间隔 |
| 遗忘重学步骤 | `10m` | 复习卡遗忘后先进行一次短时巩固，成功后回到 FSRS 长期调度 |
| 难记阈值 | 8 次 lapse | 只统计已进入复习阶段后选择“重来”的遗忘；达到阈值时给笔记添加 `leech` 标签 |
| 难记处理 | 暂停卡片 | 立即停止无效重复；检查释义是否过宽、补充助记或语境，确认可以继续后再解除暂停 |
| FSRS 目标保留率 | 建议从 `0.90` 起步 | 到期时目标约九成可回忆；提高会缩短所有间隔并快速增加工作量，降低则减少工作量但增加遗忘 |

完全忘记时应选择“重来”，能回忆但明显费力时才选择“困难”。把遗忘误报为“困难”会让 FSRS 高估记忆状态。初学/重学步骤按实际答题时刻计时，不是固定时刻提醒；`10m` 后没有继续学习也不会丢失卡片，下次打开 Anki 时仍会作为逾期卡出现。

FSRS 开关、目标保留率和优化参数属于客户端个人调度设置，APKG 不强制覆盖。首次使用建议启用 FSRS 并保留 `0.90`；积累个人复习历史后约每月优化一次参数。若年轻卡片的实际保留率持续明显低于目标，才考虑增加一个 `2h` 或 `4h` 的同日步骤，不要预先恢复 `10h/6h` 等多轮固定步骤。参考：[Anki Deck Options](https://docs.ankiweb.net/deck-options.html)、[Anki Leeches](https://docs.ankiweb.net/leeches.html) 与 [FSRS 教程](https://github.com/open-spaced-repetition/fsrs4anki/blob/main/docs/tutorial.md)。

旧卡排在新卡前，新卡按位置升序收集、按收集顺序排列。复习上限设为 9,999，作为避免隐藏到期旧卡的高上限，**不是每天的任务量**。每词只有一张英→汉卡，每天 15 张新卡最多对应 15 个新词。已毕业的旧卡继续按原有调度复习；新的 `10m` 重学步骤只在后续遗忘时使用。

已有牌组可直接导入更新后的 APKG，勾选「导入牌组选项」。检查牌组选项顶部是否选中 **Word Atlas**、每日新卡上限是否为 15、初学和遗忘重学步骤是否均为 `10m`。若仍选中「Word Atlas · 手动播放」，在下拉框切换到 **Word Atlas**，保存后同步到手机。只改旧预设名称不会切换配置。无需删除牌组或重置学习进度。

排序字段依据 Anki 的 [选项定义](https://github.com/ankitects/anki/blob/main/proto/anki/deck_config.proto) 和 [旧版 JSON 兼容层](https://github.com/ankitects/anki/blob/main/rslib/src/deckconfig/schema11.rs) 写入；同时保留旧调度器的“新卡最后”配置。

## 验证

```powershell
.venv/Scripts/python.exe -X utf8 -m unittest discover -s deck/tests -p 'test_*.py' -v
```

测试覆盖内容转义、模板、媒体引用、各组配额、过渡和尾组、重复项剔除、GUID、新卡位置及原地更新元数据时的数据保留。包级测试优先使用本机源仓库，也支持上述本地导出和 genanki 安装目录。缺少输入时明确跳过包级测试。
