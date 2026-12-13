# AGY Work Modes

**Antigravity Desktop 工作模式与上下文管理 · Windows · v2.1.0**

高效模式以工作质量为先。它引导 AGY 先定位相关内容、合并重复读取，把批量审图和大文件分析分给子智能体，让主会话聚焦决策与核验，减少无关内容占用的 Token。

[下载 Windows 版](https://github.com/yd-0124/agy-work-modes/releases/download/v2.1.0/agy-work-modes-v2.1.0.zip) · [版本说明与 SHA-256](https://github.com/yd-0124/agy-work-modes/releases/tag/v2.1.0) · [安装](#安装) · [English](#english-summary)

| 模式 | 适合的任务 | 工作方式 |
| --- | --- | --- |
| 常规 | 按项目已有流程开展工作 | 关闭读取拦截，保留项目约束和必要核验 |
| **高效（默认）** | 跨文件排查、批量审图、长文档分析 | 按需读取，独立任务建议最多并发 5 个子智能体，主会话复核 |
| 轻量化 | 日常问答、局部小改动 | 优先直接完成，确需分工时建议最多并发 2 个，可暂关选定插件 |

## 子智能体怎样分工

例如，审查一份 60 页报告时，主会话先明确审查标准、待核对的数据和页码范围。不同子智能体可分别检查图表、数值和引用，只回传问题、页码、证据及不确定项。主会话回看关键原文、处理冲突，最后统一交付。单张提问截图、小改动和需要用户取舍的决策留在主会话。

- **按难度选模型。** 简单提取优先轻量模型，图片交给具备视觉能力的模型，复杂核验可选与主模型同级的模型。面板可填写偏好模型标识，留空由 AGY 判断。指引要求避免递归委派。
- **按需分流。** 高效和轻量化模式下，读取钩子可拦截主会话中代价较高的 `read_file` 调用，建议改为分段读取或委派。分工由 AGY 在工具、权限和并发额度允许时执行。模型偏好与并发数是工作指引。子智能体也会消耗额度，总 Token 用量随任务变化。
- **保留直接读取的选择。** 当轮说“直接读取”或“不要派子智能体”可跳过读取拦截。也可以在面板中关闭智能读取与分工。公开版默认不启用 Codex 协作建议；打开后也需要已配置的工具和用户授权。

<details>
<summary>读取阈值与例外</summary>

超过 30,000 字节或 600 行的整文件读取优先分段；指定起止行且不超过 300 行的文本切片放行。同一轮读取第 3 个不同的中大文件（至少 15,000 字节或 300 行）或第 2 个不同的非上传图片/PDF 时建议分流。主上下文达到约 12 万 Token 时，单个非上传图片或 PDF 也会触发提示。用户上传目录、插件说明、子智能体和无法确认身份的会话放行。钩子只处理匹配的工具调用。

</details>

## 上下文、恢复与隐私

在面板展开 **子智能体、上下文与本地归档**，改动后点击 **保存设置**。三档工作模式共享这些设置。

| 功能 | 初始状态 | 行为 |
| --- | --- | --- |
| 上下文与中断提醒 | 开启 | 根据会话日志估算用量，约 16.5 万和 24 万 Token 时分级提醒。相同中断连续出现时提示先检查已完成工作 |
| 轻量化插件联动 | 关闭，清单为空 | 仅暂停勾选的插件。移出清单、关闭联动或切回其他模式时恢复原开关。修改的是本机全局配置，已有会话的工具列表可能需新开会话才刷新 |
| 自动压缩（实验性） | 关闭 | 阈值默认 240,000 Token，可设 10,000 至 2,000,000。在主会话正常结束后尝试调用原生 `/compact` |
| 本地归档 | 关闭 | 开启后将用户和助手的对话正文以 Markdown 明文保存在本机。可选本机绝对目录，默认使用插件数据目录下的 `exports` |

自动压缩依赖 Node.js 22+ 或兼容的 AGY 自带环境，以及 AGY 的本地调试接口。仅在目标会话唯一、前台聚焦、空闲且没有草稿时尝试。检测到新完成的压缩记录才报告成功，未确认时下轮提醒。上下文回落至阈值的 80% 后可再次触发。压缩可能消耗额度，客户端界面变化可能影响兼容性。

预警和分流会在本机读取相关日志并保存会话标识、计数、摘要等运行状态。归档首次运行会读取现有会话历史，之后增量解析。归档包含对话正文中出现的敏感信息，排除单独的思考、工具输出与系统记录。关闭归档后保留已有文件。插件不会自行把归档上传到 GitHub。正常使用 AGY 模型和委派工具仍适用各自的数据处理规则。



## 安装

需要 Windows、Python 3.10+ 和支持 MCP Apps 的 Antigravity Desktop。仅实验性自动压缩需要兼容的 Node.js 环境。已有旧版时，先关闭插件联动并确认已恢复，再覆盖安装。

1. 解压发布 ZIP。将 Python 加到 PATH，或把环境变量 `AGY_PYTHON_EXE` 设为 Python 可执行文件的完整路径。
2. 在 Antigravity 的 **自定义 → 市场 → 从本地目录安装** 选择包含 `plugin.json` 的目录。已配好 AGY CLI 时，也可在该目录运行 `agy plugin validate .` 和 `agy plugin install .`。 [官方安装说明](https://antigravity.google/docs/marketplace/)
3. 从 AGY 的插件侧栏打开 **工作模式**。在诊断区确认版本号，按需选择卡片。

也可用 AGY CLI 从本仓库安装：

```powershell
agy plugin install https://github.com/yd-0124/agy-work-modes
```

若 AGY 提示 Python 启动失败，在插件目录运行以下命令，将路径换成本机的 Python 可执行文件，然后在 AGY 中重启本插件的 MCP 服务。

```powershell
.\scripts\configure-python.ps1 -PythonPath 'C:\Program Files\Python312\python.exe'
```

路径只保存在本机插件数据目录的 `python-path.txt`，供面板和钩子共同读取。

建议只启用一套负责注入工作模式规则的插件。调试本地更新时，可在插件详情的 MCP 标签重启 `modes`，再重新打开工作模式面板。

## 轻量化插件联动演示（v2.0.1 界面）

![工作模式切换演示，使用模拟插件数据](assets/demo.png)

1. 在高效模式选中一个可暂关的插件，再勾选联动。
2. 点 **轻量化模式**。面板会显示暂关数量。
3. 点 **高效模式**。面板会显示恢复结果。插件原先关闭时仍保持关闭。

设置与恢复记录写在 AGY 的可写插件数据目录。联动前保存恢复记录，发现配置并发变化时报告冲突。再次切换模式会先处理未完成的同步。面板只使用本地 MCP，插件通过备用快照恢复受损的模式状态，按会话缓存规则版本以减少重复注入。

原始源码中的三档规则在 `modes/` 下。当前版本把三档内容作为示例模板随插件分发，更新前请保留自己编辑的模板副本。

## 升级与卸载

先在面板关闭联动并确认恢复提示。面板不可用时，在插件目录用 PowerShell 运行：

```powershell
.\scripts\run_python.cmd scripts\switch_mode.py --restore
```

退出码 0 表示插件恢复操作已完成。然后在 AGY 中更新或卸载 AGY Work Modes。遇到同步错误时，解决写入冲突后重新运行这条命令，保留数据目录中的恢复记录。

## 开发验证

```powershell
python -m unittest discover -s tests -v
```

测试使用临时模拟用户目录。MIT 许可见 [LICENSE](LICENSE)。


## v2.1.0 验证范围

Windows 上的 AGY Desktop 2.40.0 已实测公开版 MCP 面板、三档切换、模型偏好及阈值保存、两个插件的暂停和逐项恢复。三个钩子在隔离环境验证。自动压缩使用模拟会话测试，尚未在真实长会话中验证完整压缩流程。

## English summary

**AGY Work Modes v2.1.0** brings Normal, Efficient and Lite profiles to Antigravity Desktop on Windows. Efficient encourages focused reads and delegates independent research, visual review and large-file analysis to available subagents. Workers return concise evidence with file or page references. The main agent checks the findings and owns the final decision. Actual delegation and token use depend on the host and task.

Install the extracted folder in Antigravity Customizations with Python 3.10+ on PATH or set `AGY_PYTHON_EXE`. Context warnings and read routing are enabled by default. Say “read directly” to skip routing. Plugin pausing, Codex guidance, plaintext chat exports and experimental auto-compaction are opt-in. Auto-compaction needs a compatible Node 22+ runtime and the local desktop debugging interface. Turn off plugin pausing before removal, or run `scripts\run_python.cmd scripts\switch_mode.py --restore`.
