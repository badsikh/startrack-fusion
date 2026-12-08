# 协作约定

## 开始一个任务

```sh
git switch main
git pull --ff-only
git switch -c feat/planning-panel
```

分支名按实际任务修改，例如 `feat/orbit-replay`、`fix/planning-timezone`。一次 Pull Request 尽量完成一个清晰的任务。

## 提交与合并

```sh
git add source/console/src/pages/GroundStation/
git diff --cached
git commit -m "feat: improve planning panel"
git push -u origin feat/planning-panel
```

在 GitHub 创建指向 `main` 的 Pull Request。描述改动后的行为、验证方式和所需数据；界面改动附截图，接口改动说明输入输出。由另一位成员审阅后合并。

以上是团队约定，当前没有自动配置分支保护规则。

## 验证改动

- 前端：在 `source/console/` 运行 `npm run build:prod`，并按改动范围运行现有测试。
- Python：检查修改文件的语法，并用配置好数据的开发后端验证相关接口。
- 规划：记录日期、目标、约束及预期窗口；日期必须具有对应的轨道数据。
- 涉及回执的功能只使用模拟流程。

## 本地配置

密钥、登录配置、智能体对话、日志及轨道归档保存在本地。根目录 `.gitignore` 已排除常见运行目录和归档文件。提交前使用 `git diff --cached` 检查实际暂存内容；需要共享配置结构时提供空白示例。

队友的算法、技能、轨道归档及地名数据位于 `teammate/`。环境变量可覆盖原有外部部署目录；修改算法路径后，应使用归档案例确认窗口、卫星和时刻未发生意外变化。
