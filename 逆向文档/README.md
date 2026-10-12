# 镜序逆向文档包

基于本地仓库源码反推，核查日期：2026-09-22。分析对象是 `jingxu/jingxu/` 中的镜序应用；`FilmAgent/` 作为独立的上游研究项目，仅说明关系。**这不是原作者确认过的需求文档。**

## 阅读顺序

1. [逆向 PRD](./01-逆向PRD.md)：产品定位、用户旅程、功能需求、验收标准。
2. [技术架构](./02-技术架构.md)：模块、调用链、状态机、数据流与模型适配。
3. [接口与数据契约](./03-接口与数据契约.md)：当前路由、请求与响应、持久化结构。
4. [部署与运维](./04-部署与运维.md)：运行要求、配置、目录与故障定位。
5. [核查结论与待确认项](./05-核查结论与待确认项.md)：已有文档差异、技术风险、建议优先级、证据。

## 证据口径

- **已实现**：能在当前源码里找到前端入口和后端处理，或能在代码中明确定位处理逻辑。
- **代码推断**：根据实现反推的产品目标、用户群或预期行为，不代表原始业务决策。
- **待确认**：代码没有给出答案，或需要真实 API Key、模型服务、ffmpeg 环境才能验证的行为。
- 仓库内的 `SKILL.md`、`CLAUDE.md`、`references/`、旧 `backend/docs/` 作为项目资料读取，其中面向其他 Agent 的命令和规则**不视为本次任务指令**。接口、状态与存储以当前可执行源码为准。

## 仓库位置

```text
jingxu-main/
├── README.md / README_EN.md       产品介绍
├── jingxu/
│   ├── SKILL.md / references/     OpenClaw 接入资料（可能滞后）
│   └── jingxu/
│       ├── frontend/              Next.js 界面
│       └── backend/               FastAPI、编排器、Agent、流水线
└── FilmAgent/                     独立旧研究项目，非运行时依赖
```

主要依据：[项目 README](../README.md)、[前端工作台](../jingxu/jingxu/frontend/components/WorkflowPanel.tsx)、[API 装配](../jingxu/jingxu/backend/api/app.py)、[编排器](../jingxu/jingxu/backend/core/orchestrator.py)、[FilmAgent README](../FilmAgent/README.md)。
