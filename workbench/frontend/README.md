# Vue 3 模块化 Workbench（只读试行）

这是对 \`AlphaResearchWorkbench.html\` 的渐进式重构试行，而不是另起一套量化业务平台。权威设计见 \`design/CURRENT_DESIGN.md\` §12。

## 使用

先从仓库根目录启动已有 Python Workbench 后端（不自动触发 BRAIN 请求）：

\`\`\`bash
python workbench/serve.py --port 8765
\`\`\`

然后在另一个终端：

\`\`\`bash
cd workbench/frontend
npm install
npm run dev
\`\`\`

本地开发访问 \`http://127.0.0.1:5173/vue/\`。开发代理把同源 API 路由转发到 \`127.0.0.1:8765\`；不要暴露开发服务到公网。

构建并由 Python 服务提供预览资源：

\`\`\`bash
cd workbench/frontend
npm run build
\`\`\`

打开 \`http://127.0.0.1:8765/vue/\`；旧版始终在 \`http://127.0.0.1:8765/\`。构建产物未生成时 Vue 入口返回 503，并不会自动代替旧工作台。

## 已覆盖与未覆盖

- 已覆盖：Vue Shell、Hash 路由、统一只读 API 端口、独立错误/空态、Agent 总览、研究任务和审核证据。
- 未覆盖：编辑、启动/停止/恢复、模型/凭证写入、指标对比、目录画像/认知/反馈、JSON 导入导出、记录版本化写入与提交动作；这些使用旧版。
- 试行页面所有数值来自当前服务端，未知指标显示「—」，不得据此推断通过 Candidate/Preferred。前端只读 API 不改变 RA/相关性门禁。
- 本仓库尚未提交 npm lockfile；首次依赖安装与真实构建/浏览器验证是独立验收项，未通过前不切换主入口。
