# V1.3 修订与验证记录

日期：2026-11-18。对应 [系统设计说明书 V1.3](system-design-v1.3.md)。本记录区分范围决策、实现机制和实测结果，不把文档目标视为已经通过。

## 1. 已确认的范围决策

- 将整个前端迁到 React，保留 FastAPI、ZMQ、Worker/MCP、SQLite、空间隔离、后台视频缓存与站内播放。
- 账号注册/登录/退出、多用户授权隔离、约千条 CSV 元数据批次维护列为 future work。
- 保留原 V1.2 十章结构、31 条功能需求、14 个用例及质量/接口/用户需求编号；明确逐项延期、调整及实现边界。
- 保存 V1.2 原 Word；V1.3 提供新的 Markdown 源稿、自包含 Word、实际架构/流程/数据图及隔离测试界面图。
- 沿用现有 HTTP 接口与错误约定，保留 SQLite；用 ModelGateway 集中封装模型 HTTP 和连通性探测。

## 2. 本次实现

| 变更 | 代码入口 | 数据与可见行为 |
|---|---|---|
| 结构化当前条件 | `dialogue.NeedPatch/merge_need/commit_need`、MCP `update_current_need` | 三态、条件版本、差量继承、原话证据、待澄清状态与输入框右上角的悬浮摘要 |
| 可核实条件校验 | `dialogue.matches`、`library.query_videos/publish`、`storage.complete_request` | 时长上限、未知时长拒绝、字面排除在查询、提交、延迟发布复核 |
| 服务端明确反馈 | `dialogue.set_feedback/feedback_rows`、state API | like/dislike/null 持久化、幂等状态、事件记录、刷新后恢复，负反馈不因模型背景裁剪而遗忘 |
| 已保存偏好编辑 | `storage.edit_trait`、`PATCH traits/{id}` | expected_text 比较修改，冲突保留新数据，Markdown 投影同步 |
| 推荐依据 | `create_evidence/observe_candidates/freeze_items/evidence` | 条件、必要背景、模型标识、候选观察、有序冻结事实；清理隐藏卡片但可追溯依据 |
| 请求一致性与恢复 | `begin_request/assert_request_active/fail_request/complete_request/request_status`、前端恢复 | 预期条件版本、成功同键优先回放、generation、防旧失败/成功写回、刷新后查询而不重复保存 |
| 原文与时间口径 | 网关/Worker、前端发送及历史日期 | 4000 Unicode 码点，保留原始空白/换行，历史日期固定 Asia/Shanghai |
| 模型预算 | `agent.TURN_DEADLINE/call_model`、网关等待余量 | 回合预算传播到每次模型 HTTP 超时，后台下载单独管理 |
| 模型适配器 | `model_gateway.ModelGateway` | 对话与延迟筛选调用统一生成接口，状态路由复用同一适配器探测模型；密钥仍留在服务端 |
| React 页面 | `frontend/src/` | 页面、历史、消息与推荐卡片、详情、资料库、偏好及模型配置改由 React 渲染，工作区状态和浏览器动画控制器随组件一起构建 |

附属表自动创建，不修改旧 sessions/requests 列布局；新增表为空时仍能恢复旧会话。未为旧回合伪造推荐依据。

## 3. 自动化测试

测试均使用临时数据库和本地模型/HTTP 媒体替身，不调用个人保存的 API 或真实来源平台，不修改项目运行数据。

| 检查 | 结果 |
|---|---|
| Python 全套 unittest | 70 项通过 |
| 观看计时 JavaScript | 通过：严格阈值、跳转、暂停、后台、倍速、缓冲、时长未知与重播 |
| 前端 JavaScript 语法 | 通过 |
| 原本地视频浏览器路径 | 通过：真实网关/ZMQ/MCP、yt-dlp/FFmpeg、播放、有效观看、空间与新会话清理 |
| 候选晚到浏览器路径 | 通过：准备与选择、SSE 补卡、不增加伪造用户回合 |
| V1.3 专项浏览器 | 通过：条件小窗及独立滚动、时长、依据、反馈、请求恢复、空间隔离、模型设置、会话栏位置、主侧栏动画与草稿保留、键盘删除、窄屏及固定时区 |

