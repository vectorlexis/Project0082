# Super Compliance Regulatory

本项目是从原 Super Compliance 拆分出的监管动态与兴趣主题 Web 应用。

## 功能

- 监管动态监控：BIS、OFAC、EU Trade。
- BIS 普通新闻抓取正文；BIS enforcement 页面只做元数据/链接变更监控。
- OFAC、EU Trade 监管动态归档为 raw JSON 和 Markdown。
- 兴趣主题配置与监管动态相关性分析。
- LLM 分析已改为标题/摘要/标签级判断，不再把全文传给模型。
- 今日简报功能未保留。

## 启动

```powershell
cd D:\Projects\Project0082
python -m pip install -e .[test]
python -m uvicorn app.main:app --host 127.0.0.1 --port 8002
```

打开：

- 首页：http://127.0.0.1:8002/
- 监管动态：http://127.0.0.1:8002/regulatory/dynamics
- 兴趣主题：http://127.0.0.1:8002/regulatory/interests
- 运行日志：http://127.0.0.1:8002/system/logs

## 数据

默认数据库：`data/app.db`

默认数据目录：`data/`

本拆分项目不挂载 CSL 上传、主体检索、旧法律归档或今日简报路由。
