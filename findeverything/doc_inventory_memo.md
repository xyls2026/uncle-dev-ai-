# DocInventory 项目管理备忘录 (Project Dev Memo)

> **[AI 智能体系统指令 / SYSTEM INSTRUCTIONS FOR AGENT]**
>
> 1. **语言偏好 (Language Preference)**
>    - 所有沟通、解释、反馈默认使用中文。
>
> 2. **上下文加载 (Context Loading)**
>    - 当用户提供本文件时，应将本备忘录视为当前项目状态的优先参考。
>    - 开始执行改动前，先读取核心代码文件并核对实际逻辑是否与本文档一致。
>
> 3. **关键讨论记录协议 (Technical Discussion Log Protocol)**
>    - 当对话涉及重大技术决策时，主动询问用户：
>      - "本次对话涉及关键决策，是否需要增量更新到技术探讨备忘录？"

---

**最后更新时间**: 2026-03-10  
**当前版本**: DocInventory v1.2（清理链路修复与系统残留收敛）  
**项目定位**: Windows 文档资产盘点与痕迹分析工具（面向 Win10/11）

## 快速导航

- 开发状态与计划（当前文档）: [doc_inventory_memo.md](doc_inventory_memo.md)
- 技术探讨与决策依据: [doc_inventory_tech_log.md](doc_inventory_tech_log.md)
- 历史项目归档: [archive_doctracecleaner/](archive_doctracecleaner/)

---

## 1. 项目目标与边界

### 1.1 项目背景
- 前置项目 DocTraceCleaner v3.0 已完成，用于清理文档痕迹
- 用户需求：在清理之前，先彻底摸底"我到底有哪些文档"
- 定位：DocTraceCleaner 的前置工具，资产盘点 → 决策 → 清理

### 1.2 项目目标
- 扫描系统中所有符合条件的文档文件
- 按文件类型分组统计（复用 DocTraceCleaner 的 16 组扩展名配置）
- 分析文档在各系统位置留下的痕迹（注册表/Recent/Jump Lists/浏览器/回收站）
- 生成可读报告（CSV/HTML/JSON）
- 支持 GUI 与 CLI 双入口

### 1.3 安全边界（必须遵守）
- 只读操作，不删除/修改任何文件
- 不访问文档内容（仅扫描路径/元数据）
- 不影响系统可用性
- 报告中不包含文档内容片段

### 1.4 设计原则
- 复用现有配置（doc_extensions.py 的扩展名分组）
- 与 DocTraceCleaner 松耦合（可独立运行，也可作为前置步骤）
- 渐进式功能：先实现核心扫描，再扩展痕迹分析

---

## 2. 功能分层规划

### 第一层：文件系统扫描（核心，优先实现）
- 按扩展名组扫描指定目录
- 默认扫描范围：用户目录、桌面、下载、文档、OneDrive
- 输出：路径、大小、创建时间、修改时间、所属分组
- CLI 支持 `--groups`、`--output`、`--format` 参数

### 第二层：痕迹关联分析（复用清理模块的发现逻辑）
- 注册表痕迹：RecentDocs/OpenSavePidlMRU 中引用了哪些文档
- 文件系统痕迹：Recent .lnk/Jump Lists 指向哪些文档
- 浏览器痕迹：下载记录中有哪些文档
- 回收站痕迹：回收站中有哪些文档
- 反向分析：哪些痕迹指向已不存在的文档（幽灵痕迹）

### 第三层：元数据分析（可选高级功能）
- 提取 Office/PDF 元数据：作者、公司、标题
- 关键词扫描：按用户定义的敏感词匹配文件名
- 依赖：python-docx/openpyxl/PyPDF2 等

---

## 3. 代码结构（规划）

```
findeverything/
├── doc_inventory_memo.md      # 项目管理备忘录（当前文件）
├── doc_inventory_tech_log.md  # 技术探讨备忘录
├── doc_extensions.py          # 扩展名配置（从归档复制，共享）
├── doc_scanner.py             # 文件系统扫描器
├── trace_analyzer.py          # 痕迹关联分析器
├── report_generator.py        # 报告生成器（CSV/HTML/JSON）
├── main.py                    # CLI 入口
├── gui_main.py                # GUI 入口
├── utils.py                   # 工具函数
├── reports/                   # 报告输出目录
└── archive_doctracecleaner/   # DocTraceCleaner 归档
```

