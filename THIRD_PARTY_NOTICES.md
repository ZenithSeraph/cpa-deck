# 第三方声明

CPA Deck 是独立的第三方管理界面及服务，与下列项目及服务商没有官方隶属或背书关系。项目名称、商标及标识归各自权利人所有。

## 已包含的图标

部分界面图标使用 [Lucide](https://github.com/lucide-icons/lucide) 与源于 [Feather](https://github.com/feathericons/feather) 的路径。ISC 与 MIT 的版权和完整许可声明保留在 [管理脚本文件头](cpa_deck/web/internal/app.js)。分发或合并静态资源时保留该声明。下方为相同声明，便于独立查看。

## 独立安装的项目与服务

[CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI)、[CPAMC](https://github.com/router-for-me/Cli-Proxy-API-Management-Center)、[Key Billing](https://github.com/haowang02/cpa-plugin-key-billing) 和 [Usage Keeper](https://github.com/Willxup/cpa-usage-keeper) 是独立项目。Deck 可接入其接口、链接、文件和本机服务。发行包没有捆绑其服务、控制面板或配置。首次安装向导经总管理员确认后会从原项目获取指定版本，保留上游程序的许可义务。请按采用版本的上游许可证使用和再分发。Cloudflare、OpenAI 和支付宝等在线服务适用各自的服务条款。

## 依赖与素材

Python 依赖由部署者另行安装。运行版本见 [跨平台清单](requirements.txt) 与 [Linux 哈希清单](requirements-linux.txt)。Starlette、Uvicorn、Click、idna 和 pycparser 使用 BSD-3-Clause，AnyIO、h11 和 PyJWT 使用 MIT，cryptography 提供 Apache-2.0 或 BSD-3-Clause，cffi 的发行元数据标注 MIT-0，typing_extensions 使用 PSF-2.0，Windows 的 colorama 使用 BSD。[托管模式附加依赖](requirements-managed.txt) 中 PyYAML 使用 MIT，bcrypt 使用 Apache-2.0。请以各依赖发行物随附的完整声明为准。打包依赖或镜像时须分别检查和保留对应授权。

文档中的页面截图由虚构演示生成。自愿赞赏二维码由维护者提供，仅用于项目赞赏，在支付服务中扫描可能显示收款人信息。它不参与应用运行，也不会随应用 wheel 发送给访问者。分叉项目请移除或按需更换赞赏入口。

## 图标许可原文

```text
Icons: Lucide v1.8.0, ISC License.
Copyright (c) 2026 Lucide Icons and Contributors

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted, provided that the above
copyright notice and this permission notice appear in all copies.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES
WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR
ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN
ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF
OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.

Feather-derived icons: MIT License, Copyright (c) 2013-present Cole Bemis.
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
