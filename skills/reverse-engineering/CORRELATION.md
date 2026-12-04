# 二进制版本、CVE、补丁 diff 与供应链关联

用于把二进制、固件组件和供应链线索关联到具体版本、CVE 和补丁。目标是产生可审计的“组件身份 → 版本证据 → 漏洞候选 → 补丁/影响验证”链路，而不是把字符串匹配写成漏洞结论。

## 结论分级

每条关联必须先分级：

- **exact**：包数据库、构建 manifest、签名元数据或经复算确认的版本；
- **estimated**：多个独立特征一致，但缺正式版本记录；
- **unknown**：只有组件名、路径或单条字符串；
- **candidate CVE**：版本范围或指纹匹配，但未验证代码路径；
- **confirmed CVE**：配置、代码和触发路径或补丁差异均支持；
- **exploitable**：有可复现的影响证明，不能只凭崩溃或版本推断。

报告必须把 exact/estimated/unknown、候选漏洞、确认漏洞和可利用性分开。

## 组件识别

### 1. 先找包和构建元数据

优先级通常为：

1. 包数据库、SPDX/CycloneDX、厂商 manifest；
2. `os-release`、构建信息、版本文件、许可证和 changelog；
3. ELF `.comment`、`SONAME`、导入符号、构建 ID；
4. HTTP banner、协议握手、配置文件；
5. 仅在前述缺失时使用字符串和模糊指纹。

示例：

```bash
readelf -h libfoo.so
readelf -d libfoo.so | grep -E 'SONAME|NEEDED'
readelf -p .comment libfoo.so
strings -a libfoo.so | grep -E 'openssl|libxml|curl|version|release'
```

### 2. 版本必须有多源证据

同一个结论尽量至少有两个独立证据：

- 文件名中的版本；
- 符号存在/缺失；
- 版本字符串；
- 结构或常量；
- 包管理器记录；
- 厂商 manifest；
- 构建时间；
- 已知补丁行为。

至少一个证据必须来自文件内容，而不是仅来自文件名。

### 3. 生成组件清单

```bash
syft scan dir:derived/rootfs -o cyclonedx-json=derived/sbom.json
cve-bin-tool --directory derived/rootfs --offline -f json -o derived/cve-candidates.json
```

外部工具和数据库版本写入证据目录。离线数据库过期时，结论标记 `db-snapshot-stale`，不能写成“当前无 CVE”。

## CVE 关联

### 候选生成

输入：

- 组件名；
- exact/estimated 版本；
- 目标 arch/ABI、发行版或厂商分支；
- 构建/补丁特征；
- CPE 或厂商 advisory 标识（如可确认）。

优先使用一手来源：

- 厂商安全公告和补丁；
- NVD/CVE 记录；
- 上游仓库的 release/tag/commit；
- 发行版安全追踪页；
- 设备厂商 SBOM/固件发布说明。

### 候选验证

按顺序排除误报：

1. 版本范围是否真的覆盖；
2. 产品分支/补丁层级是否一致；
3. 所需功能是否编译进目标；
4. 配置是否启用；
5. 目标代码是否包含脆弱路径；
6. 是否有可达入口；
7. 是否有 PoC/补丁差异/运行证据。

只有版本匹配时写：

> 候选 CVE，版本范围匹配；未验证代码路径和运行时配置。

不要写“存在该漏洞”。

如果厂商回移补丁，版本号可能落在官方受影响范围内但实际已修复；此时必须通过补丁 diff 或代码特征验证。

## 补丁 diff

### 选择比较对象

优先比较：

- 厂商旧版 vs 修复版固件；
- 上游脆弱 commit vs 修复 commit；
- 同一产品的两个安全补丁版本；
- 已知 PoC 对应的函数前后。

记录两端镜像/源码的哈希、tag、commit、构建号和提取路径。

### 源码 diff

```bash
git diff --stat vulnerable..fixed
git diff vulnerable..fixed -- path/to/component
git log --oneline vulnerable..fixed -- path/to/component
```

关注：

- 边界检查；
- 生命周期和引用计数；
- 整数溢出；
- 错误路径清理；
- 权限/认证条件；
- 加密或签名校验；
- 默认配置和编译开关。

### 二进制 diff

先确定符号和构建对应关系，再比较函数。常用路径：

- `diffoscope`：文件/包/镜像结构差异；
- Ghidra version tracking：函数和符号匹配；
- Diaphora/BinDiff：函数级相似度（如有）；
- radare2：函数列表、字符串、交叉引用和基本块人工比对；
- `objdump`/`readelf`：节、导入、符号和常量差异。

没有这些工具时，至少比较：

```bash
sha256sum vulnerable.bin fixed.bin
readelf -h -S -d vulnerable.elf
readelf -h -S -d fixed.elf
strings -a vulnerable.bin > derived/vulnerable.strings
strings -a fixed.bin > derived/fixed.strings
diff -u derived/vulnerable.strings derived/fixed.strings
```

字符串差异只能作为定位线索，不能单独证明补丁修复了某个漏洞。

### 补丁确认条件

一个补丁 diff 只有在以下条件满足时才能支撑漏洞结论：

- 比较对象身份明确；
- 修改点与漏洞假设一致；
- 修复前后行为变化可解释；
- 有测试、PoC、断言或静态路径证据佐证；
- 不把无关的重构/编译差异当成安全补丁。

## 供应链与来源

每个组件记录：

```text
component:
version:
version_evidence: exact | estimated | unknown
evidence:
  - path:
    offset_or_line:
    tool:
    output_hash:
provenance:
  vendor:
  package:
  upstream:
  build_id:
  commit_or_tag:
signature:
  algorithm:
  verified: yes | no | unknown
  trust_anchor:
cve:
  - id:
    status: candidate | confirmed | rejected
    basis:
```

供应链结论要区分：

- 组件出现在镜像里；
- 组件来自厂商/上游；
- 组件版本可确认；
- 构建产物与该来源可验证对应；
- 签名和信任锚成立；
- 设备实际运行该组件。

这些不是同一层证据。

## 与 SBOM/漏洞报告的衔接

SBOM 负责清点，CVE 关联负责候选，补丁 diff 和路径验证负责确认。不要把三者混为一谈：

```text
文件/包 → 组件身份 → 版本证据 → CVE 候选 → 路径/补丁验证 → 影响结论
```

每次对外报告都写出数据快照时间和工具版本。离线数据库、固定候选集或单次扫描结果不能扩大成全量覆盖结论。