---

## 4. 开发记录（按日期）

### 2026-02-27（项目启动 + 第一层实现）

- [规划] 确定项目定位与目标
  - 背景：用户希望在清理痕迹前先摸底文档资产
  - 定位：DocTraceCleaner 的前置工具
  - 价值：资产盘点 → 决策 → 清理 形成闭环

- [架构] 确定三层功能规划
  - 第一层：文件系统扫描（优先实现）
  - 第二层：痕迹关联分析
  - 第三层：元数据分析（可选）

- [归档] DocTraceCleaner v3.0 已归档
  - 路径：archive_doctracecleaner/
  - 状态：可作为参考，暂不删除

- [实现] 第一层：文件系统扫描器
  - 新增 `doc_extensions.py`：16 组文件类型配置（继承自 DocTraceCleaner）
  - 新增 `doc_scanner.py`：文件系统扫描核心
    - 支持按扩展名组扫描
    - 默认扫描目录：桌面/下载/文档/OneDrive
    - 跳过符号链接/重解析点（安全防护）
    - 支持排除目录（node_modules/.git 等）
    - 进度回调支持
  - 新增 `report_generator.py`：报告生成器
    - CSV 格式（带摘要注释）
    - JSON 格式（结构化数据）
    - 控制台摘要（分组统计/最大文件/目录分布）
  - 新增 `main.py`：CLI 入口
    - `--list-groups`：列出所有文件类型组
    - `--groups`：指定扫描类型
    - `--all-groups`：扫描所有类型
    - `--scan-dirs`：指定扫描目录
    - `--all-drives`：扫描全部本地驱动器
    - `--format csv|json|both`：输出格式
    - `--top-files N`：显示最大的 N 个文件
    - `--show-dirs`：显示目录分布

- [验证] 功能测试通过
  - `--list-groups` 正常列出 16 个分组
  - 扫描 office,pdf：1,864 文件，2.7GB，耗时 4 秒
  - 扫描 text：19,523 文件，191MB，耗时 7 秒
  - CSV/JSON 报告生成正常

- [实现] 第二层：痕迹关联分析器
  - 新增 `user_enum.py`：Windows 用户枚举模块
    - 通过注册表枚举系统用户
    - 自动获取用户配置文件路径
  - 新增 `trace_analyzer.py`：痕迹分析核心
    - 注册表痕迹：RecentDocs / OpenSaveMRU / Office MRU
    - 文件系统痕迹：Recent .lnk / Jump Lists / 回收站
    - 浏览器痕迹：Chrome / Edge / Brave / Firefox
    - 支持按文件扩展名过滤
    - 幽灵痕迹检测（指向已删除文件）
  - 更新 `main.py`：新增痕迹分析 CLI 参数
    - `--trace`：扫描文件 + 分析痕迹
    - `--trace-only`：仅分析痕迹
    - `--no-registry`：跳过注册表分析
    - `--no-browser`：跳过浏览器分析

- [验证] 第二层功能测试通过
  - 痕迹分析：248 条记录，0.45 秒完成
  - 幽灵痕迹检测：167 条（67%）
  - 来源分布：浏览器 153，最近文件 54，跳转列表 40，注册表 1
  - 支持 --trace 和 --trace-only 两种模式

