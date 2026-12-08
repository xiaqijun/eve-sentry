# EVE Sentry Windows 客户端

Windows 客户端监控 EVE 本地频道，先上报敌对人数，再补充 OCR 名单。预警浮窗按所选角色周围的星系显示敌情。

[下载最新版](https://evesentrydownload.kisectool.com/download/latest) · [操作指南](docs/client.md) · [频道日志客户端](../docs/channel-client.md) · [服务端部署](../docs/server-deployment.md)

## 本地启动

在 Windows x64 下使用 CI 验证的 Python 3.13。

```powershell
cd client
py -3.13 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-onnx.txt
.\.venv\Scripts\python main.py
```

本地 ONNX 模型放在 `.runtime/onnx-models/` 下，检测和识别模型分别使用 `PP-OCRv6_medium_det/model.onnx` 和 `PP-OCRv6_medium_rec/model.onnx`。

## 测试

从 `client/` 分开运行普通测试和 client-server 集成测试，避免两个 `app` 包共用进程。

```powershell
.\.venv\Scripts\python -m pip install pytest
.\.venv\Scripts\python -m pytest -q --ignore=tests/test_intel_client.py
.\.venv\Scripts\python -m pytest -q tests/test_intel_client.py
```

[客户端文档](docs/README.md) · [按需 OCR](docs/on-demand-ocr-query.md) · [发布流程](docs/release-process.md)
