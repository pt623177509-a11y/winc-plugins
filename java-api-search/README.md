# Java 接口路径搜索（Winc 插件）

在 Winc 中按 **Option+F** 弹出快速搜索框，输入 URL 路径即可定位到 Java Controller（Spring MVC）对应映射注解所在的源码行。

## 用法

1. 在 Winc 中打开项目（例如 `epur-mat-manage`）。
2. 按 `Option+F` 打开搜索框。
3. 输入接口路径或片段，例如：
   - `/api/matCode/getMaterialsPage`
   - `getMaterialsPage`
   - `POST /api/matCode/getMaterialsPage`
4. 列表每行显示 `HTTP 方法 + 完整路径`，右侧显示 `Controller 文件名:行号`。
5. `↑/↓` 选择后按 `Enter`，Winc 打开对应文件并跳到映射注解（如 `@PostMapping`）所在行。

## 支持范围

- `@RequestMapping`（类级别前缀 + 方法级别，含多路径数组、`value`/`path` 属性、简单字符串常量拼接）
- `@GetMapping` / `@PostMapping` / `@PutMapping` / `@DeleteMapping` / `@PatchMapping`
- 只有 `@RestController` / `@Controller` 或类级 `@RequestMapping` 的类；自动跳过 `@FeignClient`
- 跳过 `target`、`build`、`node_modules`、`.git` 等目录
- 结果按项目缓存在 `~/Library/Caches/winc-java-api-search/`，只重新解析修改过的 `.java` 文件

## 文件

- `plugin.json`：Winc v1 声明式插件清单（pickerProvider + alt+f 快捷键，进程权限仅 `python3`）
- `search.py`：解析 Java Controller 映射并按查询排序输出
- `open.py`：选中后调用 Winc 命令行 `winc 文件:行` 定位打开

## 开发与加载

```sh
winc plugin check .
```

在 Winc 中：`设置 → 插件 → 添加插件 → 加载开发插件`，选择本目录。移除开发插件只取消登记，不删除源码。
