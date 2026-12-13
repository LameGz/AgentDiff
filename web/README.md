# AgentDiff 项目协作工作台

工作台展示项目分工、运行进度、验收记录和交付包。换电脑或换智能体时，打开顶栏的「Git 交接指南」查看命令示例。保存和接手在目标 Git 仓库的终端或已绑定的 MCP 客户端中完成。详见[交接与依赖复核](../docs/task-handoff.md)。

## 运行工作台

先按[仓库说明](../README.md)准备 Python 环境。安装 Node.js 和 npm 后，在仓库根目录运行以下命令。

```bash
cd web
npm ci
npm run build
cd ..
python -m app.main serve
```

Next.js 将 React 19 和 TypeScript 前端静态导出到 `web/out/`。FastAPI 从这里提供工作台和同源接口，默认地址为 [127.0.0.1:18096](http://127.0.0.1:18096/)。未构建时会回退至旧版界面。

在 `web/` 内运行 `npm run dev` 可预览界面。联调项目和运行数据时，建议使用上面的同源启动方式。提交前运行 `npm run lint` 和 `npm run test:contracts`，开发约定见 [AGENTS.md](AGENTS.md)。
