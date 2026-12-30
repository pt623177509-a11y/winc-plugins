# MyBatis XML 跳转（Winc 插件）

把光标放在 Java 的 MyBatis Mapper 调用上，直接跳到对应 Mapper XML 的 `<select>/<insert>/<update>/<delete>/<sql id="方法名">` 所在行。

## 用法

### 1. 在 Mapper.java 方法行号栏点击按钮跳到 XML 对应方法

打开 `XxxMapper.java` 时，每个在 XML 中存在对应 `id` 的接口方法声明所在行，**行号左侧**都会出现一个文件代码图标（悬停提示「跳转到 XML：方法名（XxxMapper.xml:行号）」）。点击它即可打开对应的 Mapper XML，并定位到 `<select/insert/update/delete/sql id="方法名">` 所在行。XML 中没有对应语句的方法不显示图标。

### 2. 在方法调用处跳到 XML 方法

1. 光标放在调用上，例如：
   - `list = this.baseMapper.getDataByCondition(req);`（光标在 `getDataByCondition` 上）
   - `ccMyMaterialsCodeMapper.getDataCount(req)`（注入的 Mapper 字段）
2. 按 `Option+Cmd+G`（`⌥⌘G`），或右键编辑器 →「跳转到 MyBatis XML 映射」。
3. Winc 打开对应 XML 并定位到语句 `id` 所在行。

快捷键可在「Winc → 设置 → 快捷键 → 插件」中修改。

## 支持范围

- 接收者为 `baseMapper`：从当前类 `extends ServiceImpl<XxxMapper, T>` 的第一个泛型参数推断 Mapper
- 接收者为注入字段：按字段声明 `private XxxMapper xxxMapper;`（以及方法参数）推断 Mapper
- 通过 Mapper 接口的 `package` + 接口名得到 namespace，匹配 XML 的 `<mapper namespace="...">`
- 只跳 `<select>/<insert>/<update>/<delete>/<sql>` 语句；MyBatis-Plus 内置方法（如 `updateById`）没有 XML 时会提示未找到
- 不拦截编辑器鼠标事件；⌥⌘+鼠标左键 的手势需要 Winc 本体支持，本插件提供键盘/右键入口作为替代

## 文件

- `plugin.json`：Winc 代码插件清单（快捷键、编辑器右键菜单，权限：`python3` + 工作区文件只读）
- `main.py`：JSON-RPC 主进程，读取当前编辑器和光标、解析 Mapper 类型、查找 XML 语句并调用 Winc 命令行定位打开

## 加载

通过 Winc「设置 → 插件 → 添加插件 → 加载开发插件」选择本目录，或写入 `~/Library/Application Support/winc/config.json` 的 `plugins.dev` 并启用。