- [实现] GUI 图形界面
  - 新增 `gui_main.py`：完整图形界面（约 750 行）
    - tkinter 实现，与 DocTraceCleaner 风格一致
    - 文件类型分组勾选面板（16 组 + 全选/默认/全不选）
    - 痕迹分析选项（注册表/文件系统/浏览器/系统可独立开关）
    - 移动设备痕迹范围：只看当前连接设备 / 包含历史外设记录
    - 搜索过滤功能：在结果列表中快速定位文件名
    - 主操作按钮：扫描文件 / 分析痕迹
    - 清理按钮：模拟清理 / 执行清理（完成后自动验证） / 清理移动设备痕迹
    - 默认扫描范围不是全盘：默认只扫桌面/下载/文档/OneDrive，勾选其他盘符后再递归扫描 D/E/U 等盘根目录
    - 支持导出 CSV / JSON 报告
    - 三标签页结果展示：运行日志 / 文件列表 / 痕迹列表
    - TreeView 展示文件和痕迹详情
  - 启动方式：`python gui_main.py`

- [实现] 第三轮增强
  - 补全痕迹源：
    - Office Recent 文件夹痕迹
    - Windows Search 索引数据库
    - 缩略图缓存（thumbcache）
    - Prefetch 预读取文件
  - 新增 `trace_cleaner.py`：痕迹清理模块
    - 集成 DocTraceCleaner 清理功能
    - 支持模拟运行（dry_run）
    - 注册表自动备份
    - 延迟加载避免导入冲突
  - GUI 增强：
    - 搜索过滤功能
    - 模拟清理 + 执行清理后自动验证
    - 清理前后痕迹对比验证

- [修复] GUI 文件列表显示为空 Bug
  - 问题：扫描完成后 `_on_scan_done` 方法访问了不存在的属性
    - `result.total_files` → 应为 `len(result.files)`
    - `result.duration_seconds` → 应为 `result.scan_time_seconds`
  - 原因：`ScanResult` 类与 GUI 代码属性名不一致
  - 修复：统一使用正确的属性名

- [增强] GUI 文件列表交互功能
  - 双击文件：直接打开文件（使用系统默认程序）
  - 右键菜单：
    - 打开文件
    - 在资源管理器中显示（定位到文件位置）
    - 复制路径
  - 痕迹列表也支持同样的右键操作

- [优化] GUI 布局调整
  - 目标：结果展示区最大化，控制区紧凑化
  - 调整项：
    - 标题区：精简为单行
    - 文件类型选择：从 2 列改为 4 列（高度减半）
    - 痕迹来源选项：从 2 行改为单行横排
    - 结果展示区：移除固定高度，自动填充剩余空间
    - 列宽度：优化比例，路径列更宽
    - 状态栏：添加"双击打开 | 右键定位"提示

### 2026-02-28（功能增强 - 高优先级改进）

- [修复] 痕迹列表中文乱码问题
  - 问题：Jump List / Recent .lnk 文件中的中文路径显示为乱码
  - 原因：直接从二进制数据提取路径，编码处理不完善
  - 方案：
    - .lnk 文件：优先使用 COM 接口（win32com.shell）解析
    - Jump List：优先 UTF-16LE 解码，fallback 到 UTF-8
    - 增加乱码检测函数 `_is_garbled_path()`，自动跳过无效路径
  - 验证：中文路径显示正常，乱码路径被过滤

- [新增] U盘/移动存储痕迹专项清理功能
  - 背景：用户核心需求是清理外部存储设备的访问痕迹
  - 实现：
    - `trace_analyzer.py` 新增：
      - `_get_removable_drives()`：检测当前可移动设备（U盘/移动硬盘/光驱）
      - `_get_usb_logical_drives()`：WMI 检测 USB 接口存储设备
      - `is_removable_path(path, include_historical)`：判断路径是否属于外部设备
    - `trace_cleaner.py` 新增：
      - `clean_removable_traces()`：专项清理可移动设备痕迹
      - 痕迹去重（避免重复清理）
      - 节流日志输出（每25条输出一次，防止UI卡顿）
    - `TraceAnalysisResult` 新增 `removable_traces` 字段
  - GUI：新增"U盘痕迹专项清理"按钮
  - 覆盖设备类型：
    - DRIVE_REMOVABLE（U盘/SD卡/读卡器）
    - DRIVE_FIXED + USB接口（移动硬盘）
    - DRIVE_CDROM（光驱/光盘）

