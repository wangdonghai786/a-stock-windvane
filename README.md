# A股风向标 · 每日观察

一个可以安装到手机桌面的 PWA：把最新公开行情与资讯，整理成两张「双股研判」卡和五只「每日观察候选」。

线上地址：https://wangdonghai786.github.io/a-stock-windvane/

> 这是公开数据 + 规则模型的观察工具，不是投资建议，不承诺收益，也不保证涨跌判断准确。

## 两个核心功能

1. **双股研判**：固定跟踪国电南自（600268）与辉煌科技（002296），把趋势、动量、RSI、MACD、量能、新闻情绪和指数环境合成一个「未来 5 日模型倾向」，同时给出观察区间、支撑/压力与风险提示。
2. **每日 5 股**：从沪深 A 股市值前 420 的样本中，用同一套规则筛选 5 个观察候选，按模型分排序，展示关注区间、防守位与观察目标。点击卡片可查看完整依据和相关资讯。

附加功能：自选关注（保存在本机）、按「偏多 / 我的关注」筛选、资讯展开、离线缓存、安装到桌面。

## 数据更新

- GitHub Actions 在交易日北京时间 **08:45** 和 **16:10** 自动抓取公开数据，生成快照并提交。
- 线上 PWA 读取 `data/latest.json`；断网时回落到最近一次快照。
- 数据源：新浪财经公开行情、东方财富公开资讯搜索。样本为沪深 A 股市值前 420，实际取到约 416–417 只日线。
- 技术面截至上一交易日收盘；新闻取最近公开资讯；模型倾向是规则评分折算，不是统计概率。

## 本地运行

```powershell
cd C:\Users\User\DoubaoWork\开发项目\A股风向标
python -m pip install requests
python scripts/build_data.py
python -m http.server 8777 --bind 127.0.0.1
```

然后打开 `http://127.0.0.1:8777/`。Service Worker 需要 `http://` 或 `https://`，直接双击 `index.html` 时不会启用离线缓存。

## 目录

```text
index.html                  PWA 单页
manifest.json               安装清单
sw.js                       离线缓存
assets/                     图标（192/512/maskable/apple/favicon）
data/latest.json            最新快照
data/archive/               每日归档
scripts/build_data.py       数据抓取与规则模型
.github/workflows/refresh.yml   交易日自动更新数据
.github/workflows/deploy.yml    GitHub Pages 发布
```

## 免责声明

本页只做公开数据的整理与规则化观察，不构成任何投资建议、要约或收益承诺。股市有风险，决策请自行独立判断。
