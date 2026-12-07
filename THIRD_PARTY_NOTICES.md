# 第三方许可说明

EVE Sentry 的自有源码、脚本和文档使用 [GNU GPL v3.0 only](LICENSE)，SPDX 标识为 `GPL-3.0-only`。
下列第三方代码、模型、字体和服务数据适用各自的许可与归属声明。

## Windows 客户端

| 组件 | 许可与来源 |
| --- | --- |
| Python 解释器 | Python Software Foundation 许可证。分发内置解释器时保留该版本的许可证和历史声明。 [Python 许可](https://docs.python.org/3/license.html) |
| PyQt6、PyQt6-Qt6、PyQt6-sip | PyPI 提供 GPLv3 版 PyQt6。Qt 库及插件随 wheel 附有各模块及内含代码的许可。PyQt6-sip 使用 BSD-2-Clause。 [PyQt6](https://pypi.org/project/PyQt6/) · [Qt 第三方声明](https://doc.qt.io/qt-6/licenses-used-in-qt.html) · [PyQt6-sip](https://pypi.org/project/PyQt6-sip/) |
| PyInstaller | 构建工具。其引导程序适用打包例外，发行程序仍须遵守所包含依赖的许可。 [PyInstaller 许可](https://www.pyinstaller.org/en/stable/license.html) |
| RapidOCR 3.9.2 | Apache-2.0。RapidAI 的代码和它所携带的模型资源分别按上游声明归属。 [发布包](https://pypi.org/project/rapidocr/3.9.2/) · [上游许可](https://github.com/RapidAI/RapidOCR/blob/main/LICENSE) · [模型说明](https://github.com/RapidAI/RapidOCR/blob/main/python/MODEL_LICENSES.md) |
| ONNX Runtime DirectML 1.20.1 | ONNX Runtime 使用 MIT。Windows wheel 包含 `DirectML.dll`，分发时保留对应 wheel 中的 `onnxruntime/LICENSE` 和 `onnxruntime/ThirdPartyNotices.txt`。 [发布包](https://pypi.org/project/onnxruntime-directml/1.20.1/) |
| zbl | Windows 截图依赖。已核对的 0.7.1 版本使用 MIT。 [上游许可证](https://github.com/modelflat/zbl/blob/v0.7.1/LICENSE.txt) |
| OpenCV、NumPy、Pillow、Shapely、pywin32 | 保留实际分发的 wheel 及原生库的许可证和归属声明，包括 OpenCV、NumPy 和 Shapely wheel 内携带的第三方库。 [OpenCV Python wheel](https://github.com/opencv/opencv-python#licensing) · [NumPy](https://numpy.org/doc/stable/license.html) · [Pillow](https://github.com/python-pillow/Pillow/blob/main/LICENSE) · [Shapely](https://github.com/shapely/shapely/blob/main/LICENSE.txt) · [pywin32](https://pypi.org/project/pywin32/) |

## OCR 模型

Windows 完整包和单独的模型包包含 PaddlePaddle 的 PP-OCRv6 medium 检测和识别模型。
两个上游 ONNX 模型卡均标注 Apache-2.0。项目将文件按各自模型目录存为 `model.onnx`。
分发模型时保留上游权利人声明和 Apache-2.0 许可正文，并记录实际使用的上游版本及模型 SHA-256。
CI 从已有 Release 恢复模型，发布清单中的哈希标识实际发布的文件。
[检测模型](https://huggingface.co/PaddlePaddle/PP-OCRv6_medium_det_onnx) · [识别模型](https://huggingface.co/PaddlePaddle/PP-OCRv6_medium_rec_onnx) · [Apache-2.0 正文](https://www.apache.org/licenses/LICENSE-2.0)

## 管理台、下载站与服务端

- 管理台在 `frontend/src/components/ui/mira/` 中保留了基于 shadcn/ui 的组件源码，shadcn 的 MIT 声明见下方。Radix UI、React、Next.js 和 Tailwind CSS 使用 MIT。 [shadcn/ui](https://github.com/shadcn-ui/ui/blob/main/LICENSE.md) · [Radix UI](https://github.com/radix-ui/primitives/blob/main/LICENSE) · [React](https://github.com/facebook/react/blob/main/LICENSE) · [Next.js](https://github.com/vercel/next.js/blob/canary/license.md) · [Tailwind CSS](https://github.com/tailwindlabs/tailwindcss/blob/main/LICENSE)
- Lucide 使用 ISC，源自 Feather 的部分图标使用 MIT。下载站使用 Inter Project Authors 的 Inter 和 Orbitron Project Authors 的 Orbitron，两者均使用 SIL Open Font License 1.1。分发网站构建产物时保留所用图标和字体版本的版权与许可证。 [Lucide 与 Feather](https://github.com/lucide-icons/lucide/blob/main/LICENSE) · [Inter](https://fontsource.org/fonts/inter) · [Orbitron](https://fontsource.org/fonts/orbitron) · [OFL-1.1](https://openfontlicense.org/open-font-license-official-text/)
- Python 服务端和机器人通过各组件的依赖文件安装第三方包。QQ 适配库 `qq-botpy` 使用 MIT，PostgreSQL 客户端 `psycopg` 的 Python 代码使用 LGPL-3.0-only。分发容器或含原生库的 wheel 时，保留实际镜像或 wheel 中的声明。 [QQ SDK](https://pypi.org/project/qq-botpy/) · [psycopg](https://pypi.org/project/psycopg/)

- Linux 二进制安装包包含 Caddy。Caddy 使用 Apache-2.0，包内保留上游的 `LICENSE-Caddy`。[Caddy 许可](https://github.com/caddyserver/caddy/blob/v2.11.9/LICENSE)

## EVE Online 数据和标识

本项目通过 EVE ESI、Static Data Export 和 EVE Image Server 使用游戏数据和图像。
这些资料、标识及截图中呈现的游戏内容按 CCP 开发者协议及其权利人条款处理。
[CCP 开发者协议](https://developers.eveonline.com/license-agreement) · [EVE SDE](https://developers.eveonline.com/docs/services/static-data/)

> © 2014 CCP hf. All rights reserved. "EVE", "EVE Online", "CCP", and all related logos and images are trademarks or registered trademarks of CCP hf.

## 再分发

软件包的依赖版本以实际构建为准。发布程序、客户端和模型包时保留所分发版本的许可证、版权声明与必要的第三方说明，并向二进制接收方提供该版本对应的源码及构建脚本。随 Release 发布的源码元数据可用于核对构建提交。
[客户端发布流程](client/docs/release-process.md)

## shadcn/ui 许可

```text
MIT License

Copyright (c) 2023 shadcn

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