- [新增] 移动设备痕迹范围切换
  - 背景：用户有时需要清理"当前未插入但历史上使用过"的设备痕迹
  - 实现：
    - 只看当前连接设备：只识别当前仍连接的 U 盘/光驱/移动硬盘路径
    - 包含历史外设记录：识别所有非系统盘（C:）的路径，覆盖历史上所有外部设备
  - GUI：新增单选按钮 "移动设备痕迹范围: 只看当前连接设备 / 包含历史外设记录"
  - 技术细节：
    - 历史模式只排除系统盘（通过 `%SystemDrive%` 环境变量获取）
    - 这确保即使历史U盘使用过的盘符现在被本地硬盘占用，痕迹仍能被识别

- [修复] 移动硬盘识别问题
  - 问题：部分USB移动硬盘被Windows标记为 DRIVE_FIXED，导致未被识别
  - 方案：增加 WMI 查询（通过 PowerShell 执行），检测 USB 接口设备
  - 代码：`_get_usb_logical_drives()` 使用 Win32_DiskDrive + Win32_LogicalDisk 关联查询

- [优化] 清理过程UI卡顿问题
  - 问题：大量痕迹（数百条）清理时GUI无响应
  - 原因：每条痕迹都向UI队列发送日志，更新过于频繁
  - 方案：
    - 清理前对痕迹进行去重（按 source+detail 组合）
    - 日志输出节流（每25条输出一次进度）
    - 保持关键操作（删除确认/错误）的即时输出

- [增强] GUI 自定义扫描目录功能
  - 新增"扫描目录"设置面板
  - 支持切换"使用自定义目录"模式
  - 添加目录/清空目录/查看目录 三个操作按钮
  - 默认使用桌面/下载/文档/OneDrive，可自定义添加任意目录

- [优化] 列表分页显示
  - 文件列表和痕迹列表支持分页（每页 500 条）
  - 上一页/下一页导航按钮
  - 显示当前页码和总条数
  - 解决大量数据时 TreeView 性能问题

- [修复] 搜索过滤标签页同步
  - 绑定 `<<NotebookTabChanged>>` 事件
  - 切换标签页时自动应用搜索过滤
  - 搜索关键词在文件列表和痕迹列表间同步生效

- [改进] Jump Lists 痕迹分析
  - 新增 `_extract_paths_from_jumplist()` 函数
  - 从 Jump List 二进制数据中提取实际文件路径
  - 支持 UTF-16LE 和 UTF-8 两种编码解析
  - 正则匹配 Windows 路径格式
  - 现在能显示具体的文件路径而非仅扩展名

- [增强] Windows Search 索引分析
  - 使用 PowerShell + OleDB/ADO 查询 Windows Search 索引
  - 通过 `Search.CollatorDSO` 提供程序访问 SystemIndex
  - 提取索引中的文档文件路径
  - 超时保护（10秒）+静默失败处理

### 2026-03-02（扫描范围健壮性修复）

