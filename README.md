# winc-plugins

个人维护的 [Winc](https://winc.si) 编辑器插件集合。

## 插件列表

| 插件 | ID | 说明 | 快捷键 / 入口 |
| --- | --- | --- | --- |
| [java-api-search](java-api-search/) | `pangtao.java-api-search` | 按 URL 路径搜索 Java Controller（Spring MVC）接口，选中后跳到映射注解所在源码行 | `Option+F` |
| [mybatis-xml-jump](mybatis-xml-jump/) | `pangtao.mybatis-xml-jump` | 从 `this.baseMapper.xxx` / Mapper 字段调用或 `XxxMapper.java` 方法行跳到对应 Mapper XML 的 `<select>/<insert>/<update>/<delete>/<sql>` | `Option+Cmd+G`、编辑器右键菜单、方法行号左侧图标 |

每个插件的详细用法与支持范围见各自目录下的 `README.md`。

## 环境要求

- Winc >= 0.4.0
- `python3`（两个插件均以 Python 实现）
- `winc` 命令行（定位打开文件时使用）

## 安装 / 开发加载

通过 Winc「设置 → 插件 → 添加插件 → 加载开发插件」选择对应插件目录，或写入 `~/Library/Application Support/winc/config.json` 的 `plugins.dev` 并启用。

开发时校验插件清单：

```sh
cd java-api-search && winc plugin check .
cd mybatis-xml-jump && winc plugin check .
```

## 目录结构

```
winc-plugins/
├── java-api-search/       # 接口路径搜索（声明式插件：pickerProvider）
│   ├── plugin.json
│   ├── search.py          # 解析 Java Controller 映射并输出候选
│   ├── open.py            # 调用 winc 文件:行 定位打开
│   └── README.md
└── mybatis-xml-jump/      # MyBatis XML 跳转（代码插件：JSON-RPC 主进程）
    ├── plugin.json
    ├── main.py
    └── README.md
```

## 许可

各插件目录下均附带 MIT 协议（见 `LICENSE`）。
