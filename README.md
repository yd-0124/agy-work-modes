# AGY Work Modes

**Windows preview · v2.0.1**

Antigravity 桌面端的工作模式面板。**高效模式以工作质量为前提**，通过收敛任务范围、合并相关读取、复用工具并保留必要检查，减少冗余操作，提升 Token 使用效率。面板提供常规、高效和轻量化三档，轻量化还可暂关你选中的插件，切回后恢复原有开关状态。

| 模式 | 适用任务 |
| --- | --- |
| 常规 | 按项目原有流程工作 |
| 高效 | 日常维护、改稿和代码变更，减少冗余读取与操作，保留与任务相匹配的检查 |
| 轻量化 | 简短问答或小改动，采用直接的执行路径 |

模式通过 AGY 的 PreInvocation 钩子提供工作指引。推理模型、权限与额度由 Antigravity 管理。插件联动默认关闭，清单初始为空。启用后，联动会改当前本机配置的**全局**插件开关，已有会话的工具列表可能要在新会话中刷新。

## 安装

需要 Windows、Python 3.10+ 和支持 MCP Apps 的 Antigravity Desktop。AGY 的 MCP Apps 从 v2.34.0 起提供。v2.0.1 在 Windows、Python 3.12 和 AGY Desktop 2.38.0 中验证了面板打开、三档切换、轻量化停用两个插件、从清单移除后的单项恢复及切回后的完整恢复。AGY CLI 1.5.25 的隔离验证覆盖严格校验、安装、轻量化时覆盖安装、恢复和卸载。 [AGY MCP Apps 文档](https://antigravity.google/docs/mcp-apps/)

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

## 演示

![工作模式切换演示，使用模拟插件数据](assets/demo.png)

1. 在高效模式选中一个可暂关的插件，再勾选联动。
2. 点 **轻量化模式**。面板会显示暂关数量。
3. 点 **高效模式**。面板会显示恢复结果。插件原先关闭时仍保持关闭。

设置与恢复记录写在 AGY 的可写插件数据目录。联动前保存恢复记录，发现配置并发变化时报告冲突。再次切换模式会先处理未完成的同步。面板只使用本地 MCP，工作模式插件会缓存散列后的会话 ID 来减少重复注入。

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

## English summary

AGY Work Modes is a Windows preview for Google Antigravity Desktop. Its Efficient profile aims to save tokens while preserving task-appropriate checks by batching related reads and reusing tools. Use Normal, Efficient or Lite to provide a different work profile to the agent. Lite can temporarily pause selected plugins in the local AGY profile. Plugin switching starts off, and switching back restores the selected plugins' prior settings.

Install the folder from Antigravity Customizations, with Python 3.10+ available via PATH or `AGY_PYTHON_EXE`. Turn off plugin switching before updating or uninstalling, or run the restoration command above. See the version notes for verification coverage.