- [修复] 默认扫描范围在不同磁盘拓扑下可能遗漏
  - 背景：用户反馈部分机器在 GUI/CLI 下看起来未覆盖 C 盘以外目录，且单盘/多盘环境差异较大
  - 问题：默认扫描原本以用户常用目录为主，若盘符结构变化，存在遗漏风险
  - 方案：
    - `main.py`：默认扫描改为“常用目录 + 全部非系统盘”；若未检测到非系统盘，自动补系统盘根目录
    - `gui_main.py`：同步相同策略，并在界面提示“单盘自动补系统盘根目录”
    - `doc_scanner.py`：`quick_scan()` 同步策略，`get_all_local_drives()` 扩展为返回当前可用驱动器（固定盘/可移动盘/光驱/RAM盘）
  - 影响范围：CLI 默认扫描、GUI 默认扫描、快捷扫描接口
  - 验证结果：在当前环境识别到 `D:\`、`E:\` 并自动纳入默认扫描目录；单盘环境可自动回退系统盘根目录避免遗漏

### 2026-03-07（Bug 修复 + 工程规范整理）

- [修复] GUI 缺少导出入口
  - 问题：`action_export_csv()` / `action_export_json()` 方法已实现，但 `_build_ui()` 中没有对应按钮，用户无法通过 GUI 导出报告
  - 根因：2026-03-06 的记录中移除了导出按钮，但导出属于核心功能，不应隐藏
  - 方案：在操作按钮行补充「导出CSV」「导出JSON」按钮
  - 决策更新：撤销 2026-03-06 移除导出按钮的决定

- [修复] 版本号不一致
  - 问题：`gui_main.py` 标题写 `v1.0`，`report_generator.py` JSON 元数据写 `0.1`
  - 修复：统一为 `v1.1`

- [修复] 验证完成后绕过分页机制
  - 问题：`_on_verify_done` 直接手动向 TreeView 插入前 1000 条，绕过了 `_refresh_traces_tree()` 的分页/搜索逻辑，导致验证后分页和过滤均失效
  - 修复：改为 `self.traces_page = 0` + `_refresh_traces_tree()` 走统一渲染路径

- [修复] 搜索过滤计数不准确 + 搜索覆盖列不足
  - 问题1：`_filter_files_tree` / `_filter_traces_tree` 在显示满 1000 条时 `break`，`matched` 计数也随之截断，状态栏显示「匹配 1000/总数」是错误的
  - 修复：先遍历全量数据统计真实 `matched`，前 1000 条写入 TreeView；若实际 > 1000 则额外提示「（显示前 1000）」
  - 问题2：文件搜索只匹配路径，痕迹搜索只匹配路径+类别，覆盖面窄
  - 修复：文件列表额外匹配扩展名/分组；痕迹列表额外匹配来源/扩展名

- [修复] `main.py` 重复导入 `datetime`
  - `export_traces_to_csv()` 函数体内有 `from datetime import datetime`，而文件顶部已全局导入
  - 删除函数内冗余导入

- [修复] `trace_analyzer.py` 未使用的 `import subprocess`
  - `analyze_office_recent()` 函数体内导入了 `subprocess` 但从未使用
  - 删除该冗余导入

- [修复] Chromium 历史数据库重复分析
  - 问题：先遍历所有子目录收集 History 文件，然后又无条件追加 `<base>/History`。若 Default Profile 目录已在遍历中命中，同一数据库被解析两次，导致痕迹重复记录
  - 修复：引入 `seen_history_paths` 集合（`os.path.normcase` 标准化后去重），跨 Profile 目录防止重复

- [修复] 历史模式下可移动路径误判本机固定盘
  - 问题：`is_removable_path(..., include_historical=True)` 把所有非系统盘路径都标记为可移动设备，本机 D:/E: 数据盘被误判为 U 盘痕迹
  - 修复：调用 `_get_fixed_drives()` 获取当前固定盘列表，历史模式中排除已确认的固定盘盘符
  - 新逻辑：非系统盘 **AND** 非当前固定盘 → 视为历史外接盘痕迹
  - 注：此修复是对 TI-20260228-02 结论的局部修订，详见技术日志

- [新增] 工程规范文件
  - `.gitignore`：忽略 `logs/`、`reports/`、`backups/`、`__pycache__/`、`*.pyc`、冲突副本（`*-DESKTOP-*.py`）
  - `requirements.txt`：文档化可选依赖 `pywin32>=306`（用于 COM 解析 .lnk，提升中文路径准确率）

### 2026-03-10（清理链路排障 + 系统残留收敛）

- [修复] 清理后自动验证未实际执行
  - 现象：清理完成后，痕迹列表里仍显示大量“已删除”旧痕迹；用户执行“扫描文件”后再看痕迹列表，会误以为这些痕迹是扫描动作重新制造出来的
  - 根因：`gui_main.py` 在 `_on_clean_done()` 中直接调用 `_start_verify_clean()`，但此时后台任务对应的 `done` 队列消息尚未把 `self.running` 置回 `False`，导致 `_thread_run()` 直接返回，自动验证线程从未真正启动
  - 修复：改为 `self.root.after(300, ...)` 延迟启动验证，确保 UI 先处理完 `done` 消息，再执行清理后复查
  - 结果：清理后的痕迹列表会被真实复查结果覆盖，不再长期停留在清理前快照

- [修复] 归档清理模块导入兼容性缺失
  - 问题：`archive_doctracecleaner` 中的注册表与浏览器清理模块导入工作区根模块时，缺少旧版兼容函数，导致清理器在导入阶段直接失败
  - 修复：
    - `user_enum.py` 补回 `load_user_hive()` / `unload_user_hive()` 兼容入口
    - `doc_extensions.py` 补回 `build_sql_like_disjunction()` / `build_sql_like_params()`
  - 结果：注册表 / 浏览器清理恢复可执行，不再出现“只清理 5 条”的假象

- [修复] 浏览器清理成功数虚高
  - 问题：Chromium History 在临时数据库内删除成功后，若最终 `os.replace()` 因浏览器占用失败，代码仍把临时删除数计入“已清理”
  - 修复：`archive_doctracecleaner/browser_cleaner.py` 改为只有替换回原数据库成功后才累计 `cleaned`
  - 结果：清理统计改为真实值，避免“日志显示 476 条已清理，实际仍残留”的误导

- [增强] 实际清理前自动处理浏览器占用
  - `trace_cleaner.py` 新增浏览器进程检测与关闭能力：`get_running_browsers()` / `kill_browser_processes()`
  - `gui_main.py` 在执行清理前自动提示：关闭浏览器继续 / 跳过浏览器 / 取消返回
  - 当前效果：Edge 下载记录可在 GUI 内直接清掉，不再要求用户手动先退出浏览器

- [增强] 系统残留清理链路补齐
  - `trace_cleaner.py` 新增 Prefetch 清理能力，并纳入 `clean_system_traces()`
  - `gui_main.py` 的系统缓存弹窗同步改为“缩略图缓存 + Prefetch”，Search 索引仍独立确认
  - 实测结果：本轮将残留从 27 条压缩到 9 条，已清掉 `Windows Search` 与 `Prefetch`

- [诊断] 当前仅剩 Explorer 锁定的缩略图缓存
  - 实时复查结果：残留 9 条，全部来自 `thumbcache` / `iconcache`
  - 根因：资源管理器持有文件锁，普通删除会遇到 `PermissionError`
  - 当前结论：若需归零，需重启 `Explorer` 或重启 / 注销后再清理

### 2026-03-06（系统缓存清理入口补齐）

- [调整] 清理交互进一步收敛
  - ~~移除 GUI 中的"导出 CSV / 导出 JSON"按钮~~（此决定已于 2026-03-07 撤销，导出按钮已补回）
  - 不再保留独立“系统缓存”按钮，改为在“模拟清理 / 执行清理”时按需询问是否连同处理系统缓存
  - 目标：减少首屏按钮数量，保持默认路径简洁

- [实现] 系统缓存专项清理能力
  - 缩略图缓存：清理各用户 `thumbcache_*.db` / `iconcache_*.db`
  - Windows Search 索引：在管理员权限下停止 `WSearch` 服务，删除 `Windows.edb` 并重新启动服务触发重建
  - 保持不处理 Prefetch（仍只做分析展示）

- [交互约定]
  - 普通清理仍是默认入口
  - 若已勾选“系统缓存”分析项，在点击“模拟清理 / 执行清理”时：
    - 先询问是否连同处理缩略图缓存
    - 实际清理时再询问是否顺带重建 Windows Search 索引

- [明日继续操作（最简）]
  1. 正常启动 GUI
  2. 先点“模拟清理”确认常规痕迹范围
  3. 若已勾选“系统缓存”，按弹窗选择是否连同处理缩略图缓存 / Search 索引
  4. 做“执行清理”处理常规项（Office/Recent/Jump Lists/浏览器）以及你确认的系统缓存项
  5. 若要重建 Search 索引，请以管理员权限运行 GUI
  6. 执行清理后程序会自动验证，确认常规痕迹和系统缓存痕迹是否下降

- [注意事项]
  - 缩略图缓存删除后会自动重建，短时卡顿属预期
  - Search 索引重建期间搜索会一过性变慢，不影响原文件数据

---

## 5. 当前系统状态

### 5.1 开发阶段
- **当前阶段**: 功能完整，进入维护期 | 当前版本 **v1.2**

### 5.2 已实现功能
- ✅ 按扩展名组扫描文件系统
- ✅ 默认目录 + 自定义目录支持
- ✅ 默认扫描范围说明已明确
  - 默认只扫桌面 / 下载 / 文档 / OneDrive
  - 勾选“默认同时扫描其他盘符”后，会递归扫描 D:/E:/U: 等非系统盘根目录
  - 若文件位于其他位置，需切换到自定义目录模式手动添加
- ✅ 默认多盘覆盖策略（常用目录 + 非系统盘；单盘自动补系统盘根目录）
- ✅ CSV/JSON 报告输出
- ✅ 控制台摘要（分组统计、最大文件）
- ✅ CLI 完整参数支持
- ✅ 注册表痕迹分析（RecentDocs/OpenSaveMRU/Office MRU）
- ✅ 文件系统痕迹分析（Recent .lnk/Jump Lists/Office Recent/回收站）
- ✅ 浏览器痕迹分析（Chrome/Edge/Brave/Firefox）
- ✅ 系统痕迹分析（Windows Search/缩略图缓存/Prefetch）
- ✅ 浏览器清理前自动检测并关闭占用进程（Chrome/Edge/Brave/Firefox）
- ✅ 系统痕迹清理（缩略图缓存 / Windows Search / Prefetch）
- ✅ 幽灵痕迹检测（指向已删除文件的痕迹）
- ✅ 痕迹分析报告导出（CSV 格式）
- ✅ GUI 图形界面
  - 文件类型勾选
  - 文件扫描 / 痕迹分析
  - 搜索过滤功能（多列匹配：路径/扩展名/分组/来源/类别；正确计数全量匹配；标签页同步）
  - TreeView 结果展示（分页显示、每页500条）
  - 双击打开文件 / 右键定位到文件位置
  - 自定义扫描目录（添加/清空/查看）

### 5.3 当前已知限制（2026-03-10）
- `Windows Search` 重建是异步过程，执行后不会立刻在下一次分析中完全归零
- `thumbcache_*.db` / `iconcache_*.db` 常被 `Explorer.exe` 锁定，普通清理可能失败
- 当前实测剩余 9 条均为缩略图缓存，不再包含浏览器、Search 或 Prefetch 残留
- “执行清理后自动验证”竞态问题已修复；若后续再出现“清理后列表没变”，应优先检查日志里是否出现“验证清理效果 / 清理后痕迹数”两类输出
- 下一步若继续收敛到 0，应优先考虑“重启 Explorer 后删除缩略图缓存”的安全入口
  - **CSV/JSON 导出（首屏按钮）**
- ✅ 痕迹清理功能
  - 模拟清理（预览）
  - 执行清理（注册表/文件系统/浏览器）
  - 执行清理后自动验证（对比前后痕迹数量）
- ✅ Jump Lists 完整路径提取（而非仅扩展名）
- ✅ 中文乱码修复（COM接口解析 + 乱码检测过滤）
- ✅ U盘/移动存储痕迹专项清理
  - GUI 按钮名称：清理移动设备痕迹
  - 支持U盘、移动硬盘、SD卡、光驱等
  - WMI检测USB接口存储设备
  - 只看当前连接设备 / 包含历史外设记录（所有非C盘）
  - 痕迹去重 + 节流日志（防UI卡顿）

### 5.3 依赖关系
- **核心模块**
  - `doc_extensions.py`：文件类型配置
  - `doc_scanner.py`：文件系统扫描
  - `trace_analyzer.py`：痕迹分析
  - `trace_cleaner.py`：痕迹清理（调用归档模块）
  - `user_enum.py`：用户枚举
  - `report_generator.py`：报告生成
- **可选依赖**（见 `requirements.txt`）
  - `pywin32>=306`：COM 接口解析 .lnk 文件，提升中文路径准确率
- **工程文件**
  - `.gitignore`：版本控制忽略规则
  - `requirements.txt`：可选依赖声明

---

## 6. 技术决策记录（持续追加）

### 决策 A：只读原则
- 原因：本工具定位为"摸底"，不应产生任何副作用
- 结论：所有操作必须是只读的，不删除/修改任何文件或注册表

### 决策 B：复用扩展名配置
- 原因：与 DocTraceCleaner 保持一致，降低用户认知负担
- 结论：直接复用 doc_extensions.py 的 16 组分类

### 决策 C：报告优先于交互
- 原因：用户核心需求是"看清楚有什么"，而非实时操作
- 结论：优先实现报告生成（CSV/HTML），GUI 作为锦上添花

### 决策 D：不实现安全操作模块
- 背景：曾讨论是否实现文件加密迁移、多次覆写擦除功能
- 结论：**不实现**
- 原因：用户认为手工清理更安全可控，自动化擦除风险较高

### 决策 E：敏感性识别改为搜索过滤
- 背景：曾讨论是否实现关键词/元数据/内容扫描
- 结论：**简化为搜索过滤功能**
- 原因：用户的工作文件均为手工存储在固定位置，肉眼识别足够
- 实现：GUI 搜索框可按文件名快速定位，用户自行处理移走

---

## 7. 待办 / 改进计划（Backlog）

1. [Done] 从归档复制 doc_extensions.py 到主目录
2. [Done] 实现 doc_scanner.py（文件系统扫描器）
3. [Done] 实现 report_generator.py（CSV/JSON 报告）
4. [Done] 实现 main.py CLI 入口
5. [Done] 实现 trace_analyzer.py（痕迹关联分析）
6. [Done] 实现 gui_main.py GUI 入口
7. [Done] GUI 自定义扫描目录功能
8. [Done] 列表分页显示（性能优化）
9. [Done] 搜索过滤标签页同步
10. [Done] Jump Lists 完整路径提取
11. [Done] 中文乱码修复（COM接口解析 + 乱码检测）
12. [Done] U盘/移动存储痕迹专项清理
13. [Done] 移动设备痕迹范围切换
14. [Done] 光驱（CDROM）设备支持
16. [Done] 导出按钮补回 GUI 首屏（v1.1）
17. [Done] 版本号统一（v1.1）
18. [Done] 验证流程正确接入分页机制（v1.1）
19. [Done] 搜索过滤计数修复 + 多列覆盖（v1.1）
20. [Done] Chromium 历史数据库去重（v1.1）
21. [Done] 历史模式排除本机固定盘误判（v1.1）
22. [Done] 工程文件（.gitignore / requirements.txt）（v1.1）
23. [Low] HTML 报告模板
24. [Low] `is_reparse_point` 提取为共用工具函数（消除 doc_scanner / trace_analyzer 重复定义）
25. [Low] Treeview 列点击排序
26. [Low] `trace_cleaner.py` 注册表递归删除（`winreg.DeleteKey` 无法删含子键的键）
27. [Low] `user_enum.py` `get_current_user_profile` SID 获取（当前始终返回 UNKNOWN）
28. [Low] 元数据分析功能
29. [Low] 日志文件自动清理（7天前旧日志）
30. [Low] 多线程扫描（全盘扫描性能优化）
31. [Low] 增量扫描（只扫描新增/修改的文件）

---

## 8. 操作规范（团队/智能体）

- 本工具只做只读操作，任何写操作都需要用户显式确认
- 报告中不包含文档内容，仅包含路径和元数据
- 大范围扫描前应提示用户可能耗时
- 任何涉及隐私的改动（如扫描范围扩大）需更新本备忘录

---

## 9. 变更记录模板（可复用）

### YYYY-MM-DD
- [类型] 标题
  - 背景：
  - 问题：
  - 方案：
  - 影响范围：
  - 验证结果：

---

**维护说明**: 本文件用于项目管理与开发交接。每次关键改动后建议增量更新。
