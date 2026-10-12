# 镜序逆向 PRD

> 版本：源码现状反推版，2026-09-22。`【已实现】`表示有前后端实现；`【推断】`表示从代码反推的产品意图；`【待确认】`表示无法仅凭仓库证实。

## 1. 产品概述

**产品定义【推断】**：面向个人短片、短剧和内容创作者的本地 AI 视频制作工作台。用户提供一句创意或上传文本资料，系统将制作过程拆成可查看的中间资产，逐步生成多集成片；还提供三种快捷视频流水线和独立模型试验台。[首页](../jingxu/jingxu/frontend/components/HomePage.tsx)、[路由导航](../jingxu/jingxu/frontend/components/AppShell.tsx)、[后端入口](../jingxu/jingxu/backend/api/app.py)。

**核心价值【推断】**：通过剧本、角色/场景、分镜、参考图、片段、成片这条链路，让用户在关键节点改内容、选版本、重生成，降低一次性文生视频的不可控性。

**目标用户【推断】**：

| 用户 | 主要任务 | 现有入口 |
| --- | --- | --- |
| 短片/短剧创作者 | 把灵感制作成一集或多集视频，控制剧情与画面 | 首页主流程 |
| 短视频内容制作者 | 按文案、配音、模板快速合成短视频 | 文艺短视频流水线 |
| 素材/模型探索者 | 独立试用文本、视觉、图像、视频模型 | 临时工作台 |
| 商业内容制作者 | 动作迁移、数字人口播 | 对应流水线 |

**非功能事实边界**：没有看到登录、团队协作、云端多租户、计费/支付或发布到平台的实现；不将它们列为当前能力。源码里的“多 Agent”是单编排器顺序调用阶段 Agent，并非多个 Agent 自主协商。[编排器](../jingxu/jingxu/backend/core/orchestrator.py)、[README 路线图](../README.md)。

## 2. 产品结构

| 一级模块 | 已实现的用户能力 | 入口/证据 |
| --- | --- | --- |
| 主流程 | 创建项目、选集数/比例/风格/模型、六阶段生成、预览与修改、续写、停止、恢复、删除 | [首页](../jingxu/jingxu/frontend/components/HomePage.tsx)、[工作流面板](../jingxu/jingxu/frontend/components/WorkflowPanel.tsx) |
| 文艺短视频 | 文案或灵感生成、图像、可选配音/字幕/动态视频、模板、合成 | [流水线前端](../jingxu/jingxu/frontend/components/pipelines/PipelinePage.tsx)、[标准流水线](../jingxu/jingxu/backend/pipelines/standard.py) |
| 动作迁移 | 输入图片、参考视频、提示词，调用视频能力生成 | [动作迁移](../jingxu/jingxu/backend/pipelines/action_transfer.py) |
| 数字人口播 | 人物图/商品信息、生成口播脚本和视频，支持语音合成 | [数字人](../jingxu/jingxu/backend/pipelines/digital_human.py) |
| 临时工作台 | LLM、VLM、文生图、图生图、视频单次调用及历史 | [Sandbox UI](../jingxu/jingxu/frontend/components/Sandbox/Sandbox.tsx)、[路由](../jingxu/jingxu/backend/api/routers/sandbox.py) |
| 设置与历史 | 配置模型服务与默认参数；查看/清理会话、任务和缓存 | [设置页](../jingxu/jingxu/frontend/app/settings/page.tsx)、[会话 API](../jingxu/jingxu/backend/api/routers/sessions.py) |

## 3. 主流程用户旅程

1. **输入创意【已实现】**：输入文字；可上传 `.doc/.docx/.txt/.md/.pdf`（后端限制 20 MB），抽取文本并拼入创意。设置总集数、画面风格、比例/分辨率、LLM/VLM/图像/视频模型、并发与联网搜索参数。[首页](../jingxu/jingxu/frontend/components/HomePage.tsx)、[上传 API](../jingxu/jingxu/backend/api/routers/files.py)。
2. **创建会话【已实现】**：服务端生成 UUID 会话 ID，保存输入与模型参数，第一阶段由前端启动。[创建 API](../jingxu/jingxu/backend/api/routers/workflow.py)。
3. **生成剧本【已实现】**：输出标题、故事梗概、角色、场景与分集内容；可编辑和续写。续写预览需确认后才同步新增角色/剧集。[剧本 Agent](../jingxu/jingxu/backend/core/agents/script_agent.py)、[编排器](../jingxu/jingxu/backend/core/orchestrator.py)。
4. **角色与场景设计【已实现】**：生成角色/场景图，支持版本选择、单项重生成、上传自有图；修改描述会回写剧本元数据。[角色 Agent](../jingxu/jingxu/backend/core/agents/character_agent.py)、[角色 UI](../jingxu/jingxu/frontend/components/stages/CharacterStage.tsx)。
5. **分镜规划【已实现】**：按 `episode → segment → shot` 构造分镜。一个 segment 对应后续的一次视频生成调用；可改视觉/视频提示词及镜头时长。[分镜 Agent](../jingxu/jingxu/backend/core/agents/storyboard_agent.py)、[分镜 UI](../jingxu/jingxu/frontend/components/stages/StoryboardStage.tsx)。
6. **参考图【已实现】**：按 segment 生成首帧/视觉参考图，选择版本、重生成或上传，选择结果给视频阶段使用。[参考图 Agent](../jingxu/jingxu/backend/core/agents/reference_agent.py)。
7. **视频片段【已实现】**：按 segment 生成片段；支持首帧、首尾帧、参考图三种模式，选择版本并允许重生成。[视频 Agent](../jingxu/jingxu/backend/core/agents/video_agent.py)、[视频 UI](../jingxu/jingxu/frontend/components/stages/VideoStage.tsx)。
8. **后期成片【已实现】**：将已选片段按集分组，用 ffmpeg 拼接成各集 MP4，返回 `final_videos` 和兼容字段 `final_video`。[剪辑 Agent](../jingxu/jingxu/backend/core/agents/editor_agent.py)。
9. **恢复历史【已实现】**：从本地 JSON 会话重建状态；首页可打开/删除历史，侧栏显示进行中或待确认事项。[会话列表](../jingxu/jingxu/backend/core/orchestrator.py)、[侧栏](../jingxu/jingxu/frontend/components/AppShell.tsx)。

