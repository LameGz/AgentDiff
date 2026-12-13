# web/ — React 19 + TypeScript + Next.js 静态工作台

入口为 src/app/page.tsx,契约及唯一 API 客户端在 src/types.ts,事件缓存在 src/state.ts。

1. 后端契约变动同步 types.ts; API 请求使用 api,不在组件中直接 fetch。
2. SSE 使用 subscribeEvents,卸载时关闭。
3. 面板按 run ID 隔离生命周期;旧请求和 finally 不得污染另一场运行。
4. next.config.ts 负责静态导出; npm run build 产出 out/,FastAPI 挂载该目录及 /_next、/vs。
5. 动效只用 transform/opacity,低于 300ms,尊重 prefers-reduced-motion。

开发 npm run dev;构建 npm run build;检查 npm run lint。