全套最终执行在 Linux 独立进程会话中进行。一次早期并行执行收到 SIGTERM 而中断，未作为通过结果；上表采用随后完整重跑的结果。测试日志中的“缺少工具”“端口占用”“子进程失败”等输出来自注入故障的预期用例，最终以 unittest 终态判断。

可复现命令，先按开发指南准备可编辑环境与媒体工具：

```bash
python -m unittest discover -s tests -v
npm --prefix frontend ci
npm --prefix frontend run build
node --check python/vivideo/static/ui.js
node tests/watch_accumulator.test.js
PYTHONPATH=python python tests/browser_local_video.py
PYTHONPATH=python VIVIDEO_BROWSER_LATE=1 python tests/browser_local_video.py
PYTHONPATH=python python tests/browser_design_alignment.py
```

### 专项合同与测试对应

测试位于 `tests/test_design_alignment.py`：

| 合同 | 测试 |
|---|---|
| 未提及条件保留、显式不限、会话独立 | `test_deltas_omitted_unknown_and_explicit_unlimited` |
| 非法条件/证据拒绝并回滚 | `test_invalid_conditions_and_missing_evidence_rollback` |
| 已知上限、未知时长、字面排除与提交 | `test_hard_duration_unknown_and_exclusions_in_query_and_commit` |
| 同键接管、旧成功与旧失败拒绝、只读状态 | `test_same_request_takeover_fences_success_and_failure` |
| 新消息使过期旧请求失效 | `test_new_request_rejects_expired_other_request` |
| 旧条件版本拒绝、成功同键优先回放 | `test_expected_version_conflict_and_success_replay_priority` |
| 缓存晚到后重新核对事实与依据 | `test_late_selection_rechecks_duration_and_keeps_candidate_observation` |
| 不改写旧条件修订的追问 | `test_question_update_does_not_rewrite_previous_condition_revision` |
| 模型等待期间元数据变化，仍使用原候选事实 | `test_display_facts_use_model_candidate_before_concurrent_metadata_change` |
| 反馈持久化、清除、幂等与空间隔离 | `test_feedback_persists_clears_isolates_and_filters_selection` |
| 历史事实冻结、缓存清理与会话删除 | `test_evidence_fixed_facts_hidden_cache_and_deleted_privacy` |
| 偏好编辑冲突与投影 | `test_trait_edit_conflict_and_projection` |
| 关闭个性化时不读取其他会话反馈 | `test_personalization_off_excludes_other_session_feedback` |
| 附属表兼容旧列布局与既有数据 | `test_existing_database_migrates_additively` |
| Unicode 码点及原文 | `test_gateway_counts_unicode_codepoints_and_keeps_original_text` |
| 真实模型 HTTP/MCP 差量、模型依据及较早负反馈 | `test_real_model_mcp_delta_protocol_and_feedback_background` |

V1.3 浏览器测试以洛杉矶浏览器时区运行，并用跨日固定时间检查历史仍按北京时间显示；使用真实网关和 ZMQ Worker、本地模型 HTTP 和 MCP 子进程。截图使用样例视频元数据和测试封面，不代表实际视频内容或真实模型推荐质量。

## 4. Word 与文档检查

- Markdown 保留原 31 条功能、14 个用例、15 个非功能、6 个接口和 6 个用户需求编号。
- 架构、处理流程、数据图按本版实现重绘；保留原文档的结构表达作用。
- Word 图片嵌入包内，不保留本机图片 URL；包含页码，不依赖外部图像路径。
- Word 已通过 XML/媒体关系检查、LibreOffice 独立打开与 PDF 导出，抽查封面、正文、接口表及追溯页；表格行设置为不跨页拆分。Markdown 链接和 JSON 示例独立检查。
- 文档源稿及导出步骤位于 `docs/desgin/system-design-v1.3.md`、`export_design.py`。

## 5. 尚未声称完成的验收

真实模型的自然语言准确率、推荐相关性、真实平台下载持续可用性，以及 P95≤20 秒/成功率≥95%等目标仍需真实数据与环境评测。替身和本地媒体测试只证明对应机制与边界。

难度、风格没有可靠结构化元数据时保持语义偏好，不宣称已执行事实级硬校验。独立点击统计、完整偏好修订史、逐模型阶段恢复、自动备份和完整模型用量审计仍待扩展。账号、多用户权限和 CSV 批次维护按已确认范围列入 future work。