### 阶段确认规则

- 手动模式：每个完成的阶段停在界面，用户确认后继续。【已实现】
- 自动模式：前端会对状态为 `completed` 的阶段自动调用 `/continue`；`waiting` 阶段仍停下等待处理。【已实现】
- 后端 `/continue` 实际允许当前阶段处于 `waiting` 时继续，并将其标为完成。这与“必须补齐后再继续”的注释/旧文档不一致，属于需要产品决策的边界，不能宣称存在强制审核门禁。[前端逻辑](../jingxu/jingxu/frontend/components/WorkflowPanel.tsx)、[继续逻辑](../jingxu/jingxu/backend/core/orchestrator.py)。

## 4. 功能需求与验收标准（逆向整理）

| ID | 需求 | 优先级【推断】 | 可核查的验收条件 | 现状 |
| --- | --- | --- | --- | --- |
| FR-01 | 创建项目并保存创意/参数 | P0 | 创建后返回会话 ID；重启后可恢复 `meta` | 已实现，未做端到端实测 |
| FR-02 | 六阶段生成与进度展示 | P0 | 按阶段可启动；状态、进度、产物可读取 | 已实现 |
| FR-03 | 阶段编辑、版本选择、单项重生成 | P0 | 修改写回 JSON；下游用最新选择 | 已实现，复杂跨阶段同步需回归验证 |
| FR-04 | 多集分镜与每集成片 | P0 | segment 归属集；每集输出一个成片路径 | 已实现 |
| FR-05 | 用户上传资料和图像 | P1 | 文档用于创意；图片可进入角色/参考资产版本 | 已实现 |
| FR-06 | 三种视频生成模式 | P1 | 模式选择能影响视频输入及模型字段 | 已实现，外部模型效果待测 |
| FR-07 | 历史恢复与删除 | P1 | 列表显示既有会话；删除对应 JSON 与产物 | 已实现 |
| FR-08 | 三条快捷流水线 | P1 | 提交任务、查看进度与产物 | 已实现，外部服务待测 |
| FR-09 | 临时工作台 | P2 | 五种工具可调用并保存历史 | 已实现，外部服务待测 |
| FR-10 | 多服务商模型配置 | P1 | 前端可读取/修改配置；选择模型传入生成 | 已实现，具体模型可用性待测 |

## 5. 质量属性与业务约束

| 维度 | 源码现状 | 反推的验收目标【推断】 |
| --- | --- | --- |
| 可恢复性 | 主流程/流水线任务用本地 JSON 原子替换保存 | 进程重启后历史和已完成产物可读取 |
| 可观测性 | 主流程按换行 JSON 输出进度；流水线使用标准 SSE；有状态查询 | UI 能在刷新后恢复任务状态并显示错误 |
| 并发 | 主流程单会话一般限制同时运行一个阶段；单项重生成有特殊合并；流水线以后台任务执行 | 同一会话普通阶段避免相互覆盖；任务失败可定位 |
| 安全 | 默认绑定 `127.0.0.1`；配置和文件 API 没有认证 | 仅作为可信本机部署使用；若开放网络必须补认证与隔离 |
| 成本 | 依赖第三方模型调用；仓库无实际账单统计 | 预算、单次生成成本上限需业务补充 |
| 性能 | 没有端到端 SLO 或基准数据 | 生成时长、成功率、并发上限待定义 |

## 6. 暂不写成既有能力的事项

商业化、支付、多用户协作、云存储、发布到抖音/视频号、跨镜头独立一致性审查、多个 Agent 自主互评都没有看到当前实现。README 把后面三项中的 Agent 协作能力列在路线图而非已完成清单。[README](../README.md)。
